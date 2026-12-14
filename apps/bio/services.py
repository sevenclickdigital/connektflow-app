"""Rules of the link-in-bio page: its address, its blocks, what it shows and what it counts."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext as _

from apps.common.legal_views import PRIVACY_POLICY_URL, TERMS_OF_SERVICE_URL
from apps.media_library.models import MediaAsset

from . import blocks as block_kinds
from . import themes
from .blocks import BLOCK_TYPES, NETWORKS, BioError, normalize_url, social_url
from .layouts import LAYOUTS
from .models import BioBlock, BioEvent, BioPage

logger = logging.getLogger(__name__)

MAX_BLOCKS = 40
STATS_DAYS = 30
# The periods the statistics screen offers.
STATS_PERIODS = (7, 30, 90)

SLUG_MIN, SLUG_MAX = 3, 30
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$")

POSTS_LOOKBACK = 4
PERMALINK_CACHE_SECONDS = 24 * 60 * 60
# The tag a contact gets when it comes from a page's form, so the brand can find them.
FORM_CONTACT_TAG = "link-da-bio"
# Added for who used the page's "Subscribe" button.
SUBSCRIBER_TAG = "inscrito"

_BOT_RE = re.compile(
    r"bot|crawler|spider|slurp|facebookexternalhit|whatsapp|preview|headless|lighthouse|pingdom|curl|wget|python-requests",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Address
# ---------------------------------------------------------------------------


def public_base_url() -> str:
    return settings.BIO_PAGE_URL.rstrip("/")


def public_url(page: BioPage) -> str:
    return f"{public_base_url()}/{page.slug}"


def clean_slug(raw, *, page: BioPage | None = None) -> str:
    """The address as it will be stored, or :class:`BioError` saying why not."""
    slug = str(raw or "").strip().lower()
    if not SLUG_MIN <= len(slug) <= SLUG_MAX:
        raise BioError(
            _("The address needs between %(min)d and %(max)d characters.") % {"min": SLUG_MIN, "max": SLUG_MAX}
        )
    if not _SLUG_RE.match(slug):
        raise BioError(
            _("Use only letters, numbers, hyphens and underscores, starting and ending with a letter or number.")
        )
    if slug in settings.BIO_RESERVED_SLUGS:
        raise BioError(_("This address is reserved. Choose another one."))
    taken = BioPage.objects.filter(slug=slug)
    if page is not None:
        taken = taken.exclude(pk=page.pk)
    if taken.exists():
        raise BioError(_("This address is already in use. Choose another one."))
    return slug


def _suggest_slug(workspace) -> str:
    reserved = settings.BIO_RESERVED_SLUGS
    base = slugify(workspace.name)[:SLUG_MAX].strip("-_")
    if len(base) < SLUG_MIN or base in reserved:
        base = "marca"
    candidate, attempt = base, 1
    while candidate in reserved or BioPage.objects.filter(slug=candidate).exists():
        attempt += 1
        suffix = f"-{attempt}"
        candidate = f"{base[: SLUG_MAX - len(suffix)]}{suffix}"
    return candidate


def page_for(workspace) -> BioPage:
    """The brand's page, created unpublished with a suggested address on first use."""
    page = BioPage.objects.for_workspace(workspace.id).first()
    if page is not None:
        return page
    for _attempt in range(5):
        try:
            with transaction.atomic():
                return BioPage.objects.create(workspace=workspace, slug=_suggest_slug(workspace))
        except IntegrityError:
            existing = BioPage.objects.for_workspace(workspace.id).first()
            if existing is not None:
                return existing
    raise BioError(_("Could not create the page. Try again."))


# ---------------------------------------------------------------------------
# Blocks
# ---------------------------------------------------------------------------


def add_block(page: BioPage, block_type: str, block_settings: dict | None = None) -> BioBlock:
    if block_type not in BLOCK_TYPES:
        raise BioError(_("Unknown kind of block."))
    with transaction.atomic():
        existing = list(page.blocks.select_for_update().only("position"))
        if len(existing) >= MAX_BLOCKS:
            raise BioError(_("The page reached the limit of %(max)d blocks.") % {"max": MAX_BLOCKS})
        position = max((block.position for block in existing), default=-1) + 1
        return BioBlock.objects.create(
            page=page,
            type=block_type,
            position=position,
            settings=block_kinds.clean_settings(block_type, block_settings or {}),
        )


def update_block(block: BioBlock, *, patch=None, is_enabled=None) -> None:
    if is_enabled is not None:
        block.is_enabled = bool(is_enabled)
    block.settings = block_kinds.clean_settings(block.type, patch, block.settings)
    block.save()


# ---------------------------------------------------------------------------
# Pictures: files of the brand's gallery
# ---------------------------------------------------------------------------


def media_folder(workspace):
    """The gallery folder the page's pictures are sent to ("Link in bio"). A picture from any other folder serves as well."""
    from apps.media_library.services import system_folder

    return system_folder(workspace, "bio")


def _picture_urls(workspace, ids) -> dict[str, str]:
    """Where each of ``ids`` can be seen, for those that are images the brand's gallery shows.

    Read on every draw, so a file deleted from the gallery, or no longer shared
    with the brand, leaves the page with it.
    """
    wanted = set()
    for value in ids:
        try:
            wanted.add(str(uuid.UUID(str(value))))
        except ValueError:
            continue
    if not wanted:
        return {}
    assets = MediaAsset.objects.for_workspace_with_shared(workspace.id, workspace.organization_id).filter(
        pk__in=wanted, media_type=MediaAsset.MediaType.IMAGE
    )
    return {str(asset.id): asset.file.url for asset in assets if asset.file}


def pictures(page: BioPage, blocks=None) -> dict[str, str]:
    """The address of every picture of ``blocks`` (the whole page's when not given) and of the page's own."""
    ids = {str(page.avatar_id)} if page.avatar_id else set()
    if page.theme.get("page_image"):
        ids.add(str(page.theme["page_image"]))
    ids |= {str(page.seo[key]) for key in themes.SEO_PICTURES if page.seo.get(key)}
    for block in page.blocks.all() if blocks is None else blocks:
        ids |= block_kinds.image_ids(block.type, block.settings)
    return _picture_urls(page.workspace, ids)


def set_avatar(page: BioPage, asset_id) -> None:
    """Show the gallery file ``asset_id`` as the page's picture; ``None`` brings the brand's logo back."""
    if asset_id is not None:
        asset_id = next(iter(_picture_urls(page.workspace, [asset_id])), None)
        if asset_id is None:
            raise BioError(_("Choose an image from the gallery."))
    page.avatar_id = asset_id
    page.save()


def with_theme(page: BioPage, patch: dict) -> dict:
    """The page's adjustments over its look with ``patch`` on top, keeping only what passes its check.

    A background picture has to be an image the brand's gallery shows; an empty one takes it away.
    """
    theme = {**page.theme, **patch}
    if "page_image" in patch:
        chosen = patch["page_image"]
        if chosen:
            chosen = next(iter(_picture_urls(page.workspace, [chosen])), None)
            if chosen is None:
                raise BioError(_("Choose an image from the gallery."))
            theme["page_image"] = chosen
        else:
            theme.pop("page_image", None)
    return themes.clean_theme(theme)


def with_seo(page: BioPage, patch: dict) -> dict:
    """The page's presentation outside with ``patch`` on top; a picture has to be one the brand's gallery shows."""
    for key in themes.SEO_PICTURES:
        if patch.get(key) and not _picture_urls(page.workspace, [patch[key]]):
            raise BioError(_("Choose an image from the gallery."))
    return themes.clean_seo(patch, page.seo)


def seo_state(page: BioPage, picture_urls: dict[str, str] | None = None) -> dict:
    """The page's own presentation outside, each picture as the address it is fetched from."""
    seo = themes.clean_seo(page.seo)
    chosen = [seo[key] for key in themes.SEO_PICTURES if key in seo]
    known = (_picture_urls(page.workspace, chosen) if chosen else {}) if picture_urls is None else picture_urls
    return {
        **{key: seo.get(key, "") for key in themes.SEO_TEXTS},
        **{f"{key}_url": known.get(seo.get(key, ""), "") for key in themes.SEO_PICTURES},
        "analytics": seo.get("analytics", ""),
    }


def background_url(page: BioPage, picture_urls: dict[str, str] | None = None) -> str:
    """The address of the page's background picture, when it has one that can be drawn."""
    chosen = str(page.theme.get("page_image") or "")
    if not chosen:
        return ""
    known = _picture_urls(page.workspace, [chosen]) if picture_urls is None else picture_urls
    address = known.get(chosen, "")
    # It is written inside a quoted CSS url() in a <style>: one that could leave either is not drawn.
    return "" if set(address) & set('"\\\n<>') else address


def set_block_images(block: BioBlock, asset_ids, *, item_id: str = "") -> None:
    """Show gallery files in the block, in the order they were chosen."""
    usable = _picture_urls(block.page.workspace, asset_ids)
    chosen = list(dict.fromkeys(str(asset_id) for asset_id in asset_ids if str(asset_id) in usable))
    if not chosen:
        raise BioError(_("Choose an image from the gallery."))
    block.settings = block_kinds.with_images(block.type, block.settings, chosen, item_id=item_id)
    block.save()


def remove_block_image(block: BioBlock, place: str = "") -> None:
    block.settings = block_kinds.without_image(block.type, block.settings, place)
    block.save()


def reorder_blocks(page: BioPage, ids) -> None:
    """Put the page's blocks in the order of ``ids``, which must be exactly its blocks."""
    with transaction.atomic():
        current = {str(block.id): block for block in page.blocks.select_for_update()}
        ordered = [str(block_id) for block_id in ids] if isinstance(ids, list) else []
        if len(ordered) != len(current) or set(ordered) != set(current):
            raise BioError(_("The page changed in another window. Reload to see it."))
        for position, block_id in enumerate(ordered):
            current[block_id].position = position
        BioBlock.objects.bulk_update(current.values(), ["position"])


def block_title(block: BioBlock) -> str:
    """The block's name in the editor's list: its own text, else its kind."""
    own = next((block.settings.get(key) for key in ("label", "title", "name", "text") if block.settings.get(key)), "")
    return str(own)[:60] or str(BLOCK_TYPES[block.type]["label"])


def apply_layout(page: BioPage, key: str, *, replace: bool = False) -> list[BioBlock]:
    """Add a ready-made set of blocks after the ones the page already has, or in their place.

    Replacing deletes the page's blocks; their clicks stay counted for the page.
    """
    layout = LAYOUTS.get(key)
    if layout is None:
        raise BioError(_("Unknown template."))
    with transaction.atomic():
        kept = 0 if replace else page.blocks.count()
        if kept + len(layout["blocks"]) > MAX_BLOCKS:
            raise BioError(_("The page reached the limit of %(max)d blocks.") % {"max": MAX_BLOCKS})
        if replace:
            page.blocks.all().delete()
        return [
            add_block(page, block_type, {name: str(value) for name, value in block_settings.items()})
            for block_type, block_settings in layout["blocks"]
        ]


# ---------------------------------------------------------------------------
# What the page shows
# ---------------------------------------------------------------------------


def avatar_url(page: BioPage, picture_urls: dict[str, str] | None = None) -> str:
    """The page's own picture, else the brand's logo, else nothing."""
    if page.avatar_id:
        known = pictures(page, blocks=[]) if picture_urls is None else picture_urls
        if str(page.avatar_id) in known:
            return known[str(page.avatar_id)]
    icon = page.workspace.icon
    return icon.url if icon else ""


def display_title(page: BioPage) -> str:
    return page.title or page.workspace.name


def latest_posts(workspace, count: int) -> list[dict]:
    """The brand's most recent published posts that have a picture, one entry per post."""
    from apps.composer.models import PlatformPost

    rows = (
        PlatformPost.objects.filter(post__workspace=workspace, status=PlatformPost.Status.PUBLISHED)
        .exclude(platform_post_id="")
        .select_related("post", "social_account")
        .prefetch_related("post__media_attachments__media_asset")
        .order_by("-published_at")[: count * POSTS_LOOKBACK]
    )
    posts: list[dict] = []
    seen = set()
    for row in rows:
        if row.post_id in seen:
            continue
        seen.add(row.post_id)
        attachment = next(iter(row.post.media_attachments.all()), None)
        asset = attachment.media_asset if attachment else None
        if asset is None:
            continue
        image = asset.thumbnail.url if asset.thumbnail else (asset.file.url if asset.is_image else "")
        if not image:
            continue
        posts.append({"id": str(row.id), "image": image, "caption": (row.post.caption or "")[:80]})
        if len(posts) == count:
            break
    return posts


def post_destination(page: BioPage, platform_post_id) -> str:
    """Where a picture of the "latest posts" block leads: the post on its network, or "".

    Only for a published post of the page's own brand, and only while the page
    shows that block. Some networks give the link only when asked, so it is
    asked once and remembered.
    """
    from apps.composer.models import PlatformPost
    from apps.composer.services import fetch_post_permalink
    from providers.exceptions import ProviderError

    if not page.blocks.filter(type=BioBlock.Type.POSTS, is_enabled=True).exists():
        return ""
    row = (
        PlatformPost.objects.select_related("social_account", "post")
        .filter(pk=platform_post_id, post__workspace_id=page.workspace_id, status=PlatformPost.Status.PUBLISHED)
        .first()
    )
    if row is None:
        return ""
    key = f"bio:permalink:{row.id}"
    link = cache.get(key)
    if link is None:
        try:
            link = fetch_post_permalink(row)
        except ProviderError as error:
            # A visitor cannot act on it: they are sent back to the page, and the
            # brand sees the account's state where it is shown, on its channels.
            logger.warning("Bio page %s could not read the link of PlatformPost %s: %s", page.slug, row.id, error)
            link = ""
        cache.set(key, link, PERMALINK_CACHE_SECONDS if link else 600)
    return link


def _countdown_end(page: BioPage, value) -> int:
    """The moment a countdown ends, in milliseconds since the epoch, or 0 when not set."""
    try:
        moment = datetime.fromisoformat(str(value or ""))
    except ValueError:
        return 0
    try:
        zone = ZoneInfo(page.workspace.effective_timezone or "UTC")
    except (KeyError, ValueError):
        zone = ZoneInfo("UTC")
    return int(moment.replace(tzinfo=zone).timestamp() * 1000)


def _block_entry(
    page: BioPage, block: BioBlock, *, editor: bool, base_path: str, picture_urls: dict[str, str]
) -> dict | None:
    """What the template draws for one block, or ``None`` when a visitor has nothing to use in it."""
    config = {**block_kinds.default_settings(block.type), **block.settings}
    entry: dict = {
        "id": str(block.id),
        "type": block.type,
        "is_enabled": block.is_enabled,
        "ready": True,
        "kind_label": BLOCK_TYPES[block.type]["label"],
    }
    kind = block.type

    if kind == "link":
        entry.update(
            label=config["label"],
            url=normalize_url(config["url"]),
            style=config["style"],
            highlight=config["highlight"],
        )
        entry["ready"] = bool(entry["label"] and entry["url"])
    elif kind == "whatsapp":
        entry.update(
            label=config["label"] or _("Chat on WhatsApp"),
            url=block_kinds.whatsapp_url(config["phone"], config["message"]),
            highlight=config["highlight"],
        )
        entry["ready"] = bool(entry["url"])
    elif kind == "social":
        items = []
        for item in config["items"]:
            url = social_url(item.get("network"), item.get("value"))
            if url:
                spec = NETWORKS[item["network"]]
                items.append({"network": item["network"], "label": spec["label"], "url": url, "color": spec["color"]})
        entry.update(items=items, style=config["style"])
        entry["ready"] = bool(items)
    elif kind in ("heading", "text"):
        entry["text"] = config["text"]
        entry["ready"] = bool(config["text"])
    elif kind == "image":
        entry.update(image=picture_urls.get(config["image"], ""), alt=config["alt"], url=normalize_url(config["url"]))
        entry["ready"] = bool(entry["image"])
    elif kind == "feature":
        photo, badge = picture_urls.get(config["image"], ""), picture_urls.get(config["badge"], "")
        entry.update(
            title=config["title"],
            description=config["description"],
            url=normalize_url(config["url"]),
            image=photo,
            badge=badge,
            corners=config["corners"],
            # The text keeps to the side the main picture leaves free.
            photo_side=("right" if int(config["photo_x"] or 0) > 50 else "left") if photo else "",
            style=block_kinds.feature_style(config, photo=bool(photo), badge=bool(badge)),
        )
        entry["ready"] = bool(entry["title"] or photo)
    elif kind == "gallery":
        items = [
            {"id": item["id"], "image": picture_urls.get(item.get("image"), ""), "url": normalize_url(item.get("url"))}
            for item in config["items"]
        ]
        entry["items"] = [item for item in items if item["image"]]
        entry["ready"] = bool(entry["items"])
    elif kind == "video":
        entry.update(video_id=block_kinds.youtube_id(config["url"]), title=config["title"])
        entry["ready"] = bool(entry["video_id"])
    elif kind == "music":
        entry["player"] = block_kinds.music_embed(config["url"])
        entry["ready"] = bool(entry["player"])
    elif kind == "product":
        entry.update(
            image=picture_urls.get(config["image"], ""),
            name=config["name"],
            description=config["description"],
            price=config["price"],
            url=normalize_url(config["url"]),
            button=config["button"] or _("Buy"),
            photo=config["photo"],
        )
        entry["ready"] = bool(entry["name"])
    elif kind == "map":
        entry.update(
            address=config["address"],
            url=block_kinds.map_url(config["address"]),
            embed=block_kinds.map_embed(config["address"]) if config["show"] == "map" else "",
            label=config["label"] or _("How to get there"),
        )
        entry["ready"] = bool(entry["url"])
    elif kind == "faq":
        entry["items"] = [item for item in config["items"] if item.get("question") and item.get("answer")]
        entry["ready"] = bool(entry["items"])
    elif kind == "countdown":
        ends = _countdown_end(page, config["ends_at"])
        entry.update(title=config["title"], ends=ends)
        entry["ready"] = ends > timezone.now().timestamp() * 1000
    elif kind == "posts":
        posts = latest_posts(page.workspace, int(config["count"]))
        for post in posts:
            post["url"] = f"{base_path}/post/{post['id']}" if base_path else "#"
        entry.update(title=config["title"], posts=posts)
        entry["ready"] = bool(posts)
    elif kind == "form":
        entry.update(
            title=config["title"] or _("Leave your contact"),
            ask=config["ask"],
            button=config["button"] or _("Send"),
            success=config["success"] or _("Thank you! We will be in touch soon."),
            brand=display_title(page),
        )
    elif kind == "divider":
        entry["style"] = config["style"]

    if not editor and not (block.is_enabled and entry["ready"]):
        return None
    return entry


def share_links(page: BioPage) -> list[dict]:
    """Where the page's share window sends its address: each network's own "share this link" address."""
    address = public_url(page)
    link, text = quote(address, safe=""), quote(display_title(page), safe="")
    targets = {
        "whatsapp": f"https://wa.me/?text={text}%20{link}",
        "x": f"https://twitter.com/intent/tweet?url={link}&text={text}",
        "facebook": f"https://www.facebook.com/sharer/sharer.php?u={link}",
        "linkedin": f"https://www.linkedin.com/sharing/share-offsite/?url={link}",
        "telegram": f"https://t.me/share/url?url={link}&text={text}",
        "email": f"mailto:?subject={text}&body={link}",
    }
    return [
        {"network": key, "label": NETWORKS[key]["label"], "color": NETWORKS[key]["color"], "url": url}
        for key, url in targets.items()
    ]


# How the cookie notice, and the visitor's answer to it, call the brand's own Google Analytics.
ANALYTICS_SERVICE = "Google Analytics"


def outside_services(entries: list[dict]) -> list[str]:
    """The other services the blocks of a page bring content from, each named once.

    A framed map, a video and a music player are pages of Google, YouTube,
    Spotify or Deezer, which may save cookies on whoever opens them. With the
    brand's Google Analytics, they are what the page's cookie notice is about.
    """
    names: list[str] = []
    for entry in entries:
        if not (entry["ready"] and entry["is_enabled"]):
            continue
        if entry["type"] == "map" and entry["embed"]:
            name = "Google Maps"
        elif entry["type"] == "video":
            name = "YouTube"
        elif entry["type"] == "music":
            name = entry["player"]["label"]
        else:
            continue
        if name not in names:
            names.append(name)
    return names


def render_context(page: BioPage, *, editor: bool = False, base_path: str = "") -> dict:
    """What ``bio/public.html`` draws.

    The public page leaves out what a visitor cannot use (a hidden block, a
    button with no destination). The editor's preview draws those too, marked
    as placeholders, so there is something to click on while the page is built.
    ``base_path`` is the page's own address, in front of the routes a block
    posts to; the preview has none and posts nowhere.
    """
    blocks = list(page.blocks.all())
    picture_urls = pictures(page, blocks)
    entries = [
        entry
        for block in blocks
        if (entry := _block_entry(page, block, editor=editor, base_path=base_path, picture_urls=picture_urls))
        is not None
    ]
    title = display_title(page)
    header = themes.clean_header(page.header)
    picture = avatar_url(page, picture_urls)
    # The address is written inside a quoted CSS url(): one that could close the quote is not drawn there.
    show_behind = header["photo"] == "background" and header["visible"] and not set(picture) & set('"\\\n')
    look = themes.resolve(page.template, page.theme)
    backdrop = background_url(page, picture_urls)
    seo = seo_state(page, picture_urls)
    embeds = outside_services(entries)
    return {
        "page": page,
        "title": title,
        # What the browser's tab, a search engine and a shared link show; the page's own when not set.
        "seo": {
            "title": seo["title"] or title,
            "description": seo["description"] or page.headline or title,
            "image_url": seo["image_url"] or picture,
            "favicon_url": seo["favicon_url"],
        },
        "initials": "".join(word[0] for word in title.split()[:2]).upper(),
        "headline": page.headline,
        "avatar_url": picture,
        "header": header,
        # The other tool's form the "Subscribe" window posts to; None while it writes to the contacts.
        "subscribe_form": themes.outside_form(header),
        "share_links": share_links(page) if header["share"] else [],
        # The address as people read it, without its scheme.
        "share_address": public_url(page).split("://", 1)[-1],
        # The picture drawn behind the whole page, when the top asks for that.
        "page_photo": picture if show_behind else "",
        "blocks": entries,
        # Who may save cookies on a visitor, for the notice that asks about them; nobody, no notice.
        # The brand's Google Analytics is one of them, and measures only who accepted.
        "outside_services": embeds,
        "analytics_id": seo["analytics"],
        "consent_services": [*embeds, ANALYTICS_SERVICE] if seo["analytics"] else embeds,
        "privacy_url": PRIVACY_POLICY_URL,
        "terms_url": TERMS_OF_SERVICE_URL,
        "css_variables": themes.css_variables(look, backdrop),
        "font_faces": themes.font_faces(look),
        # The effects the brand turned on; blurring needs a picture to blur and no other one behind the page.
        "effects": [
            name
            for name in themes.SWITCHES
            if look[name] and (name != "image_blur" or (backdrop and look["background"] == "image" and not show_behind))
        ]
        + ([f"motion-{look['motion_style']}"] if look["motion"] else []),
        "public_url": public_url(page),
        "base_path": base_path,
        "editor": editor,
    }


# ---------------------------------------------------------------------------
# The contact form
# ---------------------------------------------------------------------------


def submit_contact(page: BioPage, data, *, ask: str, tags: list[str]) -> None:
    """Turn a filled form into a contact of the brand, or raise :class:`BioError` naming what is missing.

    ``ask`` is what the form asks besides the name ("both", "email" or "phone")
    and ``tags`` mark where the contact came from. Someone the brand already
    has by that e-mail or phone is left as they are.
    """
    from apps.contacts.models import ChannelKind, Contact, ContactChannel
    from apps.contacts.services import ChannelInput, normalize_channel_value, refresh_interactions, save_channels

    name = str(data.get("name") or "").strip()[:200]
    if not name:
        raise BioError(_("Tell us your name."))
    channels = []
    if ask in ("both", "email"):
        email = normalize_channel_value(ChannelKind.EMAIL, str(data.get("email") or "")[:254])
        try:
            validate_email(email)
        except ValidationError:
            raise BioError(_("Enter a valid e-mail.")) from None
        channels.append(ChannelInput(ChannelKind.EMAIL, email))
    if ask in ("both", "phone"):
        phone = normalize_channel_value(ChannelKind.PHONE, str(data.get("phone") or "")[:30])
        if not 9 <= len(phone) <= 17:
            raise BioError(_("Enter a valid phone, with the area code."))
        channels.append(ChannelInput(ChannelKind.PHONE, phone))

    known = ContactChannel.objects.filter(
        workspace_id=page.workspace_id,
        kind__in=[channel.kind for channel in channels],
        value__in=[channel.value for channel in channels],
    )
    if known.exists():
        return
    channels[0].is_primary = True
    with transaction.atomic():
        contact = Contact.objects.create(
            workspace_id=page.workspace_id,
            name=name,
            status=Contact.Status.LEAD,
            source=Contact.Source.WEBSITE,
            tags=tags,
        )
        save_channels(contact, channels)
        refresh_interactions(contact)


# ---------------------------------------------------------------------------
# Visits and clicks
# ---------------------------------------------------------------------------


def _visitor_hash(request) -> str:
    from apps.accounts.impersonation import client_ip

    agent = request.headers.get("User-Agent", "")
    day = timezone.now().date().isoformat()
    message = f"{client_ip(request) or ''}|{agent}|{day}".encode()
    return hmac.new(f"bio-visitor:{settings.SECRET_KEY}".encode(), message, hashlib.sha256).hexdigest()[:32]


def record_event(request, page: BioPage, event_type: str, *, block: BioBlock | None = None, target: str = "") -> bool:
    """Count a visit or a click, unless it comes from a crawler or a link preview."""
    agent = request.headers.get("User-Agent", "")
    if not agent or _BOT_RE.search(agent):
        return False
    BioEvent.objects.create(
        page=page, block=block, type=event_type, target=target[:40], visitor_hash=_visitor_hash(request)
    )
    return True


def stats(page: BioPage, days: int = STATS_DAYS) -> dict:
    """Visits, visitors and clicks of the last ``days`` days, and clicks per block."""
    since = timezone.now() - timedelta(days=days)
    events = BioEvent.objects.filter(page=page, created_at__gte=since)
    views = events.filter(type=BioEvent.Type.VIEW)
    clicks = events.filter(type=BioEvent.Type.CLICK)
    per_block = clicks.exclude(block=None).values("block_id").annotate(total=Count("id"))
    return {
        "days": days,
        "views": views.count(),
        "visitors": views.values("visitor_hash").distinct().count(),
        "clicks": clicks.count(),
        "block_clicks": {str(row["block_id"]): row["total"] for row in per_block},
    }


def overview(page: BioPage, days: int = STATS_DAYS) -> dict:
    """The page's numbers for its statistics screen: totals, each day, each block and each network.

    Days are the brand's own (its time zone), today included. ``blocks`` lists
    every block of the page a visitor can click, the most clicked first, and
    ends with the clicks of blocks since removed, so the rows add up to the total.
    """
    if days not in STATS_PERIODS:
        days = STATS_DAYS
    try:
        zone = ZoneInfo(page.workspace.effective_timezone or "UTC")
    except (KeyError, ValueError):
        zone = ZoneInfo("UTC")
    today = timezone.now().astimezone(zone).date()
    first = today - timedelta(days=days - 1)
    since = datetime.combine(first, datetime.min.time(), tzinfo=zone)
    events = BioEvent.objects.filter(page=page, created_at__gte=since)
    views = events.filter(type=BioEvent.Type.VIEW)
    clicks = events.filter(type=BioEvent.Type.CLICK)

    per_day = {
        (row["day"], row["type"]): row["total"]
        for row in events.annotate(day=TruncDate("created_at", tzinfo=zone))
        .values("day", "type")
        .annotate(total=Count("id"))
    }
    calendar = [first + timedelta(days=offset) for offset in range(days)]
    total_views, total_clicks = views.count(), clicks.count()

    per_block = {row["block_id"]: row["total"] for row in clicks.values("block_id").annotate(total=Count("id"))}
    rows = [
        {
            "title": block_title(block),
            "kind": BLOCK_TYPES[block.type]["label"],
            "is_enabled": block.is_enabled,
            "clicks": per_block.get(block.id, 0),
        }
        for block in page.blocks.all()
        if BLOCK_TYPES[block.type].get("clicks")
    ]
    rows.sort(key=lambda row: -row["clicks"])
    if per_block.get(None):
        rows.append(
            {"title": _("Blocks removed from the page"), "kind": "", "is_enabled": True, "clicks": per_block[None]}
        )
    for row in rows:
        row["share"] = round(100 * row["clicks"] / total_clicks) if total_clicks else 0

    networks = [
        {
            "label": NETWORKS[row["target"][7:]]["label"],
            "color": NETWORKS[row["target"][7:]]["color"],
            "clicks": row["total"],
        }
        for row in clicks.filter(target__startswith="social:")
        .values("target")
        .annotate(total=Count("id"))
        .order_by("-total")
        if row["target"][7:] in NETWORKS
    ]
    return {
        "days": days,
        "views": total_views,
        "visitors": views.values("visitor_hash").distinct().count(),
        "clicks": total_clicks,
        # Clicks for every hundred visits.
        "click_rate": round(100 * total_clicks / total_views) if total_views else 0,
        "series": {
            "days": [day.isoformat() for day in calendar],
            "views": [per_day.get((day, BioEvent.Type.VIEW), 0) for day in calendar],
            "clicks": [per_day.get((day, BioEvent.Type.CLICK), 0) for day in calendar],
        },
        "blocks": rows,
        "networks": networks,
    }
