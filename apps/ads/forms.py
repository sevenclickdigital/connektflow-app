import re
from decimal import Decimal

from django import forms
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.media_library.models import MediaAsset

from . import pinterest, services

COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
DATETIME_INPUT = forms.DateTimeInput(
    attrs={"type": "datetime-local", "class": "form-input-styled w-full"}, format="%Y-%m-%dT%H:%M"
)


def _input(**attrs):
    return forms.TextInput(attrs={"class": "form-input-styled w-full", **attrs})


def _multi(choices=()):
    return forms.MultipleChoiceField(required=False, choices=choices, widget=forms.CheckboxSelectMultiple)


def _looks_like(content: bytes, content_type: str) -> bool:
    """The file's first bytes match its declared type (JPEG or PNG), so a renamed file is refused."""
    if content_type == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    return content.startswith(b"\xff\xd8\xff")


def read_uploaded_image(image, *, types, max_bytes: int) -> tuple[bytes, str]:
    """The bytes and type of an image uploaded for an ad, refused (``ValidationError``)
    when it is missing, not one of ``types``, over ``max_bytes`` or not what it says it is."""
    if not image:
        raise forms.ValidationError(_("Choose the image of the ad."))
    content_type = (getattr(image, "content_type", "") or "").lower()
    if content_type == "image/jpg":
        content_type = "image/jpeg"
    if content_type not in types:
        raise forms.ValidationError(_("Use a JPG or PNG image."))
    if image.size > max_bytes:
        raise forms.ValidationError(_("The image is over %(size)s MB.") % {"size": max_bytes // (1024 * 1024)})
    content = image.read()
    if not _looks_like(content, content_type):
        raise forms.ValidationError(_("This file is not a JPG or PNG image."))
    return content, content_type


class StepsForm(forms.Form):
    """A form its page shows in steps. ``STEPS`` says which step each field belongs
    to, so a refused field reopens its step and "Next" can be held until the steps
    before it are right."""

    STEPS: dict[int, tuple[str, ...]] = {}

    def _set_choices(self, name, choices):
        field = self.fields[name]
        assert isinstance(field, forms.ChoiceField)
        field.choices = choices

    def first_step_with_errors(self) -> int:
        for step, names in self.STEPS.items():
            if any(name in self.errors for name in names):
                return step
        return 1

    def errors_up_to(self, step: int, *, skip: tuple[str, ...] = ()) -> dict[str, list[str]]:
        """The errors of the fields of steps 1 to ``step``, for the page to hold
        "Next" until they are gone. ``skip`` leaves out fields the page did not send."""
        names = [name for number, fields in self.STEPS.items() if number <= step for name in fields]
        return {name: [str(e) for e in self.errors[name]] for name in names if name in self.errors and name not in skip}


class AssetChoiceForm(forms.Form):
    """Ad account, Pixel and Page, offered from what the Meta sign-in reaches.

    The choices are filled by the view from Meta's lists, so a value that is not
    in them is refused here as well as re-checked by ``services.choose_assets``.
    """

    ad_account_id = forms.ChoiceField(label=_("Ad account"))
    pixel_id = forms.ChoiceField(label=_("Pixel"), required=False)
    page_id = forms.ChoiceField(label=_("Facebook Page"), required=False)

    def __init__(self, *args, choices: services.AssetChoices, **kwargs):
        super().__init__(*args, **kwargs)
        account_field = self.fields["ad_account_id"]
        pixel_field = self.fields["pixel_id"]
        page_field = self.fields["page_id"]
        assert isinstance(account_field, forms.ChoiceField)
        assert isinstance(pixel_field, forms.ChoiceField)
        assert isinstance(page_field, forms.ChoiceField)
        account_field.choices = [
            (a.id, f"{a.name} · {a.currency}" + ("" if a.is_active else f" ({_('inactive')})"))
            for a in choices.accounts
        ]
        pixel_field.choices = [("", _("No Pixel"))] + [(p.id, p.name) for p in choices.pixels]
        page_field.choices = [("", _("No Page"))] + [(p.id, p.name) for p in choices.pages]
        self.has_pages = bool(choices.pages)

    def clean_page_id(self):
        """With Pages to choose from, one is required: no campaign is created without it.
        An ad account with none is still saved, to follow its campaigns."""
        page_id = self.cleaned_data["page_id"]
        if self.has_pages and not page_id:
            raise forms.ValidationError(_("Choose the Facebook Page your ads are published as."))
        return page_id


class InterestsField(forms.Field):
    """The interests picked in the search, posted one per input as ``<id>:<name>``.

    Meta tells whether an id is an interest when the ad set is created; here the id
    only has to look like one, and the name is what the page shows again.
    """

    widget = forms.MultipleHiddenInput
    MAX = 25

    def to_python(self, value) -> list[dict]:
        chosen: dict[str, dict] = {}
        for raw in value or []:
            interest_id, _sep, name = str(raw).partition(":")
            if not interest_id.isdigit() or len(interest_id) > 32:
                raise forms.ValidationError(_("Choose the interests from the search results."))
            chosen[interest_id] = {"id": interest_id, "name": name.strip()[:200]}
        if len(chosen) > self.MAX:
            raise forms.ValidationError(_("At most %(count)s interests.") % {"count": self.MAX})
        return list(chosen.values())


class AdCreativeForm(StepsForm):
    """The image ad itself: its image, texts, link and button. Shared by the new
    campaign form and the form that adds an ad to a campaign that exists.

    The image is one of the brand's gallery (``_offer_images``); the form still
    takes a new upload sent straight to the ad account (``image_source`` "upload").
    """

    image_source = forms.ChoiceField(
        choices=[("gallery", "gallery"), ("upload", "upload")],
        required=False,
        initial="gallery",
        widget=forms.HiddenInput,
    )
    image = forms.ModelChoiceField(
        label=_("Image"),
        queryset=MediaAsset.objects.none(),
        required=False,
        to_field_name="id",
        widget=forms.RadioSelect,
        error_messages={"invalid_choice": _("Choose one of the images of the gallery.")},
    )
    new_image = forms.FileField(label=_("Image"), required=False)
    message = forms.CharField(
        label=_("Primary text"),
        max_length=2000,
        widget=forms.Textarea(attrs={"class": "form-input-styled w-full", "rows": 4}),
    )
    headline = forms.CharField(label=_("Headline"), max_length=255, widget=_input())
    description = forms.CharField(
        label=_("Description"),
        required=False,
        max_length=255,
        help_text=_("A short line under the headline, where the placement has room for it."),
        widget=_input(),
    )
    link = forms.URLField(label=_("Destination link"), max_length=1000, assume_scheme="https", widget=_input())
    call_to_action = forms.ChoiceField(
        label=_("Button"),
        choices=list(services.CALLS_TO_ACTION.items()),
        initial="LEARN_MORE",
        widget=forms.Select(attrs={"class": "form-input-styled w-full"}),
    )

    new_image_bytes = b""

    def _offer_images(self, workspace) -> None:
        image = self.fields["image"]
        assert isinstance(image, forms.ModelChoiceField)
        image.queryset = MediaAsset.objects.for_workspace_with_shared(
            workspace_id=workspace.id, organization_id=workspace.organization_id
        ).filter(media_type=MediaAsset.MediaType.IMAGE)
        # An image sent a moment ago is still being processed (its thumbnail); the file is already there.
        image.queryset = image.queryset.exclude(processing_status=MediaAsset.ProcessingStatus.FAILED)

    def chosen_image(self):
        """The gallery image the form holds, for the page to show it again; None when
        there is none or it is not one of the brand's."""
        try:
            return self.fields["image"].to_python(self["image"].value())
        except forms.ValidationError:
            return None

    def clean_link(self):
        link = self.cleaned_data["link"]
        if not link.lower().startswith(("https://", "http://")):
            raise forms.ValidationError(_("The link must start with https://."))
        return link

    def _clean_image(self, data) -> None:
        if data.get("image_source") == "upload":
            try:
                self.new_image_bytes, _type = read_uploaded_image(
                    data.get("new_image"), types=services.IMAGE_TYPES, max_bytes=services.IMAGE_MAX_BYTES
                )
            except forms.ValidationError as exc:
                self.add_error("new_image", exc)
            data["image"] = None
        elif not data.get("image") and "image" not in self.errors:
            self.add_error("image", _("Choose the image of the ad."))


class CampaignCreateForm(AdCreativeForm):
    """A campaign with one ad set and one image ad: the creative, the audience, where
    it runs, the bid, budget and dates. The page shows it in four steps (``STEPS``)
    and a review.

    The image is one of the gallery or a new upload, sent straight to the ad
    account. Audiences, languages, states and the smallest budget come from the ad
    account (``services.targeting_choices``); interests are searched as the person
    types and posted with their names.
    """

    STEPS = {
        1: (
            "name", "objective", "image_source", "image", "new_image", "message", "headline", "description",
            "link", "call_to_action",
        ),
        2: (
            "countries", "regions", "age_min", "age_max", "genders", "locales", "interests",
            "audiences_include", "audiences_exclude", "advantage_audience",
        ),
        3: ("placement", "platforms", "devices"),
        4: ("daily_budget", "bid_strategy", "bid_amount", "start_time", "end_time"),
    }  # fmt: skip

    name = forms.CharField(label=_("Campaign name"), max_length=200, widget=_input())
    objective = forms.ChoiceField(
        label=_("Objective"),
        choices=[(key, services.OBJECTIVES[key]) for key in services.CREATABLE_OBJECTIVES],
        widget=forms.RadioSelect,
        initial="OUTCOME_TRAFFIC",
    )
    countries = forms.MultipleChoiceField(
        label=_("Countries"),
        choices=[(code, code) for code in services.AD_COUNTRIES],
        initial=["BR"],
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": _("Choose at least one country.")},
    )
    regions = _multi()
    age_min = forms.TypedChoiceField(label=_("Minimum age"), coerce=int, initial=services.AGE_MIN)
    age_max = forms.TypedChoiceField(label=_("Maximum age"), coerce=int, initial=services.AGE_MAX)
    genders = _multi(services.TARGET_GENDERS.items())
    locales = _multi()
    interests = InterestsField(required=False)
    audiences_include = _multi()
    audiences_exclude = _multi()
    advantage_audience = forms.BooleanField(label=_("Expand the audience automatically"), required=False)

    placement = forms.ChoiceField(
        label=_("Placement"),
        choices=[("automatic", _("Automatic")), ("manual", _("Choose the platforms"))],
        initial="automatic",
        widget=forms.RadioSelect,
    )
    platforms = _multi(services.AD_PLATFORMS.items())
    devices = _multi(services.AD_DEVICES.items())

    daily_budget = forms.DecimalField(
        label=_("Daily budget"),
        min_value=Decimal("1"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-input-styled w-full", "step": "0.01", "min": "1"}),
    )
    bid_strategy = forms.ChoiceField(
        label=_("Bid"),
        choices=list(services.BID_STRATEGIES.items()),
        initial=services.AUTOMATIC_BID,
        widget=forms.RadioSelect,
    )
    bid_amount = forms.DecimalField(
        label=_("Bid amount"),
        required=False,
        min_value=Decimal("0.01"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-input-styled w-full", "step": "0.01", "min": "0.01"}),
    )
    start_time = forms.DateTimeField(label=_("Starts"), required=False, widget=DATETIME_INPUT)
    end_time = forms.DateTimeField(label=_("Ends"), required=False, widget=DATETIME_INPUT)

    def __init__(self, *args, workspace, connection, choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = connection
        self.choices = choices
        self._offer_images(workspace)
        ages = [(age, str(age)) for age in range(services.AGE_MIN, services.AGE_MAX)]
        self._set_choices("age_min", ages + [(services.AGE_MAX, f"{services.AGE_MAX}+")])
        self._set_choices("age_max", ages + [(services.AGE_MAX, f"{services.AGE_MAX}+")])
        self._set_choices("regions", [(o["id"], o["name"]) for o in choices.get("regions", [])])
        self._set_choices("locales", [(o["id"], o["name"]) for o in choices.get("locales", [])])
        audiences = [(o["id"], o["name"]) for o in choices.get("audiences", [])]
        self._set_choices("audiences_include", audiences)
        self._set_choices("audiences_exclude", audiences)
        self.fields["platforms"].initial = [services.REQUIRED_PLATFORM, "instagram"]
        for name in ("age_min", "age_max"):
            self.fields[name].widget.attrs["class"] = "form-input-styled w-full"
        self.fields["advantage_audience"].widget.attrs["class"] = "bb-checkbox w-4 h-4 mt-0.5"
        for name in ("genders", "platforms", "devices"):
            self.fields[name].widget.attrs["class"] = "bb-checkbox w-4 h-4"
        currency = connection.currency or ""
        self.fields["daily_budget"].help_text = _("In %(currency)s, the ad account's currency.") % {
            "currency": currency
        }
        self.fields["bid_amount"].help_text = _(
            "In %(currency)s: the most to bid in an auction, or the average cost to aim for per result."
        ) % {"currency": currency}

    def chosen_interests(self) -> list[dict]:
        """The interests to draw again after a refused post (the ones that parse)."""
        field = self.fields["interests"]
        assert isinstance(field, InterestsField)
        posted = getattr(self.data, "getlist", None)
        if not self.is_bound or posted is None:
            return []
        try:
            return field.to_python(posted("interests"))
        except forms.ValidationError:
            return []

    def clean_countries(self):
        return list(self.cleaned_data["countries"])

    def clean(self):
        data = super().clean()
        objective = data.get("objective")
        self._clean_image(data)
        if objective in services.PIXEL_OBJECTIVES and not self.connection.pixel_id:
            self.add_error(
                "objective", _("Sales and lead campaigns need a Pixel. Choose one in the connection settings.")
            )

        if data.get("age_min") and data.get("age_max") and data["age_min"] > data["age_max"]:
            self.add_error("age_max", _("The maximum age must be at least the minimum age."))
        if data.get("regions") and data.get("countries") != [services.REGION_COUNTRY]:
            self.add_error("regions", _("States narrow a Brazilian audience: choose Brazil as the only country."))
        if set(data.get("audiences_include") or []) & set(data.get("audiences_exclude") or []):
            self.add_error("audiences_exclude", _("An audience cannot be both included and excluded."))

        if data.get("placement") == "manual":
            platforms = data.get("platforms") or []
            if services.REQUIRED_PLATFORM not in platforms:
                self.add_error("platforms", _("Keep Facebook ticked: Meta does not run an ad set without it."))
            if "messenger" in platforms and data.get("devices") == ["desktop"]:
                self.add_error(
                    "devices", _("Messenger shows ads on phones only. Tick phones too, or leave Messenger out.")
                )
        else:
            data["platforms"] = []

        strategy = data.get("bid_strategy")
        if strategy and strategy != services.AUTOMATIC_BID:
            if not data.get("bid_amount"):
                self.add_error("bid_amount", _("Say how much to bid."))
            if strategy == "COST_CAP" and objective and objective not in services.COST_CAP_OBJECTIVES:
                self.add_error("bid_strategy", _("Awareness has no result to set a cost goal for. Use a bid cap."))
        minimum = self.choices.get("min_daily_budget")
        if minimum and data.get("daily_budget") and data["daily_budget"] < minimum:
            self.add_error(
                "daily_budget",
                _("The smallest daily budget this ad account takes is %(amount)s %(currency)s.")
                % {"amount": minimum, "currency": self.connection.currency},
            )
        start, end = data.get("start_time"), data.get("end_time")
        if end and end <= (start or timezone.now()):
            self.add_error("end_time", _("The end must be after the start."))
        return data

    def to_new_campaign(self, image_bytes: bytes) -> services.NewCampaign:
        data = self.cleaned_data
        strategy = data["bid_strategy"]
        return services.NewCampaign(
            name=data["name"],
            objective=data["objective"],
            daily_budget=data["daily_budget"],
            start_time=data.get("start_time"),
            end_time=data.get("end_time"),
            countries=data["countries"],
            age_min=data["age_min"],
            age_max=data["age_max"],
            genders=[int(gender) for gender in data.get("genders") or []],
            image_bytes=image_bytes,
            message=data["message"],
            headline=data["headline"],
            link=data["link"],
            call_to_action=data["call_to_action"],
            description=data.get("description") or "",
            regions=list(data.get("regions") or []),
            locales=[int(locale) for locale in data.get("locales") or []],
            interests=data.get("interests") or [],
            audiences_include=list(data.get("audiences_include") or []),
            audiences_exclude=list(data.get("audiences_exclude") or []),
            advantage_audience=bool(data.get("advantage_audience")),
            platforms=list(data.get("platforms") or []),
            devices=list(data.get("devices") or []),
            bid_strategy=strategy,
            bid_amount=data.get("bid_amount") if strategy != services.AUTOMATIC_BID else None,
            instagram_id=(self.choices.get("identity") or {}).get("instagram_id", ""),
        )


class AdCreateForm(AdCreativeForm):
    """One more image ad in an ad set of a campaign that exists. The audience, the
    placements, the budget and the bid are the ad set's; the objective is the campaign's.

    ``ad_sets`` are the campaign's, read from Meta by the view; ``choices`` is
    ``services.targeting_choices``, for the account the ad signs as on Instagram.
    """

    name = forms.CharField(label=_("Ad name"), max_length=200, widget=_input())
    ad_set = forms.ChoiceField(
        label=_("Ad set"),
        widget=forms.RadioSelect,
        error_messages={"required": _("Choose the ad set the ad goes into.")},
    )
    activate = forms.BooleanField(
        label=_("Activate the ad as soon as it is created"),
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "bb-checkbox w-4 h-4 mt-0.5"}),
    )

    def __init__(self, *args, workspace, ad_sets, choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.choices = choices
        self._set_choices("ad_set", [(ad_set.id, ad_set.name) for ad_set in ad_sets])
        if len(ad_sets) == 1:
            self.fields["ad_set"].initial = ad_sets[0].id
        self._offer_images(workspace)

    def clean(self):
        data = super().clean()
        self._clean_image(data)
        return data

    def to_new_ad(self, image_bytes: bytes) -> services.NewAd:
        data = self.cleaned_data
        return services.NewAd(
            name=data["name"],
            image_bytes=image_bytes,
            message=data["message"],
            headline=data["headline"],
            link=data["link"],
            call_to_action=data["call_to_action"],
            description=data.get("description") or "",
            instagram_id=(self.choices.get("identity") or {}).get("instagram_id", ""),
            active=bool(data.get("activate")),
        )


class CampaignRenameForm(forms.Form):
    name = forms.CharField(label=_("Campaign name"), max_length=200, widget=_input())


class AdSetEditForm(forms.Form):
    daily_budget = forms.DecimalField(
        label=_("Daily budget"),
        required=False,
        min_value=Decimal("1"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-input-styled w-full", "step": "0.01", "min": "1"}),
    )
    end_time = forms.DateTimeField(label=_("Ends"), required=False, widget=DATETIME_INPUT)

    def clean_end_time(self):
        end = self.cleaned_data.get("end_time")
        if end and end <= timezone.now():
            raise forms.ValidationError(_("The end must be in the future."))
        return end


# ------------------------------------------------------------------
# Pinterest Ads
# ------------------------------------------------------------------


def _clean_country_codes(value: str) -> list[str]:
    codes = [c.strip().upper() for c in value.split(",") if c.strip()]
    if not codes or not all(COUNTRY_RE.match(c) for c in codes):
        raise forms.ValidationError(_("Use two-letter country codes separated by commas, e.g. BR, PT."))
    return sorted(set(codes))


class PinterestAccountForm(forms.Form):
    """The ad account, offered from what the Pinterest sign-in reaches (re-checked by
    ``pinterest.choose_account``)."""

    ad_account_id = forms.ChoiceField(label=_("Ad account"), widget=forms.RadioSelect)

    def __init__(self, *args, accounts, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["ad_account_id"]
        assert isinstance(field, forms.ChoiceField)
        field.choices = [(a.id, f"{a.name} · {a.currency}") for a in accounts]


class PinterestAdAccountCreateForm(forms.Form):
    name = forms.CharField(label=_("Ad account name"), max_length=256, widget=_input())
    country = forms.ChoiceField(
        label=_("Country"),
        initial="BR",
        widget=forms.Select(attrs={"class": "form-input-styled w-full"}),
    )
    currency = forms.ChoiceField(
        label=_("Currency"),
        initial="BRL",
        widget=forms.Select(attrs={"class": "form-input-styled w-full"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        country = self.fields["country"]
        currency = self.fields["currency"]
        assert isinstance(country, forms.ChoiceField)
        assert isinstance(currency, forms.ChoiceField)
        country.choices = list(pinterest.COUNTRIES.items())
        currency.choices = [(code, code) for code in pinterest.CURRENCIES]


def pinterest_ads_types():
    from providers.pinterest_ads import AD_IMAGE_TYPES

    return AD_IMAGE_TYPES


def pinterest_ads_max_bytes():
    from providers.pinterest_ads import AD_IMAGE_MAX_BYTES

    return AD_IMAGE_MAX_BYTES


class PinterestCampaignCreateForm(StepsForm):
    """A campaign that promotes one pin, with its whole ad group: audience, placement,
    bid, budget and dates. The page shows it in four steps; ``STEPS`` says which
    step each field belongs to, so a refused field reopens its step.

    The pin is one the workspace published (``pinterest.promotable_pins``) or an
    id typed in, for a pin made outside Connekt Flow; Pinterest refuses a pin the
    ad account cannot promote. Interests, audiences and Pinterest tags come from
    the ad account (``pinterest.targeting_choices``).
    """

    STEPS = {
        1: (
            "name", "objective", "pin_source", "pin_id", "other_pin_id", "new_image", "new_title",
            "new_description", "new_link", "conversion_tag_id",
        ),
        2: (
            "age_min", "age_max", "genders", "locales", "countries", "regions", "interests", "keywords",
            "audiences_include", "audiences_exclude", "auto_targeting",
        ),
        3: ("placement", "devices"),
        4: ("daily_budget", "bid_strategy", "bid_amount", "start_time", "end_time", "frequency_cap"),
    }  # fmt: skip

    name = forms.CharField(label=_("Campaign name"), max_length=200, widget=_input())
    objective = forms.ChoiceField(label=_("Objective"), widget=forms.RadioSelect, initial="CONSIDERATION")
    pin_id = forms.CharField(label=_("Pin"), required=False, max_length=32)
    other_pin_id = forms.CharField(
        label=_("Or the ID of another pin"),
        required=False,
        max_length=32,
        help_text=_("The number at the end of the pin's address on Pinterest."),
        widget=_input(inputmode="numeric"),
    )
    conversion_tag_id = forms.ChoiceField(label=_("Pinterest tag"), required=False)
    pin_source = forms.ChoiceField(
        choices=[("existing", "existing"), ("upload", "upload"), ("id", "id")],
        required=False,
        initial="existing",
        widget=forms.HiddenInput,
    )
    new_image = forms.FileField(label=_("Image"), required=False)
    new_title = forms.CharField(label=_("Pin title"), required=False, max_length=100, widget=_input())
    new_description = forms.CharField(
        label=_("Description"),
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={"class": "form-input-styled w-full", "rows": 3}),
    )
    new_link = forms.URLField(
        label=_("Destination link"), required=False, max_length=2000, assume_scheme="https", widget=_input()
    )

    age_min = forms.ChoiceField(label=_("Minimum age"), required=False)
    age_max = forms.ChoiceField(label=_("Maximum age"), required=False)
    genders = _multi(pinterest.GENDERS.items())
    locales = _multi([(code, code) for code in pinterest.LOCALES])
    countries = forms.MultipleChoiceField(
        label=_("Countries"),
        choices=[(code, code) for code in pinterest.AD_COUNTRIES],
        initial=["BR"],
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": _("Choose at least one country.")},
    )
    regions = _multi(pinterest.BR_REGIONS.items())
    interests = _multi()
    keywords = forms.CharField(
        label=_("Keywords"),
        required=False,
        max_length=8000,
        widget=forms.Textarea(attrs={"class": "form-input-styled w-full", "rows": 2}),
    )
    audiences_include = _multi()
    audiences_exclude = _multi()
    auto_targeting = forms.BooleanField(label=_("Expand the audience automatically"), required=False, initial=True)

    placement = forms.ChoiceField(
        label=_("Where it appears"),
        choices=list(pinterest.PLACEMENTS.items()),
        initial="ALL",
        widget=forms.RadioSelect,
    )
    devices = _multi(pinterest.DEVICES.items())

    daily_budget = forms.DecimalField(
        label=_("Daily budget"),
        min_value=Decimal("1"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-input-styled w-full", "step": "0.01", "min": "1"}),
    )
    bid_strategy = forms.ChoiceField(
        label=_("Bid"),
        choices=list(pinterest.BID_STRATEGIES.items()),
        initial="AUTOMATIC_BID",
        widget=forms.RadioSelect,
    )
    bid_amount = forms.DecimalField(
        label=_("Bid amount"),
        required=False,
        min_value=Decimal("0.01"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-input-styled w-full", "step": "0.01", "min": "0.01"}),
    )
    start_time = forms.DateTimeField(label=_("Starts"), required=False, widget=DATETIME_INPUT)
    end_time = forms.DateTimeField(label=_("Ends"), required=False, widget=DATETIME_INPUT)
    frequency_cap = forms.IntegerField(
        label=_("Frequency cap"),
        required=False,
        min_value=1,
        max_value=1000,
        help_text=_("At most this many times per person in 30 days. Awareness with an end date only."),
        widget=_input(type="number", min="1"),
    )

    def __init__(self, *args, connection, pins, choices, **kwargs):
        super().__init__(*args, **kwargs)
        self.connection = connection
        self.pins = {pin["id"]: pin for pin in pins}
        self._set_choices("objective", [(key, pinterest.OBJECTIVES[key]) for key in pinterest.CREATABLE_OBJECTIVES])
        self._set_choices("age_min", [("", _("Any"))] + [(a, a) for a in pinterest.AGES])
        self._set_choices("age_max", [("", _("Any"))] + [(a, a) for a in pinterest.AGES] + [("65+", "65+")])
        self._set_choices("interests", [(o["id"], o["name"]) for o in choices.get("interests", [])])
        audiences = [(o["id"], o["name"]) for o in choices.get("audiences", [])]
        self._set_choices("audiences_include", audiences)
        self._set_choices("audiences_exclude", audiences)
        self._set_choices(
            "conversion_tag_id", [("", "—")] + [(o["id"], o["name"]) for o in choices.get("conversion_tags", [])]
        )
        for name in ("age_min", "age_max", "conversion_tag_id"):
            self.fields[name].widget.attrs["class"] = "form-input-styled w-full"
        self.fields["auto_targeting"].widget.attrs["class"] = "bb-checkbox w-4 h-4 mt-0.5"
        for name in ("genders", "devices"):
            self.fields[name].widget.attrs["class"] = "bb-checkbox w-4 h-4"
        currency = connection.currency or ""
        self.fields["daily_budget"].help_text = _("In %(currency)s, the ad account's currency.") % {
            "currency": currency
        }
        self.fields["bid_amount"].help_text = _("In %(currency)s, per click or per 1,000 impressions.") % {
            "currency": currency
        }

    def bid_floor(self) -> Decimal | None:
        """Pinterest's minimum bid for the chosen objective and countries, once both are valid."""
        data = getattr(self, "cleaned_data", {})
        if not data.get("objective") or not data.get("countries"):
            return None
        return pinterest.bid_floor(self.connection, data["objective"], list(data["countries"]))

    def clean_keywords(self):
        raw = self.cleaned_data.get("keywords") or ""
        values = []
        for part in raw.replace("\n", ",").split(","):
            value = part.strip()
            if value and value.lower() not in {v.lower() for v in values}:
                values.append(value[:120])
        if len(values) > pinterest.MAX_KEYWORDS:
            raise forms.ValidationError(_("At most %(count)s keywords.") % {"count": pinterest.MAX_KEYWORDS})
        return values

    def clean(self):
        data = super().clean()
        start, end = data.get("start_time"), data.get("end_time")
        if start and start <= timezone.now():
            self.add_error("start_time", _("The start must be in the future. Leave it empty to start on activation."))
        if end and end <= (start or timezone.now()):
            self.add_error("end_time", _("The end must be after the start."))
        source = data.get("pin_source") or "existing"
        other = (data.get("other_pin_id") or "").strip()
        picked = data.get("pin_id") or ""
        if source == "upload":
            self._clean_new_image(data)
            data["pin_id"] = ""
        elif source == "id":
            if not other.isdigit():
                self.add_error("other_pin_id", _("A pin ID has only digits."))
            data["pin_id"] = other
        elif picked not in self.pins:
            self.add_error("pin_id", _("Choose the pin the ad promotes."))

        objective = data.get("objective")
        if objective == "VIDEO_COMPLETION" and source == "upload":
            self.add_error("objective", _("Video views promote a video pin; an uploaded image cannot run them."))
        pin = self.pins.get(data.get("pin_id") or "", {})
        if objective == "VIDEO_COMPLETION":
            if not pin.get("is_video"):
                self.add_error("objective", _("Video views promote a video pin. Choose one of your video pins."))
            if data.get("bid_strategy") not in (None, "AUTOMATIC_BID"):
                self.add_error("bid_strategy", _("Video views only take the automatic bid."))
        if objective == "SALES" and not data.get("conversion_tag_id"):
            self.add_error("conversion_tag_id", _("Sales optimise for a Pinterest tag. Choose the tag of your site."))
        if data.get("bid_strategy") in ("MAX_BID", "TARGET_AVG"):
            amount = data.get("bid_amount")
            if not amount:
                self.add_error("bid_amount", _("Say how much to bid."))
            elif (floor := self.bid_floor()) and amount < floor:
                self.add_error(
                    "bid_amount",
                    _("Pinterest's minimum bid for this objective and these countries is %(amount)s %(currency)s.")
                    % {"amount": floor, "currency": self.connection.currency},
                )

        age_min, age_max = data.get("age_min"), data.get("age_max")
        if age_min and age_max and age_max != "65+" and int(age_min) > int(age_max):
            self.add_error("age_max", _("The maximum age must not be below the minimum."))
        regions, countries = data.get("regions") or [], data.get("countries") or []
        if regions and countries != ["BR"]:
            self.add_error("regions", _("States narrow a Brazilian audience: choose Brazil as the only country."))
        if data.get("keywords") and data.get("placement") not in pinterest.KEYWORD_PLACEMENTS:
            self.add_error("keywords", _("Keywords only work in search. Show the ad in search too, or remove them."))
        overlap = set(data.get("audiences_include") or []) & set(data.get("audiences_exclude") or [])
        if overlap:
            self.add_error("audiences_exclude", _("An audience cannot be both included and excluded."))
        if data.get("frequency_cap") and (objective != "AWARENESS" or not end):
            self.add_error("frequency_cap", _("The frequency cap needs the Awareness objective and an end date."))
        return data

    def _clean_new_image(self, data):
        try:
            self.new_image_bytes, self.new_image_type = read_uploaded_image(
                data.get("new_image"), types=pinterest_ads_types(), max_bytes=pinterest_ads_max_bytes()
            )
        except forms.ValidationError as exc:
            self.add_error("new_image", exc)

    def to_new_campaign(self):
        data = self.cleaned_data
        pin = self.pins.get(data["pin_id"], {})
        new_pin = None
        if data.get("pin_source") == "upload":
            new_pin = pinterest.NewPin(
                image=self.new_image_bytes,
                content_type=self.new_image_type,
                title=data.get("new_title") or "",
                description=data.get("new_description") or "",
                link=data.get("new_link") or "",
            )
        strategy = data["bid_strategy"]
        return pinterest.NewCampaign(
            name=data["name"],
            objective=data["objective"],
            daily_budget=data["daily_budget"],
            start_time=data.get("start_time"),
            end_time=data.get("end_time"),
            countries=list(data["countries"]),
            pin_id=data["pin_id"],
            is_video=bool(pin.get("is_video")),
            regions=list(data.get("regions") or []),
            age_min=data.get("age_min") or "",
            age_max=data.get("age_max") or "",
            genders=list(data.get("genders") or []),
            locales=list(data.get("locales") or []),
            interests=list(data.get("interests") or []),
            keywords=data.get("keywords") or [],
            audiences_include=list(data.get("audiences_include") or []),
            audiences_exclude=list(data.get("audiences_exclude") or []),
            auto_targeting=bool(data.get("auto_targeting")),
            placement=data.get("placement") or "ALL",
            devices=list(data.get("devices") or []),
            bid_strategy=strategy,
            bid_amount=data.get("bid_amount") if strategy != "AUTOMATIC_BID" else None,
            frequency_cap=data.get("frequency_cap"),
            conversion_tag_id=data.get("conversion_tag_id") or "",
            new_pin=new_pin,
        )


class PinterestCampaignEditForm(forms.Form):
    name = forms.CharField(label=_("Campaign name"), max_length=200, widget=_input())
    daily_budget = forms.DecimalField(
        label=_("Daily budget"),
        required=False,
        min_value=Decimal("1"),
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={"class": "form-input-styled w-full", "step": "0.01", "min": "1"}),
    )
    end_time = forms.DateTimeField(label=_("Ends"), required=False, widget=DATETIME_INPUT)

    def clean_end_time(self):
        end = self.cleaned_data.get("end_time")
        if end and end <= timezone.now():
            raise forms.ValidationError(_("The end must be in the future."))
        return end
