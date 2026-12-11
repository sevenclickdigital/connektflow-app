"""What a brand is, sells and sounds like: the knowledge AI agents write its content from."""

import uuid

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.managers import WorkspaceScopedManager

#: The kinds of content a brand publishes, by the key ``BrandProfile.formats`` keeps.
FORMATS = {
    "feed": _("Feed post"),
    "reels": _("Reels / short videos"),
    "carousel": _("Carousel"),
    "stories": _("Stories"),
    "long_video": _("Long video"),
    "live": _("Live"),
    "article": _("Article / blog"),
    "newsletter": _("Newsletter"),
}


#: An offer keeps at most this many objections, each with its answer.
MAX_OBJECTIONS = 6


def objection_pairs(raw) -> list[dict]:
    """Objections as ``{"objection", "answer"}``, whatever shape they came in.

    Takes the stored list, a list an agent sent or text with one per line. An
    item that is a plain sentence (how objections were first kept, and how an
    agent may still write them) is split after its first question mark: what
    follows it is the answer.
    """
    items = raw.splitlines() if isinstance(raw, str) else raw if isinstance(raw, (list, tuple)) else []
    pairs: list[dict] = []
    for item in items:
        if isinstance(item, dict):
            objection, answer = str(item.get("objection") or ""), str(item.get("answer") or "")
        else:
            objection, mark, answer = str(item or "").partition("?")
            objection += mark
        objection, answer = " ".join(objection.split())[:120], " ".join(answer.split())[:300]
        if objection and objection.casefold() not in {pair["objection"].casefold() for pair in pairs}:
            pairs.append({"objection": objection, "answer": answer})
    return pairs[:MAX_OBJECTIONS]


class BrandProfile(models.Model):
    """One brand's profile. The brand's name, logo and short description stay on the workspace."""

    class Objective(models.TextChoices):
        LEADS = "leads", _("Generate contacts")
        SALES = "sales", _("Sell more")
        AUTHORITY = "authority", _("Build authority")
        AWARENESS = "awareness", _("Become known")
        ENGAGEMENT = "engagement", _("Engage the audience")
        LOYALTY = "loyalty", _("Keep customers coming back")

    class Treatment(models.TextChoices):
        """How the reader is addressed. The labels are the Portuguese forms themselves, so they are not translated."""

        VOCE = "voce", "Você"
        TU = "tu", "Tu"
        FORMAL = "formal", "Senhor / senhora"
        PLURAL = "plural", "Vocês"

    class EmojiUse(models.TextChoices):
        NEVER = "never", _("Never")
        LITTLE = "little", _("A little")
        MODERATE = "moderate", _("Moderate")
        A_LOT = "a_lot", _("A lot")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.OneToOneField(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="brand_profile",
    )

    # The brand
    category = models.CharField(max_length=80, blank=True, default="")
    service_area = models.CharField(max_length=120, blank=True, default="")
    founded_year = models.PositiveSmallIntegerField(null=True, blank=True)
    # Free text ("5 to 10 people"): brands count their team in different ways.
    team_size = models.CharField(max_length=60, blank=True, default="", db_default="")
    about = models.TextField(max_length=1000, blank=True, default="")

    # What it sells, to whom and why it is chosen
    offer_summary = models.TextField(max_length=500, blank=True, default="")
    audience_summary = models.TextField(max_length=300, blank=True, default="")
    differentiator = models.TextField(max_length=300, blank=True, default="")

    # What the content is for now. A focus guides from ``focus_from`` to ``focus_until``,
    # either of which may be left open (``services.current_focus``).
    objective = models.CharField(max_length=20, choices=Objective.choices, blank=True, default="")
    focus = models.CharField(max_length=200, blank=True, default="")
    focus_from = models.DateField(null=True, blank=True)
    focus_until = models.DateField(null=True, blank=True)
    # The campaign a focus with both days shows as on the calendar
    # (``services.sync_focus_campaign``). Only a pointer, with no constraint or
    # index in the database: the calendar's campaign lives without it.
    focus_event = models.ForeignKey(
        "calendar.CustomCalendarEvent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        db_constraint=False,
        db_index=False,
    )

    # Voice. The three lists hold short strings (``contacts.services.clean_tags``).
    tone_traits = models.JSONField(default=list, blank=True)
    formality = models.PositiveSmallIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)]
    )
    treatment = models.CharField(max_length=10, choices=Treatment.choices, blank=True, default="")
    emoji_use = models.CharField(max_length=10, choices=EmojiUse.choices, blank=True, default="")
    words_use = models.JSONField(default=list, blank=True)
    words_avoid = models.JSONField(default=list, blank=True)

    # Where a call to action leads, and the brand's other addresses by kind (``services.CONTACT_KINDS``).
    default_link = models.CharField(max_length=500, blank=True, default="")
    default_cta = models.CharField(max_length=60, blank=True, default="")
    contacts = models.JSONField(default=dict, blank=True)

    # Content: what it talks about and how often. Lists of short strings; ``formats`` and
    # ``weekdays`` hold keys of ``FORMATS`` and day numbers (0 is Monday).
    strategy = models.TextField(max_length=500, blank=True, default="")
    formats = models.JSONField(default=list, blank=True)
    weekdays = models.JSONField(default=list, blank=True)
    themes = models.JSONField(default=list, blank=True)
    extra_ctas = models.JSONField(default=list, blank=True)
    dos = models.JSONField(default=list, blank=True)
    donts = models.JSONField(default=list, blank=True)

    # Look. The brand's two main colours stay on the workspace; ``palette`` holds the
    # others as ``{"name", "color"}``.
    palette = models.JSONField(default=list, blank=True)
    heading_font = models.CharField(max_length=80, blank=True, default="")
    body_font = models.CharField(max_length=80, blank=True, default="")
    # The brand's other typefaces, as ``{"font", "use"}`` (what each is used for).
    extra_fonts = models.JSONField(default=list, blank=True, db_default=[])
    image_style = models.JSONField(default=list, blank=True)
    image_style_notes = models.TextField(max_length=300, blank=True, default="")
    guidelines = models.TextField(max_length=1000, blank=True, default="")

    reviewed_at = models.DateTimeField(null=True, blank=True)
    # When the team was last told the review is due; a later review makes it due again.
    review_notified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "brand_profile"

    def __str__(self):
        return f"Brand profile of {self.workspace_id}"


class BrandReferenceText(models.Model):
    """A real text that sounds like the brand, for agents to write like it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="reference_texts")
    title = models.CharField(max_length=120)
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_profile_reference_text"
        ordering = ["created_at"]

    def __str__(self):
        return self.title


class BrandOffer(models.Model):
    """One thing the brand sells, with what an agent needs to talk about it."""

    class PricePolicy(models.TextChoices):
        NONE = "none", _("Do not mention the price")
        RANGE = "range", _("Mention a price range")
        EXACT = "exact", _("Mention the exact price")

    class Kind(models.TextChoices):
        PRODUCT = "product", _("Product")
        SERVICE = "service", _("Service")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="offers")
    name = models.CharField(max_length=120)
    # Empty on an offer written before the brand had to say which it is.
    kind = models.CharField(max_length=10, choices=Kind.choices, blank=True, default="", db_default="")
    description = models.TextField(max_length=300, blank=True, default="")
    audience = models.TextField(max_length=300, blank=True, default="")
    problem = models.TextField(max_length=300, blank=True, default="")
    differentiator = models.TextField(max_length=300, blank=True, default="")
    price_policy = models.CharField(max_length=10, choices=PricePolicy.choices, default=PricePolicy.NONE)
    price_text = models.CharField(max_length=120, blank=True, default="")
    # What makes people hesitate and how the brand answers it: ``{"objection", "answer"}``.
    # Read it through ``objection_pairs``, which also takes the plain sentences once kept here.
    objections = models.JSONField(default=list, blank=True)
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_profile_offer"
        ordering = ["position", "created_at"]

    def __str__(self):
        return self.name

    @property
    def objection_pairs(self) -> list[dict]:
        return objection_pairs(self.objections)


class BrandProof(models.Model):
    """Something that backs the brand up: a result, what a customer said, who it serves, a certification."""

    class Kind(models.TextChoices):
        CASE = "case", _("Case")
        TESTIMONIAL = "testimonial", _("Testimonial")
        CLIENT = "client", _("Customer")
        CERTIFICATION = "certification", _("Certification")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="proofs")
    kind = models.CharField(max_length=15, choices=Kind.choices, default=Kind.CASE)
    text = models.TextField(max_length=500)
    author = models.CharField(max_length=120, blank=True, default="")
    # Off for what the brand knows but may not publish, like a customer's name.
    can_cite = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_profile_proof"
        ordering = ["created_at"]

    def __str__(self):
        return self.text[:60]


class BrandPersona(models.Model):
    """A kind of customer the brand writes for."""

    class Knowledge(models.TextChoices):
        BEGINNER = "beginner", _("Beginner")
        INTERMEDIATE = "intermediate", _("Intermediate")
        ADVANCED = "advanced", _("Advanced")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="personas")
    name = models.CharField(max_length=120)
    summary = models.TextField(max_length=300, blank=True, default="")
    segment = models.CharField(max_length=120, blank=True, default="")
    knowledge = models.CharField(max_length=15, choices=Knowledge.choices, blank=True, default="")
    channels = models.JSONField(default=list, blank=True)
    pains = models.JSONField(default=list, blank=True)
    desires = models.JSONField(default=list, blank=True)
    notes = models.TextField(max_length=1000, blank=True, default="")
    # An image of the brand's gallery; deleted there, the persona shows its initial again.
    photo = models.ForeignKey(
        "media_library.MediaAsset", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_profile_persona"
        ordering = ["created_at"]

    def __str__(self):
        return self.name


class BrandProfileAsset(models.Model):
    """An image of the brand's gallery shown in its profile: a version of the logo, a visual reference or the mascot."""

    class Role(models.TextChoices):
        # The named versions of the logo and of the icon hold one image each (``services.LOGO_SLOTS``).
        LOGO_LIGHT = "logo_light", _("Logo for light backgrounds")
        LOGO_DARK = "logo_dark", _("Logo for dark backgrounds")
        ICON = "icon", _("Icon for light backgrounds")
        ICON_DARK = "icon_dark", _("Icon for dark backgrounds")
        LOGO = "logo", _("Logo variation")
        REFERENCE = "reference", _("Visual reference")
        MASCOT = "mascot", _("Mascot reference")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="assets")
    asset = models.ForeignKey("media_library.MediaAsset", on_delete=models.CASCADE, related_name="+")
    role = models.CharField(max_length=10, choices=Role.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_profile_asset"
        ordering = ["created_at"]
        constraints = [
            models.UniqueConstraint(fields=["profile", "asset", "role"], name="brand_profile_asset_once_per_role")
        ]


class BrandMascot(models.Model):
    """The brand's mascot as a character: who it is, how it talks and jokes, how it looks and the series it leads.

    Created the first time a part of it is saved (``services.mascot_for``). Its
    images are the profile's gallery images with the role "mascot"
    (``BrandProfileAsset``); an expression may point to one of them by its
    gallery id. The lists hold dicts, each kept by its section's form
    (``forms.MascotListForm``):

    - ``traits``, ``flaws`` and ``humor``: ``{"name", "description", "example"}``;
    - ``phrases``: ``{"situation", "phrase"}``;
    - ``expressions``: ``{"name", "pose", "asset_id"}`` (``asset_id`` may be "");
    - ``series``: ``{"name", "description", "examples", "objective"}``, ``examples`` a list of sentences.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.OneToOneField(BrandProfile, on_delete=models.CASCADE, related_name="mascot")

    # Who it is
    name = models.CharField(max_length=80, blank=True, default="")
    tagline = models.TextField(max_length=500, blank=True, default="")
    concept = models.TextField(max_length=3000, blank=True, default="")
    origin = models.TextField(max_length=3000, blank=True, default="")
    mania = models.TextField(max_length=1000, blank=True, default="")
    motivation = models.TextField(max_length=1000, blank=True, default="")
    mission = models.TextField(max_length=1000, blank=True, default="")
    comic_fear = models.TextField(max_length=1000, blank=True, default="")

    # How it behaves and talks
    traits = models.JSONField(default=list, blank=True)
    flaws = models.JSONField(default=list, blank=True)
    humor = models.JSONField(default=list, blank=True)
    # Sentences: kinds of humour and jokes that do not suit it.
    humor_avoid = models.JSONField(default=list, blank=True)
    signature_phrase = models.TextField(max_length=500, blank=True, default="")
    phrases = models.JSONField(default=list, blank=True)

    # How it looks
    usage = models.TextField(max_length=3000, blank=True, default="")
    expressions = models.JSONField(default=list, blank=True)

    # The content series it leads
    series = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "brand_profile_mascot"

    def __str__(self):
        return self.name or f"Mascot of {self.profile_id}"


class BrandProfileSuggestion(models.Model):
    """A change an AI agent proposed. Nothing reaches the profile until someone of the brand accepts it.

    ``section`` names the form the values go through (``forms.CARD_FORMS`` for a
    card, ``forms.ITEM_FORMS`` for a new item) and ``values`` holds its fields.
    """

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        ACCEPTED = "accepted", _("Accepted")
        DISMISSED = "dismissed", _("Dismissed")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(BrandProfile, on_delete=models.CASCADE, related_name="suggestions")
    section = models.CharField(max_length=30)
    values = models.JSONField(default=dict)
    reason = models.TextField(max_length=500, blank=True, default="")
    # The connection that proposed it, as its owner named it.
    source = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    decided_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "brand_profile_suggestion"
        ordering = ["created_at"]
        indexes = [models.Index(fields=["profile", "status"], name="brand_sugg_profile_status")]
