"""The details of a connected Facebook Page (``profile_editing``).

Meta takes a change from whoever holds the MANAGE task on the Page, with
``pages_manage_metadata``. The Page's name, category and address are shown or
left alone: Meta reviews a new name, and the address needs a place lookup.
"""

from datetime import time

from django import forms
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from providers.facebook import PAGE_ABOUT_MAX

from .profile_editing import (
    PERIODS_PER_DAY,
    ProfileEditor,
    WeeklyHoursFormMixin,
    call_network,
    changed_text,
    hours_initial,
    provider_and_token,
)

#: The Graph API's weekday keys, Monday first: ``hours`` is {"mon_1_open": "08:00", …}.
DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PRICE_RANGES = ("$", "$$", "$$$", "$$$$")
OPERATING, TEMPORARILY_CLOSED = "OPERATING_AS_USUAL", "TEMPORARILY_CLOSED"


class PageProfileForm(WeeklyHoursFormMixin, forms.Form):
    """What can be changed on the Page: bio, contact, price range, whether it is open and its hours.

    ``edit_price`` is False for a Page with no price range (most are not a
    place with prices): offering it would only invite setting one by mistake.
    """

    about = forms.CharField(
        label=_("Bio"),
        required=False,
        max_length=PAGE_ABOUT_MAX,
        widget=forms.Textarea(attrs={"class": "form-input-styled w-full", "rows": 3}),
    )
    phone = forms.CharField(
        label=_("Phone"),
        required=False,
        max_length=30,
        widget=forms.TextInput(attrs={"class": "form-input-styled w-full", "inputmode": "tel"}),
    )
    email = forms.EmailField(
        label=_("Email"), required=False, widget=forms.EmailInput(attrs={"class": "form-input-styled w-full"})
    )
    website = forms.URLField(
        label=_("Website"),
        required=False,
        assume_scheme="https",
        widget=forms.URLInput(attrs={"class": "form-input-styled w-full"}),
    )
    price_range = forms.ChoiceField(
        label=_("Price range"),
        choices=[(value, value) for value in PRICE_RANGES],
        widget=forms.Select(attrs={"class": "form-input-styled w-full"}),
    )
    status = forms.ChoiceField(
        label=_("Situation"),
        choices=((OPERATING, pgettext_lazy("business status", "Open")), (TEMPORARILY_CLOSED, _("Temporarily closed"))),
        widget=forms.Select(attrs={"class": "form-input-styled w-full"}),
    )

    def __init__(self, *args, edit_hours=True, edit_price=True, edit_status=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not edit_price:
            del self.fields["price_range"]
        if not edit_status:
            del self.fields["status"]
        self.add_hour_fields(edit_hours)

    def clean(self):
        cleaned = super().clean()
        self.clean_hours(cleaned)
        return cleaned

    def hours(self) -> dict:
        """The cleaned hours as the Graph API's ``hours``."""
        result = {}
        for day, period, opens, closes in self.hour_periods():
            result[f"{DAY_KEYS[day]}_{period + 1}_open"] = opens.strftime("%H:%M")
            result[f"{DAY_KEYS[day]}_{period + 1}_close"] = closes.strftime("%H:%M")
        return result


def _as_time(value) -> time | None:
    try:
        hours, minutes = str(value).split(":")
        return time(int(hours), int(minutes))
    except (TypeError, ValueError):
        return None


def _periods_by_day(hours: dict | None) -> dict[int, list[tuple[time, time]]] | None:
    """The Page's hours as the form holds them, or None when it cannot.

    A period past midnight (closing before it opens), a third period in a day
    or a key the form does not know would be lost on save, so such a Page
    keeps its hours read-only.
    """
    edges: dict[tuple[int, int], dict[str, time]] = {}
    for key, value in (hours or {}).items():
        parts = str(key).split("_")
        moment = _as_time(value)
        if len(parts) != 3 or parts[0] not in DAY_KEYS or parts[2] not in ("open", "close") or moment is None:
            return None
        if not parts[1].isdigit() or not 1 <= int(parts[1]) <= PERIODS_PER_DAY:
            return None
        edges.setdefault((DAY_KEYS.index(parts[0]), int(parts[1])), {})[parts[2]] = moment
    by_day: dict[int, list[tuple[time, time]]] = {}
    for (day, _period), pair in sorted(edges.items()):
        if "open" not in pair or "close" not in pair or pair["close"] <= pair["open"]:
            return None
        by_day.setdefault(day, []).append((pair["open"], pair["close"]))
    return by_day


def load_profile(account) -> dict:
    """The Page's details as the screen shows them. Raises ``ProfileError``."""
    provider, token = provider_and_token(account)
    page = call_network(account, provider.get_page_details, token, account.account_platform_id)
    status = str(page.get("temporary_status") or "").upper()
    price = page.get("price_range") or ""
    initial = {
        "about": page.get("about", ""),
        "phone": page.get("phone", ""),
        "email": (page.get("emails") or [""])[0],
        "website": page.get("website", ""),
        "price_range": price,
        "status": status,
    }
    periods = _periods_by_day(page.get("hours"))
    initial.update(hours_initial(periods))
    return {
        "title": page.get("name", ""),
        "address": page.get("single_line_address", ""),
        "initial": initial,
        "form_kwargs": {
            "edit_hours": periods is not None,
            "edit_price": price in PRICE_RANGES,
            "edit_status": status in (OPERATING, TEMPORARILY_CLOSED),
        },
    }


def save_profile(account, form: PageProfileForm, current: dict) -> bool:
    """Write what ``form`` changed from ``current`` (``load_profile``). Raises ``ProfileError``."""
    initial = current["initial"]
    changes: dict = {}
    for field in ("about", "phone", "website"):
        value = changed_text(form, initial, field)
        if value is not None:
            changes[field] = value
    email = changed_text(form, initial, "email")
    if email is not None:
        changes["emails"] = [email] if email else []
    if "price_range" in form.fields and form.cleaned_data["price_range"] != initial["price_range"]:
        changes["price_range"] = form.cleaned_data["price_range"]
    if "status" in form.fields and form.cleaned_data["status"] != initial["status"]:
        changes["temporary_status"] = form.cleaned_data["status"]
    if form.hours_changed:
        changes["hours"] = form.hours()
    if not changes:
        return False
    provider, token = provider_and_token(account)
    call_network(account, provider.update_page_details, token, account.account_platform_id, changes)
    return True


EDITOR = ProfileEditor(
    form_class=PageProfileForm,
    load=load_profile,
    save=save_profile,
    fields_template="social_accounts/partials/_profile_fields_facebook.html",
    menu_label=_("Edit Page details"),
    title=_("Page details on Facebook"),
    intro=_(
        "What people see about %(name)s on its Facebook Page. A change made here goes straight to Facebook, "
        "which takes it from whoever has full control of the Page."
    ),
)
