"""Reading and keeping a brand's profile: its essentials, how complete they are and when it was reviewed."""

from __future__ import annotations

import io
import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dates import WEEKDAYS
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.bio.blocks import NETWORKS, normalize_url, social_url
from apps.bio.themes import FONTS as BIO_FONTS
from apps.media_library.models import MediaAsset
from apps.media_library.services import open_image, system_folder

from .models import FORMATS, BrandMascot, BrandOffer, BrandPersona, BrandProfile, BrandProfileAsset

#: A profile is due for another look this long after it was last reviewed.
REVIEW_INTERVAL = timedelta(days=90)

#: The essentials count as written from this many reference texts on; the list stops at the maximum.
MIN_REFERENCE_TEXTS = 2
MAX_REFERENCE_TEXTS = 5

#: The brand's other addresses, by the key ``BrandProfile.contacts`` keeps them under:
#: its site and each network the link-in-bio knows. The key ``other`` holds the links
#: the brand named itself, as ``{"label", "url"}`` plus, when given, the ``"group"``
#: it belongs to and the ``"use"`` it serves (``MAX_OTHER_LINKS`` at most); the key
#: ``uses`` holds when to use each kind, for the ones the brand wrote itself.
CONTACT_KINDS = {
    "website": _("Website"),
    **{network: spec["label"] for network, spec in NETWORKS.items()},
}
MAX_OTHER_LINKS = 12
#: When content should send people to each kind of address, unless the brand says
#: otherwise (``BrandProfile.contacts["uses"]``, by kind). Agents pick a link by it.
CONTACT_USES = {
    "website": _("To get to know the brand, its products and services."),
    "instagram": _("To follow the brand and see its day-to-day content."),
    "whatsapp": _("When the invitation is to talk to someone now: questions, quotes, orders."),
    "facebook": _("To follow the brand's page and take part in its community."),
    "tiktok": _("To watch the brand's short videos."),
    "youtube": _("To watch longer videos: tutorials, demonstrations, lessons."),
    "linkedin": _("For professional content: partnerships, jobs, news about the company."),
    "x": _("For news and quick updates."),
    "threads": _("For conversations and quick opinions."),
    "pinterest": _("For inspiration and visual references."),
    "telegram": _("To join the brand's channel or group and get its news first."),
    "email": _("For formal contact: proposals, documents, support that needs a record."),
}
#: How an agent chooses among the brand's links, sent with them.
LINK_CHOICE = (
    "Send people to the link whose when_to_use fits what the content asks them to do and who it talks to "
    "(contact_uses for the brand's addresses, when_to_use on each of other_links); "
    "use default_link when none fits."
)

#: Every card kept on the profile itself, by the key its form goes by (``forms.CARD_FORMS``).
CARD_TITLES = {
    "brand": _("Brand"),
    "offer": _("What it sells"),
    "audience": _("Who it is for"),
    "differentiator": _("Differentiator"),
    "objective": _("Objective and focus"),
    "tone": _("Tone of voice"),
    "link": _("Default link and call to action"),
    "strategy": _("Content strategy"),
    "formats": _("Content formats"),
    "rhythm": _("Publishing rhythm"),
    "themes": _("Recurring themes"),
    "rules": _("Writing rules"),
    "palette": _("Brand colours"),
    "typography": _("Typography"),
    "image_style": _("Image style"),
    "mascot": _("Mascot"),
    "mascot_traits": _("Personality traits"),
    "mascot_flaws": _("Flaws"),
    "mascot_humor": _("Humour"),
    "mascot_voice": _("How it talks"),
    "mascot_looks": _("Expressions and poses"),
    "mascot_series": _("Content series"),
    "guidelines": _("Usage guidelines"),
}

#: Each kind of item the profile lists (``forms.ITEM_FORMS``), with the name of one of them.
ITEM_TITLES = {
    "reference": _("Reference text"),
    "offering": _("Offer"),
    "proof": _("Proof"),
    "persona": _("Persona"),
}

#: The cards of the essentials, in the order the page shows them. Only these count for completeness.
ESSENTIALS = {
    **{key: CARD_TITLES[key] for key in ("brand", "offer", "audience", "differentiator", "objective", "tone", "link")},
    "references": _("Reference texts"),
}

#: The essentials shown on a tab other than the first.
ESSENTIAL_TABS = {"offer": "offer", "audience": "offer", "differentiator": "offer"}

#: The page's tabs, in order.
TABS = {
    "essentials": _("Brand and voice"),
    "offer": _("Products and customers"),
    "content": _("Content strategy"),
    "visual": _("Visual identity"),
}

#: The named versions of the logo and of the icon. Each holds one image: picking another replaces it.
LOGO_SLOTS = ("logo_light", "logo_dark", "icon", "icon_dark")
#: The versions made for a dark background, which the profile shows on one.
DARK_SLOTS = ("logo_dark", "icon_dark")
#: How many gallery images the profile shows per role (``BrandProfileAsset.Role``).
ASSET_LIMITS = {**dict.fromkeys(LOGO_SLOTS, 1), "logo": 4, "reference": 8, "mascot": 12}
#: The versions the app's own logo of the brand (``Workspace.icon``) is taken from, the first one filled.
APP_LOGO_SLOTS = ("icon", "logo_light")
#: The longest side, in pixels, of the copy kept as the app's logo: it is shown small everywhere.
APP_LOGO_SIZE = 512

logger = logging.getLogger(__name__)


class ProfileError(Exception):
    """A change the profile cannot accept; the message is shown to whoever asked for it."""


def profile_for(workspace) -> BrandProfile:
    """The brand's profile, created empty the first time it is asked for."""
    profile = BrandProfile.objects.for_workspace(workspace.id).select_related("workspace").first()
    if profile is not None:
        return profile
    try:
        with transaction.atomic():
            return BrandProfile.objects.create(workspace=workspace)
    except IntegrityError:
        # Two first visits at once: the other one created it.
        return BrandProfile.objects.select_related("workspace").get(workspace=workspace)


def mascot_for(profile: BrandProfile) -> BrandMascot:
    """The brand's mascot, created empty the first time one of its parts is edited."""
    mascot = BrandMascot.objects.filter(profile=profile).select_related("profile__workspace").first()
    if mascot is not None:
        return mascot
    try:
        with transaction.atomic():
            return BrandMascot.objects.create(profile=profile)
    except IntegrityError:
        # Two first edits at once: the other one created it.
        return BrandMascot.objects.select_related("profile__workspace").get(profile=profile)


def mascot_or_blank(profile: BrandProfile) -> BrandMascot:
    """The brand's mascot to read, or an empty one that is not saved: reading never creates it."""
    return BrandMascot.objects.filter(profile=profile).first() or BrandMascot(profile=profile)


def card_instance(profile: BrandProfile, form_class):
    """What a card's form edits: the mascot for its sections (``forms.MascotForm`` and the lists), the profile otherwise."""
    return mascot_for(profile) if form_class._meta.model is BrandMascot else profile


def current_focus(profile: BrandProfile, today=None) -> str:
    """The focus of the moment, or "" before its first day and once its last day has passed."""
    if not profile.focus:
        return ""
    today = today or timezone.localdate()
    if profile.focus_from and profile.focus_from > today:
        return ""
    return "" if profile.focus_until and profile.focus_until < today else profile.focus


def sync_focus_campaign(profile: BrandProfile) -> None:
    """Keep the calendar's campaign of the focus in step with it.

    A focus with a first and a last day is one campaign on the brand's
    calendar, from one to the other; changing the focus changes that campaign
    and a focus without both days, or no focus, has none. Call it inside the
    transaction that saves the profile.
    """
    from apps.calendar.models import CustomCalendarEvent

    events = CustomCalendarEvent.objects.for_workspace(profile.workspace_id)
    event = events.filter(pk=profile.focus_event_id).first() if profile.focus_event_id else None
    if not (profile.focus and profile.focus_from and profile.focus_until):
        if event:
            event.delete()
        if profile.focus_event_id:
            profile.focus_event = None
            profile.save(update_fields=["focus_event"])
        return
    if event is None:
        event = CustomCalendarEvent(workspace_id=profile.workspace_id)
    event.title = profile.focus
    event.start_date, event.end_date = profile.focus_from, profile.focus_until
    event.recurrence = CustomCalendarEvent.Recurrence.NONE
    event.save()
    if profile.focus_event_id != event.pk:
        profile.focus_event = event
        profile.save(update_fields=["focus_event"])


def contact_links(profile: BrandProfile) -> list[dict]:
    """The brand's addresses that were filled in, each with where it opens and when to use it.

    ``use`` is what the brand wrote or, for a kind it left blank, the suggestion
    (``CONTACT_USES``). The links it named itself come last, the ones of a group
    together under ``group``.
    """
    links = []
    uses = profile.contacts.get("uses") or {}
    for kind, label in CONTACT_KINDS.items():
        value = str(profile.contacts.get(kind) or "")
        if value:
            links.append(
                {
                    "kind": kind,
                    "label": label,
                    "value": value,
                    "url": contact_url(kind, value),
                    "use": uses.get(kind) or str(CONTACT_USES.get(kind, "")),
                }
            )
    others = profile.contacts.get("other") or []
    # Dict order: the links of no group first, then each group where its first link stands.
    groups = dict.fromkeys(["", *(link.get("group", "") for link in others)])
    for group in groups:
        for link in others:
            if link.get("group", "") == group:
                links.append(
                    {
                        "kind": "other",
                        "label": link["label"],
                        "value": link["url"],
                        "url": link["url"],
                        "group": group,
                        "use": link.get("use", ""),
                    }
                )
    return links


def contact_url(kind: str, value) -> str:
    """Where a contact opens: a network's handle or number becomes its address there. "" when it leads nowhere."""
    return social_url(kind, value) if kind in NETWORKS else normalize_url(value)


def essentials(profile: BrandProfile, reference_count: int | None = None) -> list[dict]:
    """Each card of the essentials, whether its required part is written and the tab it is on."""
    if reference_count is None:
        reference_count = profile.reference_texts.count()
    done = {
        "brand": bool(profile.category and profile.workspace.description),
        "offer": bool(profile.offer_summary),
        "audience": bool(profile.audience_summary),
        "differentiator": bool(profile.differentiator),
        "objective": bool(profile.objective),
        "tone": bool(profile.tone_traits),
        "link": bool(profile.default_link),
        "references": reference_count >= MIN_REFERENCE_TEXTS,
    }
    return [
        {"key": key, "label": label, "done": done[key], "tab": ESSENTIAL_TABS.get(key, "essentials")}
        for key, label in ESSENTIALS.items()
    ]


def completeness(cards: list[dict]) -> dict:
    """How many of the essentials are written, and that as a percentage."""
    done = sum(1 for card in cards if card["done"])
    return {"done": done, "total": len(cards), "percent": round(done * 100 / len(cards))}


def type_specimens(profile: BrandProfile) -> dict:
    """The profile's two typefaces as the page can draw them.

    The fonts are free text; one that names a family the app serves itself
    (the link-in-bio's, ``apps.bio.themes.FONTS``) is written in it, with the
    files to load in ``faces``. Any other is shown by name only. ``extras``
    holds the other typefaces, each with its use.
    """
    hosted = {font["family"].casefold(): font for font in BIO_FONTS.values() if font.get("files")}
    specimens: dict = {"faces": []}

    def specimen(name: str) -> dict:
        font = hosted.get(name.strip().casefold())
        if font and not any(face["family"] == font["family"] for face in specimens["faces"]):
            specimens["faces"] += [
                {"family": font["family"], "path": f"fonts/{path}", "weight": weight} for path, weight in font["files"]
            ]
        return {"name": name, "stack": font["stack"] if font else ""}

    specimens["heading"] = specimen(profile.heading_font)
    specimens["body"] = specimen(profile.body_font)
    specimens["extras"] = [{**specimen(extra["font"]), "use": extra.get("use", "")} for extra in profile.extra_fonts]
    return specimens


def review_state(profile: BrandProfile, now=None) -> dict:
    """When the profile was last reviewed, when the next review falls and whether it is overdue."""
    if profile.reviewed_at is None:
        return {"reviewed_at": None, "next_review_at": None, "due": False}
    next_review_at = profile.reviewed_at + REVIEW_INTERVAL
    return {
        "reviewed_at": profile.reviewed_at,
        "next_review_at": next_review_at,
        "due": next_review_at <= (now or timezone.now()),
    }


def mark_reviewed(profile: BrandProfile) -> None:
    profile.reviewed_at = timezone.now()
    profile.save(update_fields=["reviewed_at", "updated_at"])


# ---------------------------------------------------------------------------
# Lists
# ---------------------------------------------------------------------------


def move_offer(offer: BrandOffer, direction: str) -> None:
    """Swap an offer with its neighbour above ("up") or below ("down"); at the edge nothing changes."""
    with transaction.atomic():
        offers = list(BrandOffer.objects.select_for_update().filter(profile=offer.profile_id))
        index = next(i for i, other in enumerate(offers) if other.pk == offer.pk)
        target = index - 1 if direction == "up" else index + 1
        if not 0 <= target < len(offers):
            return
        offers[index], offers[target] = offers[target], offers[index]
        for position, other in enumerate(offers):
            if other.position != position:
                other.position = position
                other.save(update_fields=["position"])


def duplicate_offer(offer: BrandOffer, limit: int) -> BrandOffer:
    """A copy of the offer at the end of the list, to start a similar one from."""
    if BrandOffer.objects.filter(profile=offer.profile_id).count() >= limit:
        raise ProfileError(gettext("This list keeps up to %(max)d items. Remove one to add another.") % {"max": limit})
    last = BrandOffer.objects.filter(profile=offer.profile_id).order_by("-position").first()
    name_length = BrandOffer._meta.get_field("name").max_length
    return BrandOffer.objects.create(
        profile_id=offer.profile_id,
        name=(gettext("%(name)s (copy)") % {"name": offer.name})[:name_length],
        kind=offer.kind,
        description=offer.description,
        audience=offer.audience,
        problem=offer.problem,
        differentiator=offer.differentiator,
        price_policy=offer.price_policy,
        price_text=offer.price_text,
        objections=offer.objection_pairs,
        position=(last.position + 1) if last else 0,
    )


# ---------------------------------------------------------------------------
# Gallery images
# ---------------------------------------------------------------------------


def media_folder(workspace):
    """The gallery folder the profile's images are sent to ("Brand"). An image from any other folder serves as well."""
    return system_folder(workspace, "brand")


def gallery_images(workspace, ids) -> dict[str, MediaAsset]:
    """Those of ``ids`` that are images the brand's gallery shows, by id. Anything else is left out."""
    wanted = set()
    for value in ids:
        try:
            wanted.add(str(uuid.UUID(str(value))))
        except ValueError:
            continue
    if not wanted:
        return {}
    images = MediaAsset.objects.for_workspace_with_shared(workspace.id, workspace.organization_id).filter(
        pk__in=wanted, media_type=MediaAsset.MediaType.IMAGE
    )
    return {str(image.id): image for image in images if image.file}


def brand_facts(workspace) -> dict:
    """What the top of the profile shows that the brand keeps outside it: the time
    zone its calendar follows, by the name people call it, and the segments it follows."""
    from apps.calendar.models import WorkspaceDateSegment
    from apps.workspaces.views import BRAZIL_TIMEZONES

    zone = workspace.effective_timezone
    segments = WorkspaceDateSegment.objects.for_workspace(workspace.id).select_related("segment")
    return {
        "timezone": dict(BRAZIL_TIMEZONES).get(zone, zone),
        "segments": sorted(str(link.segment) for link in segments),
    }


def sync_app_logo(profile: BrandProfile) -> None:
    """Make the brand's logo across the app the one of its profile.

    ``Workspace.icon`` (the sidebar, the brand picker, the top of the profile)
    becomes a small PNG copy of the icon for light backgrounds or, without one,
    of the logo's light version (``APP_LOGO_SLOTS``); with neither it is emptied. Call it after a change to
    those versions. An image Pillow cannot read refuses the change.
    """
    links = {
        link.role: link
        for link in BrandProfileAsset.objects.filter(profile=profile, role__in=APP_LOGO_SLOTS).select_related("asset")
    }
    link = next((links[role] for role in APP_LOGO_SLOTS if role in links), None)
    workspace = profile.workspace
    copy = None
    if link is not None:
        try:
            with open_image(link.asset.file) as image:
                small = image.convert("RGBA")
                small.thumbnail((APP_LOGO_SIZE, APP_LOGO_SIZE))
                buffer = io.BytesIO()
                small.save(buffer, format="PNG", optimize=True)
        except Exception as error:
            logger.warning("Brand logo %s could not be read: %s", link.asset_id, error)
            raise ProfileError(gettext("This image could not be used as the logo. Try another one.")) from error
        copy = ContentFile(buffer.getvalue(), name="logo.png")
    if workspace.icon:
        workspace.icon.delete(save=False)
    workspace.icon = copy
    workspace.save(update_fields=["icon", "updated_at"])


def remove_asset(link: BrandProfileAsset) -> None:
    """Take an image out of the profile (it stays in the gallery); the app's logo follows a version it came from."""
    with transaction.atomic():
        link.delete()
        if link.role in APP_LOGO_SLOTS:
            sync_app_logo(link.profile)


def add_assets(profile: BrandProfile, role: str, asset_ids) -> int:
    """Show gallery images in the profile under ``role``; returns how many were added.

    Images already there are skipped, and the list stops at the role's limit. A
    named version of the logo (``LOGO_SLOTS``) takes the first image picked in
    place of the one it had.
    """
    limit = ASSET_LIMITS.get(role)
    if limit is None:
        raise ProfileError(gettext("Unknown kind of image."))
    images = gallery_images(profile.workspace, asset_ids)
    if not images:
        raise ProfileError(gettext("Choose an image from the gallery."))
    if role in LOGO_SLOTS:
        in_order = (images[str(value)] for value in asset_ids if str(value) in images)
        image = next(in_order, None) or next(iter(images.values()))
        with transaction.atomic():
            # The profile's row is the lock: two picks at once must not both stay.
            BrandProfile.objects.select_for_update().get(pk=profile.pk)
            BrandProfileAsset.objects.filter(profile=profile, role=role).delete()
            BrandProfileAsset.objects.create(profile=profile, asset=image, role=role)
            sync_app_logo(profile)
        return 1
    with transaction.atomic():
        kept = set(
            BrandProfileAsset.objects.select_for_update()
            .filter(profile=profile, role=role)
            .values_list("asset_id", flat=True)
        )
        room = limit - len(kept)
        # In the order they were picked, which is the order the profile shows them in.
        picked = dict.fromkeys(str(value) for value in asset_ids)
        new = [images[key] for key in picked if key in images and images[key].id not in kept][: max(room, 0)]
        if not new and room <= 0:
            raise ProfileError(
                gettext("This list keeps up to %(max)d images. Remove one to add another.") % {"max": limit}
            )
        BrandProfileAsset.objects.bulk_create(
            BrandProfileAsset(profile=profile, asset=image, role=role) for image in new
        )
    return len(new)


def profile_images(profile: BrandProfile) -> dict[str, list[dict]]:
    """The profile's gallery images by role, each with the address it is seen at,
    the gallery id it is downloaded by and the gallery's ``asset`` itself.

    One the gallery no longer shows to the brand is left out.
    """
    links = list(profile.assets.all())
    images = gallery_images(profile.workspace, [link.asset_id for link in links])
    shown: dict[str, list[dict]] = {role: [] for role in ASSET_LIMITS}
    for link in links:
        image = images.get(str(link.asset_id))
        if image is not None and link.role in shown:
            shown[link.role].append(
                {"id": link.id, "asset_id": image.id, "url": image.file.url, "name": image.filename, "asset": image}
            )
    return shown


def set_persona_photo(persona: BrandPersona, asset_id) -> None:
    """Give the persona a face from the brand's gallery; an empty id takes it away."""
    if not asset_id:
        persona.photo = None
    else:
        image = gallery_images(persona.profile.workspace, [asset_id]).get(str(asset_id))
        if image is None:
            raise ProfileError(gettext("Choose an image from the gallery."))
        persona.photo = image
    persona.save(update_fields=["photo"])


def persona_photos(profile: BrandProfile, personas) -> dict:
    """Where each persona's photo is seen, by persona id; without one the gallery shows, no entry."""
    images = gallery_images(profile.workspace, [persona.photo_id for persona in personas if persona.photo_id])
    return {
        persona.id: images[str(persona.photo_id)].file.url
        for persona in personas
        if persona.photo_id and str(persona.photo_id) in images
    }


# ---------------------------------------------------------------------------
# What agents read
# ---------------------------------------------------------------------------

#: How an agent uses the profile's images, sent with them.
IMAGES_NOTE = (
    "Every image has a media_id from the brand's gallery and a url to download it. The url may expire: "
    "call get_media with the media_id for a fresh one, and pass the media_id when a tool asks for media. "
    "logos holds the named versions (use the one whose 'use' fits the background); logo_variations are other "
    "accepted versions; reference_images show the look the brand's images follow (with image_style); "
    "mascot.images show the mascot (mascot.how_to_use says how to draw it)."
)


#: How an agent uses the mascot, sent with it.
MASCOT_NOTE = (
    "The brand's character. When it speaks, write as its concept, traits and humor say, use its phrases in their "
    "situations and its signature_phrase now and then, and never what humor_avoid lists; its flaws are for humour, "
    "never to make the reader feel bad. When it appears in an art, follow how_to_show and draw the expression that "
    "fits the moment with its pose, from its image when it has one: keep the official model of images. Its series "
    "are the recurring formats it leads. Empty fields were not written yet: do not make them up; propose them with "
    "suggest_brand_profile when the user asks to create or complete the character."
)


MASCOT_FILL_NOTE = (
    "To create or change the mascot, for instance from a personality manual, split it across these sections and "
    "propose each with suggest_brand_profile (section and the fields listed); a list is sent whole and replaces "
    "the current one. Never put the mascot in guidelines or reference."
)


def mascot_sections() -> dict[str, str]:
    """Each section of the mascot an agent proposes to, with its fields (a list as its item's keys)."""
    from .forms import CARD_FORMS, MascotListForm

    sections = {}
    for section, form_class in CARD_FORMS.items():
        if section != "mascot" and not section.startswith("mascot_"):
            continue
        fields = [str(name) for name in form_class._meta.fields or ()]
        if issubclass(form_class, MascotListForm):
            keys = ", ".join(column.key for column in form_class.columns)
            fields.append(f"{form_class.list_field} (list of {{{keys}}})")
        sections[section] = ", ".join(fields)
    return sections


def mascot_for_agents(mascot: BrandMascot, images: list[dict]) -> dict:
    """The mascot as agents read it. ``images`` are the profile's mascot images (``profile_images``)."""
    by_id = {str(image["asset_id"]): agent_image(image["asset"]) for image in images}
    return {
        "how_to_use": MASCOT_NOTE,
        "how_to_fill": {"note": MASCOT_FILL_NOTE, "sections": mascot_sections()},
        "name": mascot.name,
        "tagline": mascot.tagline,
        "concept": mascot.concept,
        "origin": mascot.origin,
        "mania": mascot.mania,
        "motivation": mascot.motivation,
        "mission": mascot.mission,
        "comic_fear": mascot.comic_fear,
        "traits": mascot.traits,
        "flaws": mascot.flaws,
        "humor": mascot.humor,
        "humor_avoid": mascot.humor_avoid,
        "signature_phrase": mascot.signature_phrase,
        "phrases": mascot.phrases,
        "how_to_show": mascot.usage,
        "expressions": [
            {
                "name": expression.get("name", ""),
                "pose": expression.get("pose", ""),
                "image": by_id.get(str(expression.get("asset_id") or "")),
            }
            for expression in mascot.expressions
        ],
        "series": mascot.series,
        "images": list(by_id.values()),
    }


def agent_image(asset: MediaAsset) -> dict:
    """A gallery image as an agent reads it: the id it is referred to by and where to download it."""
    from apps.blog.services import absolute_url

    return {
        "media_id": str(asset.id),
        "filename": asset.filename,
        **({"title": asset.title} if asset.title else {}),
        **({"alt_text": asset.alt_text} if asset.alt_text else {}),
        "mime_type": asset.mime_type,
        # The size is read after the upload; until then it is left out rather than sent as 0.
        **({"width": asset.width, "height": asset.height} if asset.width and asset.height else {}),
        "url": absolute_url(asset.file.url),
    }


def profile_for_agents(profile: BrandProfile) -> dict:
    """The whole profile as an agent reads it before writing or creating art for the brand.

    A focus outside its days is left out, as are proofs that may not be cited.
    The images (logos, references, mascot, personas' photos) come as
    ``agent_image``; ``visual.images_note`` tells the agent how to use them.
    ``missing_essentials`` names what the brand has not written yet.
    """
    workspace = profile.workspace
    references = list(profile.reference_texts.all())
    personas = list(profile.personas.all())
    links = contact_links(profile)
    images = profile_images(profile)
    photos = gallery_images(workspace, [persona.photo_id for persona in personas if persona.photo_id])
    return {
        "brand": {
            "name": workspace.name,
            "category": profile.category,
            "description": workspace.description,
            "service_area": profile.service_area,
            "founded_year": profile.founded_year,
            "team_size": profile.team_size,
            "about": profile.about,
        },
        "offer_summary": profile.offer_summary,
        "audience_summary": profile.audience_summary,
        "differentiator": profile.differentiator,
        "objective": str(profile.get_objective_display()) if profile.objective else "",
        "current_focus": current_focus(profile),
        "tone": {
            "traits": profile.tone_traits,
            "formality_1_to_5": profile.formality,
            "address_reader_as": profile.get_treatment_display() if profile.treatment else "",
            "emoji_use": str(profile.get_emoji_use_display()) if profile.emoji_use else "",
            "words_to_use": profile.words_use,
            "words_to_avoid": profile.words_avoid,
        },
        "default_link": profile.default_link,
        "default_call_to_action": profile.default_cta,
        "link_choice": LINK_CHOICE,
        "contacts": {link["kind"]: link["url"] for link in links if link["kind"] != "other"},
        "contact_uses": {link["kind"]: link["use"] for link in links if link["kind"] != "other" and link["use"]},
        "other_links": [
            {
                "label": link["label"],
                "url": link["url"],
                **({"group": link["group"]} if link.get("group") else {}),
                **({"when_to_use": link["use"]} if link.get("use") else {}),
            }
            for link in profile.contacts.get("other") or []
        ],
        "reference_texts": [{"title": text.title, "body": text.body} for text in references],
        "offers": [
            {
                "name": offer.name,
                "kind": offer.kind,
                "description": offer.description,
                "audience": offer.audience,
                "problem": offer.problem,
                "differentiator": offer.differentiator,
                "price_policy": offer.price_policy,
                "price": offer.price_text if offer.price_policy != BrandOffer.PricePolicy.NONE else "",
                "objections": offer.objection_pairs,
            }
            for offer in profile.offers.all()
        ],
        "proofs": [
            {"kind": proof.kind, "text": proof.text, "author": proof.author}
            for proof in profile.proofs.all()
            if proof.can_cite
        ],
        "personas": [
            {
                "name": persona.name,
                "summary": persona.summary,
                "segment": persona.segment,
                "knowledge": persona.knowledge,
                "channels": persona.channels,
                "pains": persona.pains,
                "desires": persona.desires,
                "notes": persona.notes,
                "photo": agent_image(photos[str(persona.photo_id)]) if str(persona.photo_id) in photos else None,
            }
            for persona in personas
        ],
        "content": {
            "strategy": profile.strategy,
            "pillars": list(workspace.content_categories.values_list("name", flat=True)),
            "formats": [str(FORMATS[key]) for key in profile.formats if key in FORMATS],
            "weekdays": [str(WEEKDAYS[day]) for day in profile.weekdays if day in WEEKDAYS],
            "monthly_post_goal": workspace.monthly_post_goal,
            "recurring_themes": profile.themes,
            "other_calls_to_action": profile.extra_ctas,
            "do": profile.dos,
            "dont": profile.donts,
        },
        "visual": {
            "primary_color": workspace.primary_color,
            "secondary_color": workspace.secondary_color,
            "palette": profile.palette,
            "heading_font": profile.heading_font,
            "body_font": profile.body_font,
            "extra_fonts": profile.extra_fonts,
            "image_style": profile.image_style,
            "image_style_notes": profile.image_style_notes,
            "guidelines": profile.guidelines,
            "images_note": IMAGES_NOTE,
            "logos": [
                {
                    "version": role,
                    "use": str(BrandProfileAsset.Role(role).label),
                    **agent_image(images[role][0]["asset"]),
                }
                for role in LOGO_SLOTS
                if images[role]
            ],
            "missing_logo_versions": [role for role in LOGO_SLOTS if not images[role]],
            "logo_variations": [agent_image(image["asset"]) for image in images["logo"]],
            "reference_images": [agent_image(image["asset"]) for image in images["reference"]],
        },
        "mascot": mascot_for_agents(mascot_or_blank(profile), images["mascot"]),
        "missing_essentials": [card["key"] for card in essentials(profile, len(references)) if not card["done"]],
        "reviewed_at": profile.reviewed_at.isoformat() if profile.reviewed_at else None,
    }


# ---------------------------------------------------------------------------
# Review reminder
# ---------------------------------------------------------------------------


def send_review_reminders(now=None) -> int:
    """Tell each brand's owners and managers that its profile is due for review. Once per review."""
    from django.db.models import F, Q
    from django.urls import reverse
    from django.utils.translation import override

    from apps.members.models import WorkspaceMembership
    from apps.notifications.engine import notify
    from apps.notifications.models import EventType

    now = now or timezone.now()
    due = BrandProfile.objects.filter(
        Q(review_notified_at__isnull=True) | Q(review_notified_at__lt=F("reviewed_at")),
        reviewed_at__lte=now - REVIEW_INTERVAL,
        workspace__is_archived=False,
    ).select_related("workspace")
    sent = 0
    for profile in due:
        people = WorkspaceMembership.objects.filter(
            workspace=profile.workspace,
            workspace_role__in=(WorkspaceMembership.WorkspaceRole.OWNER, WorkspaceMembership.WorkspaceRole.MANAGER),
        ).select_related("user")
        with override(settings.LANGUAGE_CODE):
            for membership in people:
                notify(
                    membership.user,
                    EventType.BRAND_PROFILE_REVIEW_DUE,
                    title=gettext("Time to review the profile of %(brand)s") % {"brand": profile.workspace.name},
                    body=gettext("Check that what the AI agents know about the brand is still true."),
                    data={
                        "action_url": reverse("brand_profile:index", kwargs={"workspace_id": profile.workspace_id}),
                        "workspace_id": str(profile.workspace_id),
                    },
                )
                sent += 1
        profile.review_notified_at = now
        profile.save(update_fields=["review_notified_at"])
    return sent
