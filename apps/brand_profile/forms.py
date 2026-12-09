"""The brand profile's forms: one per card kept on the profile itself, one per kind of item it lists.

The web page and the agents' suggestions go through the same forms, so a value
is checked the same way wherever it comes from.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from zoneinfo import available_timezones

from django import forms
from django.db import transaction
from django.utils import timezone
from django.utils.dates import WEEKDAYS
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from apps.bio.blocks import NETWORKS, normalize_url
from apps.calendar.holidays import special_dates_between
from apps.calendar.services import date_segments_for, set_date_segments
from apps.common.validators import is_valid_hex_color
from apps.composer.models import Post
from apps.contacts.services import clean_tags
from apps.workspaces.views import BRAZIL_TIMEZONES

from . import services
from .models import (
    FORMATS,
    MAX_OBJECTIONS,
    BrandOffer,
    BrandPersona,
    BrandProfile,
    BrandProof,
    BrandReferenceText,
    objection_pairs,
)

INPUT = {"class": "form-input-styled"}
# A choice drawn as a chip hides its box: the chip itself shows as ticked.
CHIP_INPUT = {"class": "sr-only"}

MAX_TONE_TRAITS = 5
#: The longest "when to use" of a link: one sentence.
USE_LENGTH = 160

#: No brand still in business is asked for a founding year before this one.
FIRST_FOUNDING_YEAR = 1500

#: Traits offered as chips; the brand can add its own beside them.
SUGGESTED_TRAITS = [
    pgettext_lazy("tone trait", "Professional"),
    pgettext_lazy("tone trait", "Friendly"),
    pgettext_lazy("tone trait", "Didactic"),
    pgettext_lazy("tone trait", "Inspiring"),
    pgettext_lazy("tone trait", "Fun"),
    pgettext_lazy("tone trait", "Direct"),
    pgettext_lazy("tone trait", "Welcoming"),
    pgettext_lazy("tone trait", "Bold"),
    pgettext_lazy("tone trait", "Technical"),
    pgettext_lazy("tone trait", "Sophisticated"),
]

#: How many of the brand's latest published posts are offered as a reference text.
RECENT_POSTS = 30


def _terms(raw) -> list[str]:
    """Short terms typed with commas or line breaks between them, as the contacts' tags are read."""
    return clean_tags(raw.replace("\n", ",").replace(";", ",") if isinstance(raw, str) else raw)


def _lines(raw, limit: int, length: int) -> list[str]:
    """Sentences typed one per line (or handed over as a list): trimmed, without repeats, at most ``limit``."""
    pieces = raw if isinstance(raw, (list, tuple)) else str(raw or "").splitlines()
    kept: list[str] = []
    for piece in pieces:
        line = " ".join(str(piece).split())[:length]
        if line and line.casefold() not in {other.casefold() for other in kept}:
            kept.append(line)
    return kept[:limit]


class TagsInput(forms.Textarea):
    """The widget of a list typed one item at a time, each shown as a pill (``partials/_tags_field.html``).

    ``tag_mode`` is ``"terms"`` for short words, which a comma also ends, or
    ``"lines"`` for sentences, which may hold commas. ``tag_limit`` (0 for
    none) is how many items the list takes. The field still posts plain text,
    one item per line, read by ``_terms`` and ``_lines``.
    """

    def __init__(self, mode: str, limit: int = 0, placeholder=""):
        super().__init__(attrs={"placeholder": placeholder})
        self.tag_mode = mode
        self.tag_limit = limit


def _tags(mode: str, limit: int = 0, placeholder="") -> TagsInput:
    return TagsInput(mode, limit, placeholder)


def _name_blank_choice(form, *names, label=None) -> None:
    """Show the empty option of each choice field as ``label`` ("Select" by default) instead of Django's dashes."""
    for name in names:
        field = form.fields[name]
        field.choices = [("", label or _("Select")), *[choice for choice in field.choices if choice[0] != ""]]


def field_rows(form) -> list[list[forms.BoundField]]:
    """The form's fields as the edit window lays them out, each inner list one row.

    A form names in ``rows`` the fields that share a row (``("focus", "focus_until")``);
    a field it does not name takes a row of its own, after those, in the form's order.
    """
    rows = [[form[name] for name in row] for row in getattr(form, "rows", ())]
    placed = {field.name for row in rows for field in row}
    return rows + [[field] for field in form if field.name not in placed]


def _textarea(rows: int, placeholder="") -> forms.Textarea:
    return forms.Textarea(attrs={**INPUT, "rows": rows, "placeholder": placeholder})


#: Shows, in every field of the form that carries examples, the one of the kind just picked.
SHOW_KIND_EXAMPLES = (
    "$el.form.querySelectorAll('[data-examples]').forEach("
    "field => field.placeholder = JSON.parse(field.dataset.examples)[$el.value] || '')"
)


def kind_examples(form, examples: dict) -> None:
    """Make the fields of ``form`` show the example that fits what its ``kind`` field says.

    ``examples`` is ``{field: {kind: example}}``. Each field starts with the
    example of the kind the form opens with and carries them all in
    ``data-examples``, which ``SHOW_KIND_EXAMPLES`` reads when the kind changes.
    """
    form.fields["kind"].widget.attrs["@change"] = SHOW_KIND_EXAMPLES
    chosen = form["kind"].value()
    for name, by_kind in examples.items():
        form.fields[name].widget.attrs.update(
            {
                "placeholder": by_kind.get(chosen, ""),
                "data-examples": json.dumps({str(kind): str(example) for kind, example in by_kind.items()}),
            }
        )


class BrandForm(forms.ModelForm):
    """The brand's own card.

    The name, the short description and the time zone are the workspace's, shown
    and used across the app, and the segments are the ones its calendar follows
    (``calendar.services``): the profile is where the brand changes them.
    """

    name = forms.CharField(label=_("Brand name"), max_length=100, widget=forms.TextInput(attrs=INPUT))
    description = forms.CharField(
        label=_("Short description"),
        max_length=500,
        required=False,
        widget=_textarea(3, _("What the brand does, in one or two sentences.")),
    )
    timezone = forms.ChoiceField(
        label=_("Time zone"),
        help_text=_("The calendar and the publishing times of this brand follow it."),
        widget=forms.Select(attrs=INPUT),
    )
    segments = forms.MultipleChoiceField(
        label=_("Segments"),
        required=False,
        help_text=_("They bring each market's commemorative dates and hashtags to the Create screen and the calendar."),
        widget=forms.CheckboxSelectMultiple(attrs=CHIP_INPUT),
    )

    class Meta:
        model = BrandProfile
        fields = ["category", "founded_year", "team_size", "service_area", "about"]
        labels = {
            "category": _("Category"),
            "founded_year": _("Year founded"),
            "team_size": _("Team size"),
            "service_area": _("Where it serves"),
            "about": _("About the brand"),
        }
        help_texts = {"about": _("History, mission and values, in your own words.")}
        widgets = {
            "category": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Digital marketing agency")}),
            "founded_year": forms.NumberInput(attrs={**INPUT, "placeholder": "2019"}),
            "team_size": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. 5 to 10 people")}),
            "service_area": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. All of Brazil, mainly the South")}),
            "about": _textarea(
                4, _("e.g. We started in 2019 to help small shops sell online without depending on marketplaces.")
            ),
        }

    rows = (
        ("name", "category"),
        ("description",),
        ("segments",),
        ("founded_year", "team_size"),
        ("service_area", "timezone"),
        ("about",),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        workspace = self.instance.workspace
        self.fields["name"].initial = workspace.name
        self.fields["description"].initial = workspace.description
        brazilian = dict(BRAZIL_TIMEZONES)
        others = [(zone, zone) for zone in sorted(available_timezones()) if zone not in brazilian]
        self.fields["timezone"].choices = [*BRAZIL_TIMEZONES, (_("Other time zones"), others)]
        self.fields["timezone"].initial = workspace.effective_timezone
        on_offer = date_segments_for(workspace)
        self.fields["segments"].choices = [(str(item["segment"].id), str(item["segment"])) for item in on_offer]
        self.fields["segments"].initial = [str(item["segment"].id) for item in on_offer if item["chosen"]]

    def clean_founded_year(self):
        year = self.cleaned_data["founded_year"]
        if year is not None and not FIRST_FOUNDING_YEAR <= year <= timezone.localdate().year:
            raise forms.ValidationError(_("Enter the year the brand was founded, with four digits."))
        return year

    def save(self, commit=True):
        with transaction.atomic():
            profile = super().save(commit)
            workspace = profile.workspace
            workspace.name = self.cleaned_data["name"]
            workspace.description = self.cleaned_data["description"]
            workspace.timezone = self.cleaned_data["timezone"]
            workspace.save(update_fields=["name", "description", "timezone", "updated_at"])
            set_date_segments(workspace, self.cleaned_data["segments"])
        return profile


class OfferForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["offer_summary"]
        labels = {"offer_summary": _("What the brand sells")}
        help_texts = {"offer_summary": _("Products, services or solutions, the way you would tell a customer.")}
        widgets = {
            "offer_summary": _textarea(
                4, _("e.g. Websites and online shops, paid traffic and social media management for small companies.")
            )
        }


class AudienceForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["audience_summary"]
        labels = {"audience_summary": _("Ideal customer in one sentence")}
        help_texts = {"audience_summary": _("Who buys the most and is the best fit. The personas go into detail.")}
        widgets = {
            "audience_summary": _textarea(
                3, _("e.g. Small and medium companies that want more visibility, leads and sales online.")
            )
        }


class DifferentiatorForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["differentiator"]
        labels = {"differentiator": _("Why customers choose the brand")}
        help_texts = {"differentiator": _("What the brand does that others do not, in terms a customer would use.")}
        widgets = {
            "differentiator": _textarea(
                3, _("e.g. One team for the site, the ads and the support, with a fixed monthly price.")
            )
        }


class ObjectiveForm(forms.ModelForm):
    #: How many of the brand's coming special dates the form offers as a focus, and how far ahead it looks.
    UPCOMING_DATES = 8
    UPCOMING_DAYS = 120

    class Meta:
        model = BrandProfile
        fields = ["objective", "focus", "focus_from", "focus_until"]
        labels = {
            "objective": _("Current objective"),
            "focus": _("Focus of the moment"),
            "focus_from": _("Starts on"),
            "focus_until": _("Ends on"),
        }
        help_texts = {
            "objective": _("What the content is for right now. Agents steer what they write towards it."),
            "focus": _("A launch, a campaign or a theme the content should favour for now."),
            "focus_from": _("Before this day the focus does not guide the content yet."),
            "focus_until": _("After this day the focus stops guiding the content."),
        }
        widgets = {
            "objective": forms.RadioSelect(attrs=CHIP_INPUT),
            "focus": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Black Friday campaign")}),
            "focus_from": forms.DateInput(attrs={**INPUT, "type": "date"}, format="%Y-%m-%d"),
            "focus_until": forms.DateInput(attrs={**INPUT, "type": "date"}, format="%Y-%m-%d"),
        }

    fields_template = "brand_profile/partials/_objective_fields.html"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _name_blank_choice(self, "objective", label=_("Not defined"))

    @cached_property
    def upcoming_dates(self) -> list[dict]:
        """The brand's next special dates, each a focus one click away: ``[{"name", "date"}]``."""
        today = timezone.localdate()
        ahead = special_dates_between(today, today + timedelta(days=self.UPCOMING_DAYS), self.instance.workspace)
        return [{"name": entry["name"], "date": entry["date"]} for entry in ahead[: self.UPCOMING_DATES]]

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("focus"):
            cleaned["focus_from"] = cleaned["focus_until"] = None
        first, last = cleaned.get("focus_from"), cleaned.get("focus_until")
        if first and last and last < first:
            self.add_error("focus_until", _("The focus cannot end before it starts."))
        return cleaned

    def save(self, commit=True):
        with transaction.atomic():
            profile = super().save(commit)
            services.sync_focus_campaign(profile)
        return profile


class ToneForm(forms.ModelForm):
    tone_traits = forms.MultipleChoiceField(
        label=_("How the brand sounds"),
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs=CHIP_INPUT),
    )
    other_traits = forms.CharField(
        label=_("Other traits"),
        required=False,
        help_text=_("Type a word and press Enter or a comma."),
        widget=_tags("terms", 0, _("e.g. Welcoming, straightforward")),
    )
    formality = forms.TypedChoiceField(
        label=_("Formality"),
        required=False,
        help_text=_("From a chat between friends (1) to an official statement (5)."),
        coerce=int,
        empty_value=None,
        choices=[
            (1, _("1 · Casual")),
            (2, "2"),
            (3, "3"),
            (4, "4"),
            (5, _("5 · Formal")),
        ],
        widget=forms.RadioSelect(attrs=CHIP_INPUT),
    )
    words_use = forms.CharField(
        label=_("Words to use"),
        required=False,
        help_text=_("Type a word and press Enter or a comma."),
        widget=_tags("terms", 0, _("e.g. partnership, result")),
    )
    words_avoid = forms.CharField(
        label=_("Words to avoid"),
        required=False,
        help_text=_("Type a word and press Enter or a comma."),
        widget=_tags("terms", 0, _("e.g. cheap, miracle")),
    )

    class Meta:
        model = BrandProfile
        fields = ["tone_traits", "formality", "treatment", "emoji_use", "words_use", "words_avoid"]
        labels = {"treatment": _("How to address the reader"), "emoji_use": _("Emojis")}
        widgets = {
            "treatment": forms.RadioSelect(attrs=CHIP_INPUT),
            "emoji_use": forms.RadioSelect(attrs=CHIP_INPUT),
        }

    rows = (
        ("tone_traits",),
        ("other_traits",),
        ("formality",),
        ("treatment", "emoji_use"),
        ("words_use", "words_avoid"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _name_blank_choice(self, "treatment", "emoji_use", label=_("Not defined"))
        # The brand's own traits stay ticked beside the suggested ones.
        posted = self.data.getlist("tone_traits") if hasattr(self.data, "getlist") else self.data.get("tone_traits")
        offered = _terms([*map(str, SUGGESTED_TRAITS), *self.instance.tone_traits, *(posted or [])])
        self.fields["tone_traits"].choices = [(trait, trait) for trait in offered]
        for name in ("words_use", "words_avoid"):
            self.initial[name] = ", ".join(getattr(self.instance, name))

    def clean(self):
        cleaned = super().clean()
        traits = _terms([*cleaned.get("tone_traits", []), *_terms(cleaned.get("other_traits"))])
        if len(traits) > MAX_TONE_TRAITS:
            self.add_error(
                "tone_traits", _("Choose up to %(max)d traits, so the voice stays clear.") % {"max": MAX_TONE_TRAITS}
            )
        cleaned["tone_traits"] = traits
        for name in ("words_use", "words_avoid"):
            cleaned[name] = _terms(cleaned.get(name))
        return cleaned


class LinkForm(forms.ModelForm):
    """Where a call to action leads, and the brand's addresses: one per kind it has, and links it names itself.

    A named link may say which group it belongs to (e.g. "Landing pages"), a
    name typed freely: links that share it are listed together. Every address
    may say when content should send people to it (``<kind>_use``,
    ``other_use_N``), which is what agents choose a link by; a kind left blank
    follows ``services.CONTACT_USES``, shown as the field's placeholder.

    The edit window draws it with ``fields_template``: the addresses in use
    show, and each other kind is a suggestion that uncovers its field.
    """

    fields_template = "brand_profile/partials/_link_fields.html"

    class Meta:
        model = BrandProfile
        fields = ["default_link", "default_cta"]
        labels = {"default_link": _("Default link"), "default_cta": _("Call to action")}
        help_texts = {"default_link": _("Where a post sends people when it has no link of its own.")}
        widgets = {
            "default_link": forms.TextInput(attrs={**INPUT, "placeholder": "https://"}),
            "default_cta": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Talk to us")}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for kind, label in services.CONTACT_KINDS.items():
            placeholder = NETWORKS.get(kind, {}).get("placeholder", "https://")
            self.fields[kind] = forms.CharField(
                label=label,
                required=False,
                max_length=300,
                initial=self.instance.contacts.get(kind, ""),
                widget=forms.TextInput(attrs={**INPUT, "placeholder": placeholder}),
            )
            self.fields[f"{kind}_use"] = self._use_field(
                _("%(name)s: when to use") % {"name": label},
                initial=(self.instance.contacts.get("uses") or {}).get(kind, ""),
                placeholder=services.CONTACT_USES.get(kind, ""),
            )
        others = self.instance.contacts.get("other") or []
        for number in range(1, services.MAX_OTHER_LINKS + 1):
            kept = others[number - 1] if number <= len(others) else {}
            self.fields[f"other_label_{number}"] = forms.CharField(
                label=_("Link %(number)d: name") % {"number": number},
                required=False,
                max_length=40,
                initial=kept.get("label", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": _("Name, e.g. Blog, Store"),
                        "aria-label": _("Link %(number)d: name") % {"number": number},
                    }
                ),
            )
            self.fields[f"other_group_{number}"] = forms.CharField(
                label=_("Link %(number)d: group") % {"number": number},
                required=False,
                max_length=40,
                initial=kept.get("group", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": _("Group (optional)"),
                        "aria-label": _("Link %(number)d: group") % {"number": number},
                        "list": "brand-link-groups",
                        "data-group": "",
                    }
                ),
            )
            self.fields[f"other_url_{number}"] = forms.CharField(
                label=_("Link %(number)d: address") % {"number": number},
                required=False,
                max_length=300,
                initial=kept.get("url", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": "https://",
                        "aria-label": _("Link %(number)d: address") % {"number": number},
                    }
                ),
            )
            self.fields[f"other_use_{number}"] = self._use_field(
                _("Link %(number)d: when to use") % {"number": number},
                initial=kept.get("use", ""),
                placeholder=_("e.g. When the content talks to agencies"),
            )

    def main_fields(self) -> list:
        return [self["default_link"], self["default_cta"]]

    @staticmethod
    def _use_field(label, *, initial, placeholder) -> forms.CharField:
        """When content should send people to a link, in the brand's words."""
        return forms.CharField(
            label=label,
            required=False,
            max_length=USE_LENGTH,
            initial=initial,
            widget=forms.TextInput(attrs={**INPUT, "placeholder": placeholder, "aria-label": label}),
        )

    def kind_rows(self) -> list[dict]:
        """Each kind of address with its field; ``open`` when it holds something or has an error to show."""
        return [
            {
                "kind": kind,
                "field": self[kind],
                "use": self[f"{kind}_use"],
                "open": bool(self[kind].value() or self[kind].errors),
            }
            for kind in services.CONTACT_KINDS
        ]

    def other_rows(self) -> list[dict]:
        rows = []
        for number in range(1, services.MAX_OTHER_LINKS + 1):
            label, url = self[f"other_label_{number}"], self[f"other_url_{number}"]
            rows.append(
                {
                    "group": self[f"other_group_{number}"],
                    "label": label,
                    "url": url,
                    "use": self[f"other_use_{number}"],
                    "open": bool(label.value() or url.value() or label.errors or url.errors),
                }
            )
        return rows

    def clean_default_link(self):
        raw = self.cleaned_data["default_link"]
        link = normalize_url(raw)
        if raw and not link:
            raise forms.ValidationError(_("Enter a valid address, like https://mybrand.com."))
        return link

    def clean(self):
        cleaned = super().clean()
        contacts = {}
        uses = {}
        for kind in services.CONTACT_KINDS:
            value = (cleaned.get(kind) or "").strip()
            if not value:
                continue
            if not services.contact_url(kind, value):
                self.add_error(kind, _("This does not look like a valid address."))
                continue
            contacts[kind] = normalize_url(value) if kind == "website" else value
            use = (cleaned.get(f"{kind}_use") or "").strip()
            if use:
                uses[kind] = use
        if uses:
            contacts["uses"] = uses
        others = []
        for number in range(1, services.MAX_OTHER_LINKS + 1):
            label = (cleaned.get(f"other_label_{number}") or "").strip()
            raw = (cleaned.get(f"other_url_{number}") or "").strip()
            if not raw:
                continue
            url = normalize_url(raw)
            if not url:
                self.add_error(f"other_url_{number}", _("This does not look like a valid address."))
            elif not label:
                self.add_error(f"other_label_{number}", _("Give this link a name."))
            else:
                extra = {key: (cleaned.get(f"other_{key}_{number}") or "").strip() for key in ("group", "use")}
                others.append({"label": label, "url": url, **{key: text for key, text in extra.items() if text}})
        if others:
            contacts["other"] = others
        cleaned["contacts"] = contacts
        return cleaned

    def save(self, commit=True):
        self.instance.contacts = self.cleaned_data["contacts"]
        return super().save(commit)


class ItemForm(forms.ModelForm):
    """One item of a list the profile keeps (``limit`` at most). Takes the profile it belongs to."""

    limit = 0

    def __init__(self, *args, profile: BrandProfile, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile = profile

    def clean(self):
        cleaned = super().clean()
        if (
            self.instance._state.adding
            and type(self.instance).objects.filter(profile=self.profile).count() >= self.limit
        ):
            raise forms.ValidationError(
                _("This list keeps up to %(max)d items. Remove one to add another.") % {"max": self.limit}
            )
        return cleaned

    def save(self, commit=True):
        self.instance.profile = self.profile
        return super().save(commit)


class ReferenceTextForm(ItemForm):
    """A reference text, typed or taken from one of the brand's published posts.

    The form draws its own fields (``fields_template``): the brand's recent posts
    beside the text, a click on one copying its caption there to be adjusted.
    ``post`` travels hidden; it still fills an empty text on its own, which is
    how an agent names a post without sending its caption.
    """

    fields_template = "brand_profile/partials/_reference_fields.html"

    post = forms.ModelChoiceField(queryset=Post.objects.none(), required=False, widget=forms.HiddenInput)

    class Meta:
        model = BrandReferenceText
        fields = ["title", "body"]
        labels = {"title": _("Title"), "body": _("Text")}
        help_texts = {
            "title": _("Only to find it in the list."),
            "body": _("Paste it exactly as it was published: agents learn the brand's voice from it."),
        }
        widgets = {
            "title": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Caption of the anniversary post")}),
            "body": _textarea(8),
        }

    limit = services.MAX_REFERENCE_TEXTS

    def __init__(self, *args, profile: BrandProfile, **kwargs):
        super().__init__(*args, profile=profile, **kwargs)
        self.fields["title"].required = False
        self.fields["body"].required = False
        published = (
            Post.objects.for_workspace(profile.workspace_id)
            .filter(published_at__isnull=False)
            .exclude(caption="")
            .order_by("-published_at")
        )
        longest = BrandReferenceText._meta.get_field("body").max_length
        #: The posts the window offers: ``{"id", "title", "caption", "published_at"}``, newest first.
        self.recent_posts = [
            {
                "id": post.pk,
                "title": post.title,
                "caption": post.caption.strip()[:longest],
                "published_at": post.published_at,
            }
            for post in published[:RECENT_POSTS]
        ]
        post_field = self.fields["post"]
        if self.recent_posts and isinstance(post_field, forms.ModelChoiceField):
            post_field.queryset = published
        else:
            # A brand that has published nothing has no post to offer.
            del self.fields["post"]

    def clean(self):
        cleaned = super().clean()
        post = cleaned.get("post")
        body = (cleaned.get("body") or "").strip()
        title = (cleaned.get("title") or "").strip()
        if not body and post:
            body = post.caption.strip()[: BrandReferenceText._meta.get_field("body").max_length]
        if not body:
            self.add_error("body", _("Write the text or pick one of the published posts."))
        if not title:
            first_line = body.splitlines()[0] if body else ""
            title = ((post.title if post else "") or first_line)[
                : BrandReferenceText._meta.get_field("title").max_length
            ]
        cleaned["body"], cleaned["title"] = body, title
        return cleaned


class OfferingForm(ItemForm):
    """One offer: a product or a service, which sets the examples its fields show.

    Its objections are typed in pairs, ``objection_N`` and ``answer_N``.

    The form draws its own fields (``fields_template``). ``objections`` is not drawn: it is how an agent may send them all at once,
    as a list of sentences or of ``{"objection", "answer"}``, which is spread
    over the pairs before the form is read.
    """

    limit = 12
    fields_template = "brand_profile/partials/_offer_fields.html"

    #: The example each field shows, by the kind of offer picked in ``kind``.
    EXAMPLES = {
        "name": {
            BrandOffer.Kind.PRODUCT: _("e.g. Organic cotton T-shirt"),
            BrandOffer.Kind.SERVICE: _("e.g. Monthly social media management"),
        },
        "description": {
            BrandOffer.Kind.PRODUCT: _("What it is, what it is made of and what comes with it."),
            BrandOffer.Kind.SERVICE: _("What is done, how it works and what the customer receives."),
        },
        "audience": {
            BrandOffer.Kind.PRODUCT: _("e.g. People who want basic clothes that last and are made responsibly."),
            BrandOffer.Kind.SERVICE: _("e.g. Small companies without a marketing team of their own."),
        },
        "problem": {
            BrandOffer.Kind.PRODUCT: _("e.g. T-shirts that lose their shape after a few washes."),
            BrandOffer.Kind.SERVICE: _("e.g. Posting without a plan and seeing no result."),
        },
        "differentiator": {
            BrandOffer.Kind.PRODUCT: _("e.g. Certified cotton, made in Brazil, free exchange for 30 days."),
            BrandOffer.Kind.SERVICE: _("e.g. A monthly plan, a report with numbers and no lock-in contract."),
        },
        "price_text": {
            BrandOffer.Kind.PRODUCT: _("e.g. R$ 89.90"),
            BrandOffer.Kind.SERVICE: _("e.g. From R$ 1,200 a month"),
        },
    }
    objections = forms.Field(required=False)

    class Meta:
        model = BrandOffer
        fields = [
            "kind",
            "name",
            "description",
            "audience",
            "problem",
            "differentiator",
            "price_policy",
            "price_text",
        ]
        labels = {
            "kind": _("Is it a product or a service?"),
            "name": _("Name"),
            "description": _("Description"),
            "audience": _("Who it is for"),
            "problem": _("Problem it solves"),
            "differentiator": _("Differentiator"),
            "price_policy": _("May the price be mentioned?"),
            "price_text": _("Price"),
        }
        help_texts = {
            "kind": _("The examples in the fields below follow what you choose."),
            "description": _("What it is and what comes with it, in up to 300 characters."),
            "differentiator": _("Why a customer picks this one and not another."),
            "price_policy": _("Agents only write about the price the way you allow here."),
            "price_text": _("As it should be written in a post."),
        }
        widgets = {
            "kind": forms.RadioSelect(attrs=CHIP_INPUT),
            "name": forms.TextInput(attrs=INPUT),
            "description": _textarea(2),
            "audience": _textarea(2),
            "problem": _textarea(2),
            "differentiator": _textarea(2),
            "price_policy": forms.RadioSelect(attrs=CHIP_INPUT),
            "price_text": forms.TextInput(attrs=INPUT),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        kind = self.fields["kind"]
        kind.required = True
        kind.choices = BrandOffer.Kind.choices
        self.fields["price_policy"].choices = BrandOffer.PricePolicy.choices
        kind_examples(self, self.EXAMPLES)
        kept = self.instance.objection_pairs
        pair_names = [name for number in range(1, MAX_OBJECTIONS + 1) for name in self._pair(number)]
        if self.is_bound and "objections" in self.data and not any(name in self.data for name in pair_names):
            posted = hasattr(self.data, "getlist")
            raw = "\n".join(self.data.getlist("objections")) if posted else self.data["objections"]
            data = self.data.copy()
            for number, pair in enumerate(objection_pairs(raw), start=1):
                data[f"objection_{number}"], data[f"answer_{number}"] = pair["objection"], pair["answer"]
            self.data = data
        for number in range(1, MAX_OBJECTIONS + 1):
            pair = kept[number - 1] if number <= len(kept) else {}
            self.fields[f"objection_{number}"] = forms.CharField(
                label=_("Objection %(number)d") % {"number": number},
                required=False,
                max_length=120,
                initial=pair.get("objection", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": _("What the customer says, e.g. It is too expensive"),
                        "aria-label": _("Objection %(number)d") % {"number": number},
                    }
                ),
            )
            self.fields[f"answer_{number}"] = forms.CharField(
                label=_("Answer %(number)d") % {"number": number},
                required=False,
                max_length=300,
                initial=pair.get("answer", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": _("How the brand answers it"),
                        "aria-label": _("Answer %(number)d") % {"number": number},
                    }
                ),
            )

    @staticmethod
    def _pair(number: int) -> tuple[str, str]:
        return f"objection_{number}", f"answer_{number}"

    def objection_rows(self) -> list[dict]:
        rows = []
        for number in range(1, MAX_OBJECTIONS + 1):
            objection, answer = (self[name] for name in self._pair(number))
            rows.append(
                {
                    "objection": objection,
                    "answer": answer,
                    # A pair starts uncovered when it holds something or has an error to show.
                    "open": bool(objection.value() or answer.value() or objection.errors or answer.errors),
                }
            )
        return rows

    def clean(self):
        cleaned = super().clean()
        pairs = []
        for number in range(1, MAX_OBJECTIONS + 1):
            objection_name, answer_name = self._pair(number)
            objection, answer = cleaned.get(objection_name) or "", cleaned.get(answer_name) or ""
            if answer.strip() and not objection.strip():
                self.add_error(objection_name, _("Write the objection this answers."))
            pairs.append({"objection": objection, "answer": answer})
        cleaned["objections"] = objection_pairs(pairs)
        return cleaned

    def save(self, commit=True):
        self.instance.objections = self.cleaned_data["objections"]
        if self.instance._state.adding:
            last = self.profile.offers.order_by("-position").values_list("position", flat=True).first()
            self.instance.position = 0 if last is None else last + 1
        return super().save(commit)


class ProofForm(ItemForm):
    """One proof. Its kind sets the examples the text and the author show."""

    limit = 12

    EXAMPLES = {
        "text": {
            BrandProof.Kind.CASE: _("e.g. +320% leads in 3 months for a technology company."),
            BrandProof.Kind.TESTIMONIAL: _(
                "The customer's own words, e.g. In two months the site was paying for itself."
            ),
            BrandProof.Kind.CLIENT: _("e.g. We look after the social media of a chain of 12 building supply stores."),
            BrandProof.Kind.CERTIFICATION: _("e.g. Google Partner agency since 2021."),
        },
        "author": {
            BrandProof.Kind.CASE: _("The customer of the case, e.g. Bem Viver Clinic"),
            BrandProof.Kind.TESTIMONIAL: _("Who said it, e.g. Ana Souza, owner of Padaria Ana"),
            BrandProof.Kind.CLIENT: _("The customer's name, e.g. Casa & Obra"),
            BrandProof.Kind.CERTIFICATION: _("Who issued it, e.g. Google"),
        },
    }

    class Meta:
        model = BrandProof
        fields = ["kind", "text", "author", "can_cite"]
        labels = {
            "kind": _("What kind of proof is it?"),
            "text": _("The proof"),
            "author": _("Who said it or who it is about"),
            "can_cite": _("May be mentioned in the content"),
        }
        help_texts = {
            "text": _("Write it the way it may appear in a post: agents use it as written."),
            "author": _("Optional. It heads the proof in the list."),
            "can_cite": _("Switched off, the proof stays here for the team and agents do not receive it."),
        }
        widgets = {
            "kind": forms.RadioSelect(attrs=CHIP_INPUT),
            "text": _textarea(4),
            "author": forms.TextInput(attrs=INPUT),
            "can_cite": forms.CheckboxInput(attrs={"class": "w-4 h-4 accent-brand-700 cursor-pointer"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = BrandProof.Kind.choices
        kind_examples(self, self.EXAMPLES)


class PersonaForm(ItemForm):
    limit = 6
    rows = (
        ("name", "segment"),
        ("summary",),
        ("knowledge",),
        ("channels",),
        ("pains", "desires"),
        ("notes",),
    )

    channels = forms.CharField(
        label=_("Where they consume content"),
        required=False,
        help_text=_("Type a word and press Enter or a comma."),
        widget=_tags("terms", 0, _("e.g. Instagram, YouTube, business blogs")),
    )
    pains = forms.CharField(
        label=_("Pains"),
        required=False,
        help_text=_("What bothers them today. Type one and press Enter."),
        widget=_tags("lines", 5, _("e.g. Has no time to post")),
    )
    desires = forms.CharField(
        label=_("Desires"),
        required=False,
        help_text=_("What they want to reach. Type one and press Enter."),
        widget=_tags("lines", 5, _("e.g. Sell more without depending on ads")),
    )

    class Meta:
        model = BrandPersona
        fields = ["name", "summary", "segment", "knowledge", "channels", "pains", "desires", "notes"]
        labels = {
            "name": _("Name"),
            "summary": _("Who they are, in one sentence"),
            "segment": _("Segment or size"),
            "knowledge": _("How much do they know about what the brand sells?"),
            "notes": _("Other information"),
        }
        help_texts = {
            "name": _("A nickname that reminds the team who this is."),
            "knowledge": _("Agents explain more to a beginner and go straight to the point with an advanced one."),
            "notes": _("Whatever else helps to talk to them: age, routine, words they use, what they already tried."),
        }
        widgets = {
            "name": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Mariana, entrepreneur")}),
            "summary": _textarea(2, _("e.g. Owns a small shop, does everything herself and has little time.")),
            "segment": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Local shops with up to 10 employees")}),
            "knowledge": forms.RadioSelect(attrs=CHIP_INPUT),
            "notes": _textarea(3),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["knowledge"].choices = [("", _("Not defined")), *BrandPersona.Knowledge.choices]
        self.initial["channels"] = ", ".join(self.instance.channels)
        for name in ("pains", "desires"):
            self.initial[name] = "\n".join(getattr(self.instance, name))

    def clean_channels(self):
        return _terms(self.cleaned_data["channels"])

    def clean_pains(self):
        return _lines(self.cleaned_data["pains"], 5, 160)

    def clean_desires(self):
        return _lines(self.cleaned_data["desires"], 5, 160)


class StrategyForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["strategy"]
        labels = {"strategy": _("Content strategy")}
        help_texts = {"strategy": _("The general direction: what the content should achieve and how.")}
        widgets = {
            "strategy": _textarea(
                4, _("e.g. Teach before selling: three posts that help for each one that offers something.")
            )
        }


class FormatsForm(forms.ModelForm):
    formats = forms.MultipleChoiceField(
        label=_("Formats the brand publishes"),
        required=False,
        help_text=_("Agents suggest only the formats ticked here."),
        choices=list(FORMATS.items()),
        widget=forms.CheckboxSelectMultiple(attrs=CHIP_INPUT),
    )

    class Meta:
        model = BrandProfile
        fields = ["formats"]


class RhythmForm(forms.ModelForm):
    """The days the brand publishes on, with the monthly goal the dashboard already follows."""

    MONTHLY_GOAL_MAX = 999

    weekdays = forms.TypedMultipleChoiceField(
        label=_("Days it publishes on"),
        required=False,
        help_text=_("The days agents plan posts for."),
        coerce=int,
        choices=list(WEEKDAYS.items()),
        widget=forms.CheckboxSelectMultiple(attrs=CHIP_INPUT),
    )
    monthly_post_goal = forms.IntegerField(
        label=_("Posts per month"),
        required=False,
        min_value=1,
        max_value=MONTHLY_GOAL_MAX,
        help_text=_("The same goal the dashboard follows. Leave it empty for none."),
        widget=forms.NumberInput(attrs=INPUT),
    )

    class Meta:
        model = BrandProfile
        fields = ["weekdays"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["monthly_post_goal"].initial = self.instance.workspace.monthly_post_goal

    def clean_weekdays(self):
        return sorted(set(self.cleaned_data["weekdays"]))

    def save(self, commit=True):
        profile = super().save(commit)
        workspace = profile.workspace
        workspace.monthly_post_goal = self.cleaned_data["monthly_post_goal"]
        workspace.save(update_fields=["monthly_post_goal", "updated_at"])
        return profile


class ThemesForm(forms.ModelForm):
    themes = forms.CharField(
        label=_("Recurring themes"),
        required=False,
        help_text=_("Type one and press Enter, in the order they matter."),
        widget=_tags("lines", 15, _("e.g. Mistakes that hurt results")),
    )

    class Meta:
        model = BrandProfile
        fields = ["themes"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["themes"] = "\n".join(self.instance.themes)

    def clean_themes(self):
        return _lines(self.cleaned_data["themes"], 15, 120)


class RulesForm(forms.ModelForm):
    """Writing rules: the other calls to action the brand uses and what to say or never say."""

    LISTS = {"extra_ctas": (8, 60), "dos": (8, 160), "donts": (8, 160)}

    extra_ctas = forms.CharField(
        label=_("Other calls to action"),
        required=False,
        help_text=_("Type one and press Enter."),
        widget=_tags("lines", 8, _("e.g. Ask for a quote on WhatsApp")),
    )
    dos = forms.CharField(
        label=_("Do (say it like this)"),
        required=False,
        help_text=_("Type one and press Enter."),
        widget=_tags("lines", 8, _("e.g. Grow your results with strategy.")),
    )
    donts = forms.CharField(
        label=_("Don't (avoid this)"),
        required=False,
        help_text=_("Type one and press Enter."),
        widget=_tags("lines", 8, _("e.g. Guaranteed results overnight.")),
    )

    class Meta:
        model = BrandProfile
        fields = ["extra_ctas", "dos", "donts"]

    rows = (("extra_ctas",), ("dos", "donts"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.LISTS:
            self.initial[name] = "\n".join(getattr(self.instance, name))

    def clean(self):
        cleaned = super().clean()
        for name, (limit, length) in self.LISTS.items():
            cleaned[name] = _lines(cleaned.get(name), limit, length)
        return cleaned


class PaletteForm(forms.ModelForm):
    """The brand's colours: its two main ones, kept on the workspace, and up to ``EXTRA`` more with a name each.

    The edit window draws it with ``fields_template``: each code beside a colour
    picker that writes it, and each extra colour's code and name on one line.
    Every extra line is in the page; the window shows the ones in use and
    uncovers another when asked.
    """

    EXTRA = 12
    fields_template = "brand_profile/partials/_palette_fields.html"
    # The code field of a row: typing a whole code moves the row's picker (``swatch``) to it.
    CODE = {
        "x-ref": "code",
        "@input": "if (/^#[0-9a-fA-F]{6}$/.test($el.value)) $refs.swatch.value = $el.value",
        "autocomplete": "off",
    }

    primary_color = forms.CharField(label=_("Main colour"), required=False, max_length=7)
    secondary_color = forms.CharField(label=_("Secondary colour"), required=False, max_length=7)

    class Meta:
        model = BrandProfile
        fields: list[str] = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        workspace = self.instance.workspace
        for name in ("primary_color", "secondary_color"):
            self.fields[name].initial = getattr(workspace, name)
            self.fields[name].widget.attrs.update({**INPUT, **self.CODE, "placeholder": "#7C3AED"})
        for number in range(1, self.EXTRA + 1):
            kept = self.instance.palette[number - 1] if number <= len(self.instance.palette) else {}
            self.fields[f"name_{number}"] = forms.CharField(
                label=_("Colour %(number)d: name") % {"number": number},
                required=False,
                max_length=30,
                initial=kept.get("name", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": _("Name, e.g. Text, Background"),
                        "aria-label": _("Colour %(number)d: name") % {"number": number},
                    }
                ),
            )
            self.fields[f"color_{number}"] = forms.CharField(
                label=_("Colour %(number)d: code") % {"number": number},
                required=False,
                max_length=7,
                initial=kept.get("color", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        **self.CODE,
                        "placeholder": "#0F172A",
                        "aria-label": _("Colour %(number)d: code") % {"number": number},
                    }
                ),
            )

    def _row(self, code: str, name: str = "") -> dict:
        """A colour's fields and what its picker starts at (a picker only takes a six-digit code)."""
        value = str(self[code].value() or "").strip()
        return {
            "code": self[code],
            "name": self[name] if name else None,
            "swatch": value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else "#FFFFFF",
            # A line starts uncovered when it holds something or has an error to show.
            "open": bool(value or (name and (self[name].value() or self[name].errors)) or self[code].errors),
        }

    def main_rows(self) -> list[dict]:
        return [self._row("primary_color"), self._row("secondary_color")]

    def extra_rows(self) -> list[dict]:
        return [self._row(f"color_{number}", f"name_{number}") for number in range(1, self.EXTRA + 1)]

    def clean(self):
        cleaned = super().clean()
        for name in ("primary_color", "secondary_color"):
            cleaned[name] = (cleaned.get(name) or "").strip().upper()
            if not is_valid_hex_color(cleaned[name]):
                self.add_error(name, _("Use a colour code like #7C3AED."))
        palette = []
        for number in range(1, self.EXTRA + 1):
            color = (cleaned.get(f"color_{number}") or "").strip().upper()
            name = (cleaned.get(f"name_{number}") or "").strip()
            if not color:
                continue
            if not is_valid_hex_color(color):
                self.add_error(f"color_{number}", _("Use a colour code like #7C3AED."))
                continue
            palette.append({"name": name, "color": color})
        cleaned["palette"] = palette
        return cleaned

    def save(self, commit=True):
        self.instance.palette = self.cleaned_data["palette"]
        profile = super().save(commit)
        workspace = profile.workspace
        workspace.primary_color = self.cleaned_data["primary_color"]
        workspace.secondary_color = self.cleaned_data["secondary_color"]
        workspace.save(update_fields=["primary_color", "secondary_color", "updated_at"])
        return profile


class TypographyForm(forms.ModelForm):
    """The brand's typefaces: the one for titles, the one for texts and up to ``EXTRA`` more with their use.

    Drawn like the colours (``fields_template``): the extra lines in use show
    and the window uncovers another when asked.
    """

    EXTRA = 6
    fields_template = "brand_profile/partials/_typography_fields.html"

    class Meta:
        model = BrandProfile
        fields = ["heading_font", "body_font"]
        labels = {"heading_font": _("Font for titles"), "body_font": _("Font for texts")}
        widgets = {
            "heading_font": forms.TextInput(attrs={**INPUT, "placeholder": "Montserrat"}),
            "body_font": forms.TextInput(attrs={**INPUT, "placeholder": "Inter"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for number in range(1, self.EXTRA + 1):
            kept = self.instance.extra_fonts[number - 1] if number <= len(self.instance.extra_fonts) else {}
            self.fields[f"font_{number}"] = forms.CharField(
                label=_("Font %(number)d: name") % {"number": number},
                required=False,
                max_length=80,
                initial=kept.get("font", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": _("Font, e.g. Playfair Display"),
                        "aria-label": _("Font %(number)d: name") % {"number": number},
                    }
                ),
            )
            self.fields[f"use_{number}"] = forms.CharField(
                label=_("Font %(number)d: use") % {"number": number},
                required=False,
                max_length=60,
                initial=kept.get("use", ""),
                widget=forms.TextInput(
                    attrs={
                        **INPUT,
                        "placeholder": _("Used for, e.g. Quotes, numbers"),
                        "aria-label": _("Font %(number)d: use") % {"number": number},
                    }
                ),
            )

    def main_fields(self) -> list:
        return [self["heading_font"], self["body_font"]]

    def extra_rows(self) -> list[dict]:
        rows = []
        for number in range(1, self.EXTRA + 1):
            font, use = self[f"font_{number}"], self[f"use_{number}"]
            # A line starts uncovered when it holds something or has an error to show.
            rows.append({"font": font, "use": use, "open": bool(font.value() or use.value() or font.errors)})
        return rows

    def clean(self):
        cleaned = super().clean()
        fonts = []
        for number in range(1, self.EXTRA + 1):
            font = (cleaned.get(f"font_{number}") or "").strip()
            if font:
                fonts.append({"font": font, "use": (cleaned.get(f"use_{number}") or "").strip()})
        cleaned["extra_fonts"] = fonts
        return cleaned

    def save(self, commit=True):
        self.instance.extra_fonts = self.cleaned_data["extra_fonts"]
        return super().save(commit)


class ImageStyleForm(forms.ModelForm):
    image_style = forms.CharField(
        label=_("How the images look"),
        required=False,
        help_text=_("Type a word and press Enter or a comma."),
        widget=_tags("terms", 8, _("e.g. Modern, professional, human")),
    )

    class Meta:
        model = BrandProfile
        fields = ["image_style", "image_style_notes"]
        labels = {"image_style_notes": _("How the images should be produced")}
        widgets = {
            "image_style_notes": _textarea(
                3, _("e.g. Real photos of the team and the customers, natural light, no stock-photo look.")
            )
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["image_style"] = ", ".join(self.instance.image_style)

    def clean_image_style(self):
        return _terms(self.cleaned_data["image_style"])[:8]


#: A starting point for the usage guidelines, general enough for any brand. It has to
#: fit ``BrandProfile.guidelines`` in every language, with room left to adjust it.
GUIDELINES_STARTER = _(
    "LOGO\n"
    "- Always use the official files; never redraw, distort, tilt, outline or add a shadow.\n"
    "- Light background: the version with dark text. Dark background: the version with light text.\n"
    "- In small or square spaces, use the icon, never a cropped logo.\n"
    "- Keep clear space around the logo and keep it off photos or backgrounds that make it hard to read.\n"
    "\n"
    "COLOURS\n"
    "- The main colour is for emphasis: calls to action and points of attention, not large blocks of text.\n"
    "- Use only the brand's colours; don't create new shades.\n"
    "\n"
    "TYPOGRAPHY\n"
    "- Use only the brand's typefaces; don't swap them for similar ones.\n"
    "\n"
    "IMAGES\n"
    "- Use sharp, well-lit images in the brand's style.\n"
    "- Text over an image has to stay easy to read and must not cover faces or products."
)


class GuidelinesForm(forms.ModelForm):
    """The usage guidelines. The edit window draws the field with ``fields_template``,
    which adds the button that writes ``starter`` into it."""

    fields_template = "brand_profile/partials/_guidelines_fields.html"
    starter = GUIDELINES_STARTER

    class Meta:
        model = BrandProfile
        fields = ["guidelines"]
        labels = {"guidelines": _("Usage guidelines")}
        help_texts = {"guidelines": _("Rules for the logo, colours, typography and images.")}
        widgets = {
            "guidelines": _textarea(
                6, _("e.g. Never stretch the logo or place it over busy photos. Titles always in the main colour.")
            )
        }


#: The form that edits each card kept on the profile itself.
CARD_FORMS: dict[str, type[forms.ModelForm]] = {
    "brand": BrandForm,
    "offer": OfferForm,
    "audience": AudienceForm,
    "differentiator": DifferentiatorForm,
    "objective": ObjectiveForm,
    "tone": ToneForm,
    "link": LinkForm,
    "strategy": StrategyForm,
    "formats": FormatsForm,
    "rhythm": RhythmForm,
    "themes": ThemesForm,
    "rules": RulesForm,
    "palette": PaletteForm,
    "typography": TypographyForm,
    "image_style": ImageStyleForm,
    "guidelines": GuidelinesForm,
}

#: The form of each kind of item the profile lists.
ITEM_FORMS: dict[str, type[ItemForm]] = {
    "reference": ReferenceTextForm,
    "offering": OfferingForm,
    "proof": ProofForm,
    "persona": PersonaForm,
}
