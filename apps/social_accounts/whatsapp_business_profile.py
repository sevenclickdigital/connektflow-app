"""The business profile of a connected WhatsApp number (``profile_editing``).

It is what a person sees on opening the business from a conversation. The
display name is not here: WhatsApp reviews it, in WhatsApp Manager.
"""

from django import forms
from django.utils.translation import gettext_lazy as _

from providers.whatsapp import (
    BUSINESS_PROFILE_ABOUT_MAX,
    BUSINESS_PROFILE_ADDRESS_MAX,
    BUSINESS_PROFILE_DESCRIPTION_MAX,
    BUSINESS_PROFILE_EMAIL_MAX,
    BUSINESS_PROFILE_WEBSITE_MAX,
    BUSINESS_PROFILE_WEBSITES,
    BUSINESS_VERTICALS,
)

from .profile_editing import ProfileEditor, call_network, changed_text, provider_and_token

# The category names as the WhatsApp app shows them, keyed by the API's value.
VERTICAL_LABELS = {
    "ALCOHOL": _("Alcoholic beverages"),
    "APPAREL": _("Clothing and apparel"),
    "AUTO": _("Automotive"),
    "BEAUTY": _("Beauty, spa and salon"),
    "EDU": _("Education"),
    "ENTERTAIN": _("Entertainment"),
    "EVENT_PLAN": _("Event planning and service"),
    "FINANCE": _("Finance and banking"),
    "GOVT": _("Public service"),
    "GROCERY": _("Food and grocery"),
    "HEALTH": _("Medical and health"),
    "HOTEL": _("Hotel and lodging"),
    "NONPROFIT": _("Non-profit"),
    "ONLINE_GAMBLING": _("Online gambling and gaming"),
    "OTC_DRUGS": _("Over-the-counter drugs"),
    "OTHER": _("Other"),
    "PHYSICAL_GAMBLING": _("Non-online gambling and gaming"),
    "PROF_SERVICES": _("Professional services"),
    "RESTAURANT": _("Restaurant"),
    "RETAIL": _("Shopping and retail"),
    "TRAVEL": _("Travel and transportation"),
}
_WEBSITE_FIELDS = tuple(f"website{n}" for n in range(1, BUSINESS_PROFILE_WEBSITES + 1))


class WhatsAppProfileForm(forms.Form):
    """What can be changed on the number's profile: about, description, category and contact."""

    about = forms.CharField(
        label=_("About"),
        required=False,
        max_length=BUSINESS_PROFILE_ABOUT_MAX,
        help_text=_("The short line under the business name."),
        widget=forms.TextInput(attrs={"class": "form-input-styled w-full"}),
    )
    description = forms.CharField(
        label=_("Description"),
        required=False,
        max_length=BUSINESS_PROFILE_DESCRIPTION_MAX,
        widget=forms.Textarea(attrs={"class": "form-input-styled w-full", "rows": 4}),
    )
    vertical = forms.ChoiceField(
        label=_("Category"),
        required=False,
        choices=[("", _("Not informed")), *((value, VERTICAL_LABELS[value]) for value in BUSINESS_VERTICALS)],
        widget=forms.Select(attrs={"class": "form-input-styled w-full"}),
    )
    address = forms.CharField(
        label=_("Address"),
        required=False,
        max_length=BUSINESS_PROFILE_ADDRESS_MAX,
        widget=forms.TextInput(attrs={"class": "form-input-styled w-full"}),
    )
    email = forms.EmailField(
        label=_("Email"),
        required=False,
        max_length=BUSINESS_PROFILE_EMAIL_MAX,
        widget=forms.EmailInput(attrs={"class": "form-input-styled w-full"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for index, name in enumerate(_WEBSITE_FIELDS, start=1):
            self.fields[name] = forms.URLField(
                label=_("Website") if index == 1 else _("Second website"),
                required=False,
                assume_scheme="https",
                max_length=BUSINESS_PROFILE_WEBSITE_MAX,
                widget=forms.URLInput(attrs={"class": "form-input-styled w-full"}),
            )

    @property
    def website_fields(self):
        return [self[name] for name in _WEBSITE_FIELDS]

    def clean_about(self):
        about = (self.cleaned_data.get("about") or "").strip()
        if not about and self.initial.get("about"):
            raise forms.ValidationError(_("WhatsApp does not take an empty about. Write another one instead."))
        return about

    def websites(self) -> list[str]:
        return [value for name in _WEBSITE_FIELDS if (value := (self.cleaned_data.get(name) or "").strip())]


def load_profile(account) -> dict:
    """The number's profile as the screen shows it. Raises ``ProfileError``."""
    provider, token = provider_and_token(account)
    profile = call_network(account, provider.get_business_profile, token)
    vertical = profile.get("vertical") or ""
    initial = {
        "about": profile.get("about", ""),
        "description": profile.get("description", ""),
        "vertical": vertical if vertical in BUSINESS_VERTICALS else "",
        "address": profile.get("address", ""),
        "email": profile.get("email", ""),
    }
    for name, value in zip(_WEBSITE_FIELDS, profile.get("websites") or [], strict=False):
        initial[name] = value
    return {"title": account.display_label, "address": account.account_handle, "initial": initial}


def save_profile(account, form: WhatsAppProfileForm, current: dict) -> bool:
    """Write what ``form`` changed from ``current`` (``load_profile``). Raises ``ProfileError``."""
    initial = current["initial"]
    changes: dict = {}
    for field in ("about", "description", "address", "email"):
        value = changed_text(form, initial, field)
        if value is not None:
            changes[field] = value
    if form.cleaned_data.get("vertical", "") != initial["vertical"]:
        changes["vertical"] = form.cleaned_data.get("vertical", "")
    if form.websites() != [initial[name] for name in _WEBSITE_FIELDS if initial.get(name)]:
        changes["websites"] = form.websites()
    if not changes:
        return False
    provider, token = provider_and_token(account)
    call_network(account, provider.update_business_profile, token, changes)
    return True


EDITOR = ProfileEditor(
    form_class=WhatsAppProfileForm,
    load=load_profile,
    save=save_profile,
    fields_template="social_accounts/partials/_profile_fields_whatsapp.html",
    menu_label=_("Edit business profile"),
    title=_("Business profile on WhatsApp"),
    intro=_("What people see on opening %(name)s from a conversation. A change made here goes straight to WhatsApp."),
)
