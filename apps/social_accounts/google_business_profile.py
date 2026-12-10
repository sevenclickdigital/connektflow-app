"""The Google Business Profile behind a connected location (``profile_editing``).

The business name and the address are shown but not edited, since Google
reviews a change to either before publishing it.
"""

from datetime import date, time

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from providers.google_business import ADDITIONAL_PHONES_MAX, PROFILE_DESCRIPTION_MAX, WEEKDAYS

from .profile_editing import (
    PERIODS_PER_DAY,
    ProfileEditor,
    WeeklyHoursFormMixin,
    call_network,
    changed_text,
    hours_initial,
    provider_and_token,
)

#: Empty rows the form offers for new special hours, after the ones Google holds.
SPECIAL_ROWS_EXTRA = 3
OPEN, CLOSED_TEMPORARILY = "OPEN", "CLOSED_TEMPORARILY"
_PHONE_FIELDS = ("phone", *(f"phone{n}" for n in range(2, ADDITIONAL_PHONES_MAX + 2)))


class BusinessProfileForm(WeeklyHoursFormMixin, forms.Form):
    """What can be changed on the profile.

    Description, phones, website, whether the business is open, the weekly
    opening hours (``WeeklyHoursFormMixin``) and the special hours: one row per
    date that differs from the week, closed or with its own times.
    ``special_rows=None`` leaves the special hours out, for a profile whose
    upcoming ones the rows cannot hold (see ``_special_rows``); ``edit_status``
    is False for a business Google holds as permanently closed.
    """

    description = forms.CharField(
        label=_("Description"),
        required=False,
        max_length=PROFILE_DESCRIPTION_MAX,
        widget=forms.Textarea(attrs={"class": "form-input-styled w-full", "rows": 5}),
    )
    phone = forms.CharField(
        label=_("Phone"),
        required=False,
        max_length=30,
        widget=forms.TextInput(attrs={"class": "form-input-styled w-full", "inputmode": "tel"}),
    )
    website = forms.URLField(
        label=_("Website"),
        required=False,
        assume_scheme="https",
        widget=forms.URLInput(attrs={"class": "form-input-styled w-full"}),
    )
    status = forms.ChoiceField(
        label=_("Situation"),
        choices=((OPEN, pgettext_lazy("business status", "Open")), (CLOSED_TEMPORARILY, _("Temporarily closed"))),
        widget=forms.Select(attrs={"class": "form-input-styled w-full"}),
    )

    def __init__(self, *args, edit_hours=True, special_rows: int | None = 0, edit_status=True, **kwargs):
        super().__init__(*args, **kwargs)
        for index, name in enumerate(_PHONE_FIELDS[1:], start=2):
            self.fields[name] = forms.CharField(
                label=_("Additional phone %(number)d") % {"number": index - 1},
                required=False,
                max_length=30,
                widget=forms.TextInput(attrs={"class": "form-input-styled w-full", "inputmode": "tel"}),
            )
        if not edit_status:
            del self.fields["status"]
        self.add_hour_fields(edit_hours)
        self.special_rows = special_rows
        for row in range(special_rows or 0):
            self.fields[f"special{row}_date"] = forms.DateField(
                required=False, widget=forms.DateInput(attrs={"type": "date", "class": "form-input-styled"})
            )
            self.fields[f"special{row}_closed"] = forms.BooleanField(
                required=False, widget=forms.CheckboxInput(attrs={"class": "bb-checkbox w-4 h-4"})
            )
            for edge in ("open", "close"):
                self.fields[f"special{row}_{edge}"] = forms.TimeField(
                    required=False,
                    widget=forms.TimeInput(attrs={"type": "time", "class": "form-input-styled"}, format="%H:%M"),
                )

    @property
    def additional_phones(self):
        return [self[name] for name in _PHONE_FIELDS[1:]]

    @property
    def special_days(self):
        """The special-hours fields laid out for the template: one row per date."""
        return [
            {key: self[f"special{row}_{key}"] for key in ("date", "closed", "open", "close")}
            for row in range(self.special_rows or 0)
        ]

    def clean(self):
        cleaned = super().clean()
        self.clean_hours(cleaned)
        if not cleaned.get("phone") and any(cleaned.get(name) for name in _PHONE_FIELDS[1:]):
            self.add_error("phone", _("Give the main phone before an additional one."))
        for row in range(self.special_rows or 0):
            day = cleaned.get(f"special{row}_date")
            closed = cleaned.get(f"special{row}_closed")
            opens, closes = cleaned.get(f"special{row}_open"), cleaned.get(f"special{row}_close")
            if day is None:
                if closed or opens or closes:
                    self.add_error(f"special{row}_date", _("Give the date."))
            elif not closed and (opens is None or closes is None or closes <= opens):
                self.add_error(
                    f"special{row}_close", _("Give the opening and the closing time, or mark the date as closed.")
                )
        return cleaned

    def phone_numbers(self) -> dict:
        """The cleaned phones as Google's ``phoneNumbers``."""
        additional = [value for name in _PHONE_FIELDS[1:] if (value := (self.cleaned_data.get(name) or "").strip())]
        return {"primaryPhone": (self.cleaned_data.get("phone") or "").strip(), "additionalPhones": additional}

    def regular_hours(self) -> dict:
        """The cleaned hours as Google's ``regularHours``."""
        return {
            "periods": [
                {
                    "openDay": WEEKDAYS[day],
                    "openTime": _time_of_day(opens),
                    "closeDay": WEEKDAYS[day],
                    "closeTime": _time_of_day(closes),
                }
                for day, _period, opens, closes in self.hour_periods()
            ]
        }

    def special_periods(self) -> list[tuple[date, bool, time | None, time | None]]:
        """The cleaned special hours as (date, closed, opens, closes), in date order."""
        rows = []
        for row in range(self.special_rows or 0):
            day = self.cleaned_data.get(f"special{row}_date")
            if day is None:
                continue
            closed = bool(self.cleaned_data.get(f"special{row}_closed"))
            opens = None if closed else self.cleaned_data.get(f"special{row}_open")
            closes = None if closed else self.cleaned_data.get(f"special{row}_close")
            rows.append((day, closed, opens, closes))
        return sorted(rows, key=lambda item: (item[0], item[2] or time.min))

    def special_hours(self) -> dict:
        """The cleaned special hours as Google's ``specialHours``."""
        periods = []
        for day, _closed, opens, closes in self.special_periods():
            period: dict = {"startDate": _date_of(day), "endDate": _date_of(day)}
            if opens is None or closes is None:
                period["closed"] = True
            else:
                period.update(openTime=_time_of_day(opens), closeTime=_time_of_day(closes))
            periods.append(period)
        return {"specialHourPeriods": periods}


def _time_of_day(value: time) -> dict:
    return {"hours": value.hour, "minutes": value.minute}


def _date_of(value: date) -> dict:
    return {"year": value.year, "month": value.month, "day": value.day}


def _as_time(value: dict | None) -> time | None:
    """Google's ``TimeOfDay`` as a time; None for 24:00, which a time cannot hold."""
    value = value or {}
    hours, minutes = int(value.get("hours") or 0), int(value.get("minutes") or 0)
    return time(hours, minutes) if hours < 24 else None


def _as_date(value: dict | None) -> date | None:
    try:
        return date(int(value["year"]), int(value["month"]), int(value["day"]))  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return None


def _periods_by_day(location: dict) -> dict[int, list[tuple[time, time]]] | None:
    """The profile's hours as the form holds them, or None when it cannot.

    The form holds same-day periods, at most ``PERIODS_PER_DAY`` a day. A
    period that runs past midnight or to 24:00, or a third period in a day,
    would be lost on save, so such a profile keeps its hours read-only.
    """
    by_day: dict[int, list[tuple[time, time]]] = {}
    for period in (location.get("regularHours") or {}).get("periods") or []:
        opens, closes = _as_time(period.get("openTime")), _as_time(period.get("closeTime"))
        day = period.get("openDay")
        if day not in WEEKDAYS or period.get("closeDay") != day or opens is None or closes is None or closes <= opens:
            return None
        by_day.setdefault(WEEKDAYS.index(day), []).append((opens, closes))
    if any(len(periods) > PERIODS_PER_DAY for periods in by_day.values()):
        return None
    return {day: sorted(periods) for day, periods in by_day.items()}


def _special_rows(location: dict, today: date) -> list[tuple[date, bool, time | None, time | None]] | None:
    """The special hours from today on as the form's rows, or None when it cannot hold them.

    Saving writes the whole list, so a date already past is left behind on
    purpose. A row is one date: a period over several days, past midnight or
    to 24:00 would be lost, and such a profile keeps its special hours
    read-only.
    """
    rows: list[tuple[date, bool, time | None, time | None]] = []
    for period in (location.get("specialHours") or {}).get("specialHourPeriods") or []:
        start = _as_date(period.get("startDate"))
        end = _as_date(period.get("endDate")) or start
        if start is None or end is None:
            return None
        if end < today:
            continue
        if end != start:
            return None
        if period.get("closed"):
            rows.append((start, True, None, None))
            continue
        opens, closes = _as_time(period.get("openTime")), _as_time(period.get("closeTime"))
        if opens is None or closes is None or closes <= opens:
            return None
        rows.append((start, False, opens, closes))
    return sorted(rows, key=lambda item: (item[0], item[2] or time.min))


def load_profile(account) -> dict:
    """The profile as the screen shows it. Raises ``ProfileError``."""
    provider, token = provider_and_token(account)
    location = call_network(account, provider.get_business_profile, token)
    phones = location.get("phoneNumbers") or {}
    status = (location.get("openInfo") or {}).get("status") or OPEN
    initial = {
        "description": (location.get("profile") or {}).get("description", ""),
        "phone": phones.get("primaryPhone", ""),
        "website": location.get("websiteUri", ""),
        "status": status,
    }
    for name, value in zip(_PHONE_FIELDS[1:], phones.get("additionalPhones") or [], strict=False):
        initial[name] = value
    periods = _periods_by_day(location)
    initial.update(hours_initial(periods))
    special = _special_rows(location, timezone.localdate())
    for row, (day, closed, opens, closes) in enumerate(special or []):
        initial.update(
            {
                f"special{row}_date": day,
                f"special{row}_closed": closed,
                f"special{row}_open": opens,
                f"special{row}_close": closes,
            }
        )
    edit_status = status in (OPEN, CLOSED_TEMPORARILY)
    return {
        "title": location.get("title", ""),
        "address": ", ".join((location.get("storefrontAddress") or {}).get("addressLines") or []),
        "initial": initial,
        "special": special,
        "edit_status": edit_status,
        "form_kwargs": {
            "edit_hours": periods is not None,
            "special_rows": None if special is None else len(special) + SPECIAL_ROWS_EXTRA,
            "edit_status": edit_status,
        },
    }


def save_profile(account, form: BusinessProfileForm, current: dict) -> bool:
    """Write what ``form`` changed from ``current`` (``load_profile``). Raises ``ProfileError``.

    Returns whether anything was sent: a field left as Google has it stays
    out of the request.
    """
    initial = current["initial"]
    changes: dict = {}
    for field, path in (("description", "profile.description"), ("website", "websiteUri")):
        value = changed_text(form, initial, field)
        if value is not None:
            changes[path] = value
    if any(changed_text(form, initial, name) is not None for name in _PHONE_FIELDS):
        changes["phoneNumbers"] = form.phone_numbers()
    if "status" in form.fields and form.cleaned_data["status"] != initial["status"]:
        changes["openInfo.status"] = form.cleaned_data["status"]
    if form.hours_changed:
        changes["regularHours"] = form.regular_hours()
    if form.special_rows is not None and form.special_periods() != current["special"]:
        changes["specialHours"] = form.special_hours()
    if not changes:
        return False
    provider, token = provider_and_token(account)
    call_network(account, provider.update_business_profile, token, changes)
    return True


EDITOR = ProfileEditor(
    form_class=BusinessProfileForm,
    load=load_profile,
    save=save_profile,
    fields_template="social_accounts/partials/_profile_fields_google_business.html",
    menu_label=_("Edit business profile"),
    title=_("Business profile on Google"),
    intro=_("What people see about %(name)s on Google Search and Maps. A change made here goes straight to Google."),
    saved_note=_("Google can take a few minutes to show the change."),
)
