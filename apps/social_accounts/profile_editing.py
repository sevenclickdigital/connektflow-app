"""Changing a connected account's public profile on its network, from the accounts page.

Each network that lets its profile be changed through the API has an editor
(``ProfileEditor``): a form, a function that reads the profile and one that
writes what the form changed. Nothing is stored here: the profile is read from
the network every time the window opens, and only the fields the person changed
go back. ``editor_for`` answers for a platform; the view
(``views.account_profile``) and the window are the same for all of them.

A network is left out when its API has no way to change the profile
(Instagram, Threads, TikTok, Pinterest and a LinkedIn personal profile only
read it).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import time
from importlib import import_module
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from providers.exceptions import ProviderError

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
#: Opening periods a day can hold in the form: enough for a lunch break.
PERIODS_PER_DAY = 2


class ProfileError(Exception):
    """The network did not return or accept the profile; the message is safe to show."""


@dataclass(frozen=True)
class ProfileEditor:
    """How one network's profile is read, shown and written.

    ``load(account)`` returns what the screen shows: ``initial`` for the form,
    ``form_kwargs`` for its constructor and whatever ``fields_template`` reads
    as ``profile``. ``save(account, form, profile)`` writes what changed and
    returns whether anything was sent. Both raise ``ProfileError``.
    ``intro`` takes ``%(name)s``, the account's name.
    """

    form_class: type[forms.Form]
    load: Callable[[Any], dict]
    save: Callable[[Any, Any, dict], bool]
    fields_template: str
    menu_label: Any
    title: Any
    intro: Any
    saved_note: Any = ""


# One module per network, imported on first use: each exposes ``EDITOR``.
_EDITOR_MODULES = {
    "google_business": "google_business_profile",
    "facebook": "facebook_page_profile",
    "whatsapp": "whatsapp_business_profile",
    "youtube": "youtube_channel_profile",
}


def editor_for(platform: str) -> ProfileEditor | None:
    """The editor of ``platform``'s profile, or None when its API cannot change one."""
    module = _EDITOR_MODULES.get(platform)
    if module is None:
        return None
    return import_module(f"{__package__}.{module}").EDITOR


def provider_and_token(account):
    from apps.publisher.engine import _provider_and_access_token

    return _provider_and_access_token(account)


def call_network(account, call: Callable, *args):
    """Run a provider call for ``account``'s profile, turning a refusal into ``ProfileError``."""
    try:
        return call(*args)
    except ProviderError as exc:
        raise ProfileError(friendly_profile_error(exc, account.get_platform_display())) from exc


def changed_text(form: forms.Form, initial: dict, field: str) -> str | None:
    """The stripped value of a text field when it differs from what the network has, else None."""
    value = (form.cleaned_data.get(field) or "").strip()
    return value if value != (initial.get(field) or "") else None


def hour_field(day: int, period: int, edge: str) -> str:
    return f"day{day}_{edge}{period + 1}"


class WeeklyHoursFormMixin:
    """Opening hours as ``PERIODS_PER_DAY`` open/close pairs per weekday; a day with none is closed.

    The form calls ``add_hour_fields`` from its ``__init__`` and ``clean_hours``
    from its ``clean``. ``edit_hours=False`` leaves the fields out, for a
    profile whose hours the form cannot hold (a period past midnight or around
    the clock, a third period in a day): saving would lose them.
    """

    edit_hours = True

    def add_hour_fields(self, edit_hours: bool) -> None:
        self.edit_hours = edit_hours
        if not edit_hours:
            return
        for day in range(len(WEEKDAY_LABELS)):
            for period in range(PERIODS_PER_DAY):
                for edge in ("open", "close"):
                    self.fields[hour_field(day, period, edge)] = forms.TimeField(  # type: ignore[attr-defined]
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
                    (self[hour_field(day, period, "open")], self[hour_field(day, period, "close")])  # type: ignore[index]
                    for period in range(PERIODS_PER_DAY)
                ],
            }
            for day in range(len(WEEKDAY_LABELS))
        ]

    def clean_hours(self, cleaned: dict) -> None:
        if not self.edit_hours:
            return
        for day in range(len(WEEKDAY_LABELS)):
            previous_close = None
            for period in range(PERIODS_PER_DAY):
                opens = cleaned.get(hour_field(day, period, "open"))
                closes = cleaned.get(hour_field(day, period, "close"))
                if opens is None and closes is None:
                    continue
                if opens is None or closes is None or closes <= opens:
                    self.add_error(hour_field(day, period, "close"), _("Give the opening and the closing time."))  # type: ignore[attr-defined]
                elif previous_close is not None and opens < previous_close:
                    self.add_error(  # type: ignore[attr-defined]
                        hour_field(day, period, "open"), _("The second period starts before the first ends.")
                    )
                previous_close = closes

    def hour_periods(self) -> list[tuple[int, int, time, time]]:
        """The cleaned hours as (weekday, period, opens, closes), Monday first."""
        periods = []
        for day in range(len(WEEKDAY_LABELS)):
            for period in range(PERIODS_PER_DAY):
                opens = self.cleaned_data.get(hour_field(day, period, "open"))  # type: ignore[attr-defined]
                closes = self.cleaned_data.get(hour_field(day, period, "close"))  # type: ignore[attr-defined]
                if opens and closes:
                    periods.append((day, period, opens, closes))
        return periods

    @property
    def hours_changed(self) -> bool:
        return self.edit_hours and any(name.startswith("day") for name in self.changed_data)  # type: ignore[attr-defined]


def hours_initial(by_day: dict[int, list[tuple[time, time]]] | None) -> dict:
    """``initial`` entries for the hour fields from periods per weekday (None: the form cannot hold them)."""
    initial = {}
    for day, periods in (by_day or {}).items():
        for index, (opens, closes) in enumerate(periods):
            initial[hour_field(day, index, "open")] = opens
            initial[hour_field(day, index, "close")] = closes
    return initial
