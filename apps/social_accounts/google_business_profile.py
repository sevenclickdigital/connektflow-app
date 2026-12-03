"""The Google Business Profile behind a connected location, read and changed from here.

The profile lives at Google and nothing is stored: the screen reads it on
every visit and writes back only what the person changed. The business name
and the address are shown but not edited, since Google reviews a change to
either before publishing it.
"""

from datetime import time

from django import forms
from django.utils.translation import gettext_lazy as _

from providers.exceptions import ProviderError
from providers.google_business import PROFILE_DESCRIPTION_MAX, WEEKDAYS

from .error_messages import friendly_profile_error

WEEKDAY_LABELS = (
    _("Monday"),
    _("Tuesday"),
    _("Wednesday"),
    _("Thursday"),
    _("Friday"),
    _("Saturday"),
    _("Sunday"),
)
#: Opening periods a day can hold here: enough for a lunch break.
PERIODS_PER_DAY = 2


class ProfileError(Exception):
    """Google did not return or accept the profile; the message is safe to show."""


class BusinessProfileForm(forms.Form):
    """What can be changed on the profile: description, phone, website and opening hours.

    Each weekday has ``PERIODS_PER_DAY`` open/close pairs; a day with none is
    closed. ``edit_hours=False`` leaves the hour fields out, for a profile
    whose hours this form cannot hold (see ``hours_fit``).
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

    def __init__(self, *args, edit_hours=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.edit_hours = edit_hours
        if not edit_hours:
            return
        for day in range(len(WEEKDAYS)):
            for period in range(PERIODS_PER_DAY):
                for edge in ("open", "close"):
                    self.fields[_hour_field(day, period, edge)] = forms.TimeField(
                        required=False,
                        widget=forms.TimeInput(attrs={"type": "time", "class": "form-input-styled"}, format="%H:%M"),
                    )

    @property
    def weekdays(self):
        """The hour fields laid out for the template: one row per weekday."""
        return [
            {
                "label": WEEKDAY_LABELS[day],
                "periods": [
                    (self[_hour_field(day, period, "open")], self[_hour_field(day, period, "close")])
                    for period in range(PERIODS_PER_DAY)
                ],
            }
            for day in range(len(WEEKDAYS))
        ]

    def clean(self):
        cleaned = super().clean()
        if not self.edit_hours:
            return cleaned
        for day in range(len(WEEKDAYS)):
            previous_close = None
            for period in range(PERIODS_PER_DAY):
                opens = cleaned.get(_hour_field(day, period, "open"))
                closes = cleaned.get(_hour_field(day, period, "close"))
                if opens is None and closes is None:
                    continue
                if opens is None or closes is None or closes <= opens:
                    self.add_error(_hour_field(day, period, "close"), _("Give the opening and the closing time."))
                elif previous_close is not None and opens < previous_close:
                    self.add_error(
                        _hour_field(day, period, "open"), _("The second period starts before the first ends.")
                    )
                previous_close = closes
        return cleaned

    def regular_hours(self) -> dict:
        """The cleaned hours as Google's ``regularHours``."""
        periods = []
        for day, name in enumerate(WEEKDAYS):
            for period in range(PERIODS_PER_DAY):
                opens = self.cleaned_data.get(_hour_field(day, period, "open"))
                closes = self.cleaned_data.get(_hour_field(day, period, "close"))
                if opens and closes:
                    periods.append(
                        {
                            "openDay": name,
                            "openTime": _time_of_day(opens),
                            "closeDay": name,
                            "closeTime": _time_of_day(closes),
                        }
                    )
        return {"periods": periods}


def _hour_field(day: int, period: int, edge: str) -> str:
    return f"day{day}_{edge}{period + 1}"


def _time_of_day(value: time) -> dict:
    return {"hours": value.hour, "minutes": value.minute}


def _as_time(value: dict | None) -> time | None:
    """Google's ``TimeOfDay`` as a time; None for 24:00, which a time cannot hold."""
    value = value or {}
    hours, minutes = int(value.get("hours") or 0), int(value.get("minutes") or 0)
    return time(hours, minutes) if hours < 24 else None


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


def _provider_and_token(account):
    from apps.publisher.engine import _provider_and_access_token

    return _provider_and_access_token(account)


def load_profile(account) -> dict:
    """The profile as the screen shows it. Raises ``ProfileError``.

    ``initial`` feeds ``BusinessProfileForm``; ``hours_fit`` says whether the
    form can hold the profile's opening hours.
    """
    provider, token = _provider_and_token(account)
    try:
        location = provider.get_business_profile(token)
    except ProviderError as exc:
        raise ProfileError(friendly_profile_error(exc)) from exc
    initial = {
        "description": (location.get("profile") or {}).get("description", ""),
        "phone": (location.get("phoneNumbers") or {}).get("primaryPhone", ""),
        "website": location.get("websiteUri", ""),
    }
    periods = _periods_by_day(location)
    for day, day_periods in (periods or {}).items():
        for index, (opens, closes) in enumerate(day_periods):
            initial[_hour_field(day, index, "open")] = opens
            initial[_hour_field(day, index, "close")] = closes
    return {
        "title": location.get("title", ""),
        "address": ", ".join((location.get("storefrontAddress") or {}).get("addressLines") or []),
        "initial": initial,
        "hours_fit": periods is not None,
    }


def save_profile(account, form: BusinessProfileForm, current: dict) -> bool:
    """Write what ``form`` changed from ``current`` (``load_profile``). Raises ``ProfileError``.

    Returns whether anything was sent: a field left as Google has it stays
    out of the request.
    """
    initial = current["initial"]
    changes: dict = {}
    for field, path in (
        ("description", "profile.description"),
        ("phone", "phoneNumbers.primaryPhone"),
        ("website", "websiteUri"),
    ):
        value = (form.cleaned_data.get(field) or "").strip()
        if value != (initial.get(field) or ""):
            changes[path] = value
    if form.edit_hours and form.has_changed() and any(name.startswith("day") for name in form.changed_data):
        changes["regularHours"] = form.regular_hours()
    if not changes:
        return False
    provider, token = _provider_and_token(account)
    try:
        provider.update_business_profile(token, changes)
    except ProviderError as exc:
        raise ProfileError(friendly_profile_error(exc)) from exc
    return True
