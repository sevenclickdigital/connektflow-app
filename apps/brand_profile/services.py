"""Reading and keeping a brand's profile: its essentials, how complete they are and when it was reviewed."""

from __future__ import annotations

import uuid
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dates import WEEKDAYS
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.bio.blocks import NETWORKS, normalize_url, social_url
from apps.media_library.models import MediaAsset

from .models import FORMATS, BrandOffer, BrandPersona, BrandProfile, BrandProfileAsset

#: A profile is due for another look this long after it was last reviewed.
REVIEW_INTERVAL = timedelta(days=90)

#: The essentials count as written from this many reference texts on; the list stops at the maximum.
MIN_REFERENCE_TEXTS = 2
MAX_REFERENCE_TEXTS = 5

#: The brand's other addresses, by the key ``BrandProfile.contacts`` keeps them under.
CONTACT_KINDS = {
    "website": _("Website"),
    **{network: NETWORKS[network]["label"] for network in ("instagram", "whatsapp", "linkedin")},
}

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

#: The page's tabs, in order.
TABS = {
    "essentials": _("Essentials"),
    "offer": _("Offer and audience"),
    "content": _("Content"),
    "visual": _("Visual"),
}

#: How many gallery images the profile shows per role (``BrandProfileAsset.Role``).
ASSET_LIMITS = {"logo": 4, "reference": 8}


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


def current_focus(profile: BrandProfile, today=None) -> str:
    """The focus of the moment, or "" once its last day has passed."""
    if not profile.focus:
        return ""
    today = today or timezone.localdate()
    return "" if profile.focus_until and profile.focus_until < today else profile.focus


def contact_links(profile: BrandProfile) -> list[dict]:
    """The brand's addresses that were filled in, each with where it opens."""
    links = []
    for kind, label in CONTACT_KINDS.items():
        value = str(profile.contacts.get(kind) or "")
        if value:
            links.append({"kind": kind, "label": label, "value": value, "url": contact_url(kind, value)})
    return links


def contact_url(kind: str, value) -> str:
    """Where a contact opens: a network's handle or number becomes its address there. "" when it leads nowhere."""
    return social_url(kind, value) if kind in NETWORKS else normalize_url(value)


def essentials(profile: BrandProfile, reference_count: int | None = None) -> list[dict]:
    """Each card of the essentials and whether its required part is written."""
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
    return [{"key": key, "label": label, "done": done[key]} for key, label in ESSENTIALS.items()]


def completeness(cards: list[dict]) -> dict:
    """How many of the essentials are written, and that as a percentage."""
    done = sum(1 for card in cards if card["done"])
    return {"done": done, "total": len(cards), "percent": round(done * 100 / len(cards))}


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
        description=offer.description,
        audience=offer.audience,
        problem=offer.problem,
        differentiator=offer.differentiator,
        price_policy=offer.price_policy,
        price_text=offer.price_text,
        objections=list(offer.objections),
        position=(last.position + 1) if last else 0,
    )


# ---------------------------------------------------------------------------
# Gallery images
# ---------------------------------------------------------------------------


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


def add_assets(profile: BrandProfile, role: str, asset_ids) -> int:
    """Show gallery images in the profile under ``role``; returns how many were added.

    Images already there are skipped, and the list stops at the role's limit.
    """
    limit = ASSET_LIMITS.get(role)
    if limit is None:
        raise ProfileError(gettext("Unknown kind of image."))
    images = gallery_images(profile.workspace, asset_ids)
    if not images:
        raise ProfileError(gettext("Choose an image from the gallery."))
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
    """The profile's gallery images by role, each with the address it is seen at.

    One the gallery no longer shows to the brand is left out.
    """
    links = list(profile.assets.all())
    images = gallery_images(profile.workspace, [link.asset_id for link in links])
    shown: dict[str, list[dict]] = {role: [] for role in ASSET_LIMITS}
    for link in links:
        image = images.get(str(link.asset_id))
        if image is not None and link.role in shown:
            shown[link.role].append({"id": link.id, "url": image.file.url, "name": image.filename})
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


def profile_for_agents(profile: BrandProfile) -> dict:
    """The whole profile as an agent reads it before writing for the brand.

    A focus past its last day is left out, as are proofs that may not be cited.
    ``missing_essentials`` names what the brand has not written yet.
    """
    workspace = profile.workspace
    references = list(profile.reference_texts.all())
    return {
        "brand": {
            "name": workspace.name,
            "category": profile.category,
            "description": workspace.description,
            "service_area": profile.service_area,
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
        "contacts": {link["kind"]: link["url"] for link in contact_links(profile)},
        "reference_texts": [{"title": text.title, "body": text.body} for text in references],
        "offers": [
            {
                "name": offer.name,
                "description": offer.description,
                "audience": offer.audience,
                "problem": offer.problem,
                "differentiator": offer.differentiator,
                "price_policy": offer.price_policy,
                "price": offer.price_text if offer.price_policy != BrandOffer.PricePolicy.NONE else "",
                "objections": offer.objections,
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
            }
            for persona in profile.personas.all()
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
            "image_style": profile.image_style,
            "image_style_notes": profile.image_style_notes,
            "guidelines": profile.guidelines,
        },
        "missing_essentials": [card["key"] for card in essentials(profile, len(references)) if not card["done"]],
        "reviewed_at": profile.reviewed_at.isoformat() if profile.reviewed_at else None,
    }


# ---------------------------------------------------------------------------
# Review reminder
# ---------------------------------------------------------------------------


def send_review_reminders(now=None) -> int:
    """Tell each brand's owners and managers that its profile is due for review. Once per review."""
    from django.conf import settings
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
