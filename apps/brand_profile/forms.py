"""The brand profile's forms: one per card kept on the profile itself, one per kind of item it lists.

The web page and the agents' suggestions go through the same forms, so a value
is checked the same way wherever it comes from.
"""

from __future__ import annotations

from django import forms
from django.utils.dates import WEEKDAYS
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from apps.bio.blocks import NETWORKS, normalize_url
from apps.common.validators import is_valid_hex_color
from apps.composer.models import Post
from apps.contacts.services import clean_tags

from . import services
from .models import FORMATS, BrandOffer, BrandPersona, BrandProfile, BrandProof, BrandReferenceText

INPUT = {"class": "form-input-styled"}
# A choice drawn as a chip hides its box: the chip itself shows as ticked.
CHIP_INPUT = {"class": "sr-only"}

MAX_TONE_TRAITS = 5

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


def _name_blank_choice(form, *names) -> None:
    """Show the empty option of each select as "Select" instead of Django's dashes."""
    for name in names:
        field = form.fields[name]
        field.choices = [("", _("Select")), *[choice for choice in field.choices if choice[0] != ""]]


def _textarea(rows: int, placeholder="") -> forms.Textarea:
    return forms.Textarea(attrs={**INPUT, "rows": rows, "placeholder": placeholder})


class BrandForm(forms.ModelForm):
    """The brand's own card. The short description is the workspace's, shown across the app."""

    description = forms.CharField(
        label=_("Short description"),
        max_length=500,
        required=False,
        widget=_textarea(3, _("What the brand does, in one or two sentences.")),
    )

    class Meta:
        model = BrandProfile
        fields = ["category", "service_area", "about"]
        labels = {
            "category": _("Category"),
            "service_area": _("Where it serves"),
            "about": _("About the brand"),
        }
        help_texts = {"about": _("History, mission and values, in your own words.")}
        widgets = {
            "category": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Digital marketing agency")}),
            "service_area": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. All of Brazil, mainly the South")}),
            "about": _textarea(4),
        }

    field_order = ["category", "description", "service_area", "about"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["description"].initial = self.instance.workspace.description

    def save(self, commit=True):
        profile = super().save(commit)
        workspace = profile.workspace
        workspace.description = self.cleaned_data["description"]
        workspace.save(update_fields=["description", "updated_at"])
        return profile


class OfferForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["offer_summary"]
        labels = {"offer_summary": _("What the brand sells")}
        help_texts = {"offer_summary": _("Products, services or solutions, the way you would tell a customer.")}
        widgets = {"offer_summary": _textarea(4)}


class AudienceForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["audience_summary"]
        labels = {"audience_summary": _("Ideal customer in one sentence")}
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
        widgets = {"differentiator": _textarea(3)}


class ObjectiveForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["objective", "focus", "focus_until"]
        labels = {
            "objective": _("Current objective"),
            "focus": _("Focus of the moment"),
            "focus_until": _("Focus valid until"),
        }
        help_texts = {
            "focus": _("A launch, a campaign or a theme the content should favour for now."),
            "focus_until": _("After this day the focus stops guiding the content."),
        }
        widgets = {
            "objective": forms.Select(attrs=INPUT),
            "focus": forms.TextInput(attrs=INPUT),
            "focus_until": forms.DateInput(attrs={**INPUT, "type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _name_blank_choice(self, "objective")

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("focus"):
            cleaned["focus_until"] = None
        return cleaned


class ToneForm(forms.ModelForm):
    tone_traits = forms.MultipleChoiceField(
        label=_("How the brand sounds"),
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs=CHIP_INPUT),
    )
    other_traits = forms.CharField(
        label=_("Other traits"),
        required=False,
        help_text=_("Separate them with commas."),
        widget=forms.TextInput(attrs=INPUT),
    )
    formality = forms.TypedChoiceField(
        label=_("Formality"),
        required=False,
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
        help_text=_("Separate them with commas."),
        widget=_textarea(2),
    )
    words_avoid = forms.CharField(
        label=_("Words to avoid"),
        required=False,
        help_text=_("Separate them with commas."),
        widget=_textarea(2),
    )

    class Meta:
        model = BrandProfile
        fields = ["tone_traits", "formality", "treatment", "emoji_use", "words_use", "words_avoid"]
        labels = {"treatment": _("How to address the reader"), "emoji_use": _("Emojis")}
        widgets = {"treatment": forms.Select(attrs=INPUT), "emoji_use": forms.Select(attrs=INPUT)}

    field_order = ["tone_traits", "other_traits", "formality", "treatment", "emoji_use", "words_use", "words_avoid"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _name_blank_choice(self, "treatment", "emoji_use")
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
    website = forms.CharField(label=services.CONTACT_KINDS["website"], required=False, max_length=300)
    instagram = forms.CharField(label=NETWORKS["instagram"]["label"], required=False, max_length=300)
    whatsapp = forms.CharField(label=NETWORKS["whatsapp"]["label"], required=False, max_length=300)
    linkedin = forms.CharField(label=NETWORKS["linkedin"]["label"], required=False, max_length=300)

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
        for kind in services.CONTACT_KINDS:
            field = self.fields[kind]
            field.widget.attrs.update({**INPUT, "placeholder": NETWORKS.get(kind, {}).get("placeholder", "https://")})
            field.initial = self.instance.contacts.get(kind, "")

    def clean_default_link(self):
        raw = self.cleaned_data["default_link"]
        link = normalize_url(raw)
        if raw and not link:
            raise forms.ValidationError(_("Enter a valid address, like https://mybrand.com."))
        return link

    def clean(self):
        cleaned = super().clean()
        contacts = {}
        for kind in services.CONTACT_KINDS:
            value = (cleaned.get(kind) or "").strip()
            if not value:
                continue
            if not services.contact_url(kind, value):
                self.add_error(kind, _("This does not look like a valid address."))
                continue
            contacts[kind] = normalize_url(value) if kind == "website" else value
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
    """A reference text, typed or taken from one of the brand's published posts."""

    post = forms.ModelChoiceField(
        label=_("Or use a published post"),
        queryset=Post.objects.none(),
        required=False,
        empty_label=_("Choose a post"),
        help_text=_("Its caption becomes the text when you leave the text empty."),
        widget=forms.Select(attrs=INPUT),
    )

    class Meta:
        model = BrandReferenceText
        fields = ["title", "body"]
        labels = {"title": _("Title"), "body": _("Text")}
        widgets = {"title": forms.TextInput(attrs=INPUT), "body": _textarea(8)}

    field_order = ["title", "body", "post"]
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
        recent = [(post.pk, (post.title or post.caption)[:80]) for post in published[:RECENT_POSTS]]
        post_field = self.fields["post"]
        if recent and isinstance(post_field, forms.ModelChoiceField):
            post_field.queryset = published
            post_field.choices = [("", post_field.empty_label), *recent]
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
            self.add_error("body", _("Write the text or choose a published post."))
        if not title:
            first_line = body.splitlines()[0] if body else ""
            title = ((post.title if post else "") or first_line)[
                : BrandReferenceText._meta.get_field("title").max_length
            ]
        cleaned["body"], cleaned["title"] = body, title
        return cleaned


class OfferingForm(ItemForm):
    limit = 12

    objections = forms.CharField(
        label=_("Common objections"),
        required=False,
        help_text=_("One per line, up to 6."),
        widget=_textarea(3, _("e.g. It is too expensive")),
    )

    class Meta:
        model = BrandOffer
        fields = [
            "name",
            "description",
            "audience",
            "problem",
            "differentiator",
            "price_policy",
            "price_text",
            "objections",
        ]
        labels = {
            "name": _("Name"),
            "description": _("Description"),
            "audience": _("Who it is for"),
            "problem": _("Problem it solves"),
            "differentiator": _("Differentiator"),
            "price_policy": _("May the price be mentioned?"),
            "price_text": _("Price"),
        }
        help_texts = {"price_text": _("As it should be written, e.g. From R$ 1,200 a month.")}
        widgets = {
            "name": forms.TextInput(attrs=INPUT),
            "description": _textarea(2),
            "audience": _textarea(2),
            "problem": _textarea(2),
            "differentiator": _textarea(2),
            "price_policy": forms.Select(attrs=INPUT),
            "price_text": forms.TextInput(attrs=INPUT),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["objections"] = "\n".join(self.instance.objections)

    def clean_objections(self):
        return _lines(self.cleaned_data["objections"], 6, 120)

    def save(self, commit=True):
        if self.instance._state.adding:
            last = self.profile.offers.order_by("-position").values_list("position", flat=True).first()
            self.instance.position = 0 if last is None else last + 1
        return super().save(commit)


class ProofForm(ItemForm):
    limit = 12

    class Meta:
        model = BrandProof
        fields = ["kind", "text", "author", "can_cite"]
        labels = {
            "kind": _("Kind"),
            "text": _("Text"),
            "author": _("Who said it or who it is about"),
            "can_cite": _("May be mentioned in the content"),
        }
        widgets = {
            "kind": forms.Select(attrs=INPUT),
            "text": _textarea(4, _("e.g. +320% leads in 3 months for a technology company.")),
            "author": forms.TextInput(attrs=INPUT),
        }


class PersonaForm(ItemForm):
    limit = 6

    channels = forms.CharField(
        label=_("Where they consume content"),
        required=False,
        help_text=_("Separate them with commas."),
        widget=forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Instagram, YouTube, business blogs")}),
    )
    pains = forms.CharField(
        label=_("Pains"), required=False, help_text=_("One per line, up to 5."), widget=_textarea(3)
    )
    desires = forms.CharField(
        label=_("Desires"), required=False, help_text=_("One per line, up to 5."), widget=_textarea(3)
    )

    class Meta:
        model = BrandPersona
        fields = ["name", "summary", "segment", "knowledge", "channels", "pains", "desires", "notes"]
        labels = {
            "name": _("Name"),
            "summary": _("Who they are, in one sentence"),
            "segment": _("Segment or size"),
            "knowledge": _("Level of knowledge"),
            "notes": _("Other information"),
        }
        widgets = {
            "name": forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Mariana, entrepreneur")}),
            "summary": _textarea(2),
            "segment": forms.TextInput(attrs=INPUT),
            "knowledge": forms.Select(attrs=INPUT),
            "notes": _textarea(3),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _name_blank_choice(self, "knowledge")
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
        widgets = {"strategy": _textarea(4)}


class FormatsForm(forms.ModelForm):
    formats = forms.MultipleChoiceField(
        label=_("Formats the brand publishes"),
        required=False,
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
        help_text=_("One per line, in the order they matter, up to 15."),
        widget=_textarea(8, _("e.g. Mistakes that hurt results")),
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
        label=_("Other calls to action"), required=False, help_text=_("One per line, up to 8."), widget=_textarea(3)
    )
    dos = forms.CharField(
        label=_("Do (say it like this)"),
        required=False,
        help_text=_("One per line, up to 8."),
        widget=_textarea(3, _("e.g. Grow your results with strategy.")),
    )
    donts = forms.CharField(
        label=_("Don't (avoid this)"),
        required=False,
        help_text=_("One per line, up to 8."),
        widget=_textarea(3, _("e.g. Guaranteed results overnight.")),
    )

    class Meta:
        model = BrandProfile
        fields = ["extra_ctas", "dos", "donts"]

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
    """The brand's colours: its two main ones, kept on the workspace, and up to four more with a name each."""

    EXTRA = 4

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
            self.fields[name].widget.attrs.update({**INPUT, "placeholder": "#7C3AED"})
        for number in range(1, self.EXTRA + 1):
            kept = self.instance.palette[number - 1] if number <= len(self.instance.palette) else {}
            self.fields[f"name_{number}"] = forms.CharField(
                label=_("Colour %(number)d: name") % {"number": number},
                required=False,
                max_length=30,
                initial=kept.get("name", ""),
                widget=forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Text, Background, Support")}),
            )
            self.fields[f"color_{number}"] = forms.CharField(
                label=_("Colour %(number)d: code") % {"number": number},
                required=False,
                max_length=7,
                initial=kept.get("color", ""),
                widget=forms.TextInput(attrs={**INPUT, "placeholder": "#0F172A"}),
            )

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
    class Meta:
        model = BrandProfile
        fields = ["heading_font", "body_font"]
        labels = {"heading_font": _("Font for titles"), "body_font": _("Font for texts")}
        widgets = {
            "heading_font": forms.TextInput(attrs={**INPUT, "placeholder": "Montserrat"}),
            "body_font": forms.TextInput(attrs={**INPUT, "placeholder": "Inter"}),
        }


class ImageStyleForm(forms.ModelForm):
    image_style = forms.CharField(
        label=_("How the images look"),
        required=False,
        help_text=_("Up to 8 words, separated by commas."),
        widget=forms.TextInput(attrs={**INPUT, "placeholder": _("e.g. Modern, professional, human")}),
    )

    class Meta:
        model = BrandProfile
        fields = ["image_style", "image_style_notes"]
        labels = {"image_style_notes": _("How the images should be produced")}
        widgets = {"image_style_notes": _textarea(3)}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["image_style"] = ", ".join(self.instance.image_style)

    def clean_image_style(self):
        return _terms(self.cleaned_data["image_style"])[:8]


class GuidelinesForm(forms.ModelForm):
    class Meta:
        model = BrandProfile
        fields = ["guidelines"]
        labels = {"guidelines": _("Usage guidelines")}
        help_texts = {"guidelines": _("Rules for the logo, colours, typography and images.")}
        widgets = {"guidelines": _textarea(6)}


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
