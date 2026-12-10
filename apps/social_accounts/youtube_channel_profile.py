"""The channel details of a connected YouTube channel (``profile_editing``).

The API changes the description, the keywords and the country. The channel's
name, handle, picture and banner are changed on YouTube itself.
"""

import re

from django import forms
from django.utils.translation import gettext_lazy as _

from providers.youtube import CHANNEL_DESCRIPTION_MAX, CHANNEL_KEYWORDS_MAX

from .profile_editing import ProfileEditor, call_network, changed_text, provider_and_token


class ChannelProfileForm(forms.Form):
    """What can be changed on the channel: description, keywords and country."""

    description = forms.CharField(
        label=_("Description"),
        required=False,
        max_length=CHANNEL_DESCRIPTION_MAX,
        widget=forms.Textarea(attrs={"class": "form-input-styled w-full", "rows": 6}),
    )
    keywords = forms.CharField(
        label=_("Keywords"),
        required=False,
        max_length=CHANNEL_KEYWORDS_MAX,
        help_text=_('Separated by spaces. Put a keyword of more than one word in quotes, like "laboratory glass".'),
        widget=forms.TextInput(attrs={"class": "form-input-styled w-full"}),
    )
    country = forms.CharField(
        label=_("Country"),
        required=False,
        max_length=2,
        help_text=_("The country's two-letter code, like BR."),
        widget=forms.TextInput(attrs={"class": "form-input-styled w-full", "autocapitalize": "characters"}),
    )

    def clean_country(self):
        country = (self.cleaned_data.get("country") or "").strip().upper()
        if country and not re.fullmatch(r"[A-Z]{2}", country):
            raise forms.ValidationError(_("Give the two-letter code of the country, like BR."))
        return country


def load_profile(account) -> dict:
    """The channel's details as the screen shows them. Raises ``ProfileError``."""
    provider, token = provider_and_token(account)
    branding = call_network(account, provider.get_channel_branding, token, account.account_platform_id)
    return {
        "title": account.display_label,
        "address": account.account_handle,
        "branding": branding,
        "initial": {
            "description": branding.get("description", ""),
            "keywords": branding.get("keywords", ""),
            "country": branding.get("country", ""),
        },
    }


def save_profile(account, form: ChannelProfileForm, current: dict) -> bool:
    """Write what ``form`` changed from ``current`` (``load_profile``). Raises ``ProfileError``."""
    changes = {
        field: value
        for field in ("description", "keywords", "country")
        if (value := changed_text(form, current["initial"], field)) is not None
    }
    if not changes:
        return False
    provider, token = provider_and_token(account)
    call_network(
        account, provider.update_channel_branding, token, account.account_platform_id, current["branding"], changes
    )
    return True


EDITOR = ProfileEditor(
    form_class=ChannelProfileForm,
    load=load_profile,
    save=save_profile,
    fields_template="social_accounts/partials/_profile_fields_youtube.html",
    menu_label=_("Edit channel details"),
    title=_("Channel details on YouTube"),
    intro=_(
        "What people read about %(name)s on its channel page. A change made here goes straight to YouTube; "
        "the name, the handle, the picture and the banner are changed on YouTube itself."
    ),
)
