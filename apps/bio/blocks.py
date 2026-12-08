"""The kinds of block a bio page is built from: what each one holds and what it may hold.

One table (``BLOCK_TYPES``) says, per kind, its name in the editor and its
fields, in the order the editor shows them. The editor draws its form from it and ``clean_settings`` checks a save
against it, so a new simple block is one more entry here plus its markup in
``bio/public.html``.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext_lazy

from apps.common.validators import is_valid_hex_color

MAX_SOCIAL_ITEMS = 12
MAX_FAQ_ITEMS = 10
MAX_GALLERY_ITEMS = 8


class BioError(Exception):
    """A change the page cannot accept; the message is shown to the person editing."""


# Where a typed handle leads on each network. ``kind`` picks how the value is
# read: a handle after the prefix, digits only, or an e-mail address.
NETWORKS: dict[str, dict[str, Any]] = {
    "instagram": {"label": "Instagram", "prefix": "https://instagram.com/", "placeholder": gettext_lazy("@mybrand"), "color": "#E1306C"},
    "whatsapp": {"label": "WhatsApp", "prefix": "https://wa.me/", "placeholder": "5543999998888", "color": "#25D366", "kind": "digits"},
    "facebook": {"label": "Facebook", "prefix": "https://facebook.com/", "placeholder": gettext_lazy("mybrand"), "color": "#1877F2"},
    "tiktok": {"label": "TikTok", "prefix": "https://tiktok.com/@", "placeholder": gettext_lazy("@mybrand"), "color": "#111111"},
    "youtube": {"label": "YouTube", "prefix": "https://youtube.com/@", "placeholder": gettext_lazy("@mychannel"), "color": "#FF0000"},
    "linkedin": {"label": "LinkedIn", "prefix": "https://linkedin.com/company/", "placeholder": gettext_lazy("my-company"), "color": "#0A66C2"},
    "x": {"label": "X", "prefix": "https://x.com/", "placeholder": gettext_lazy("@mybrand"), "color": "#111111"},
    "threads": {"label": "Threads", "prefix": "https://threads.net/@", "placeholder": gettext_lazy("@mybrand"), "color": "#111111"},
    "pinterest": {"label": "Pinterest", "prefix": "https://pinterest.com/", "placeholder": gettext_lazy("mybrand"), "color": "#BD081C"},
    "telegram": {"label": "Telegram", "prefix": "https://t.me/", "placeholder": gettext_lazy("@mybrand"), "color": "#26A5E4"},
    "email": {"label": gettext_lazy("E-mail"), "prefix": "mailto:", "placeholder": gettext_lazy("contact@mybrand.com"), "color": "#475569", "kind": "email"},
}  # fmt: skip


# ---------------------------------------------------------------------------
# Destinations
# ---------------------------------------------------------------------------


def normalize_url(raw) -> str:
    """A destination a visitor may be sent to, or "" when the text is not one.

    A bare domain gets ``https://``. Only web, e-mail and phone links pass:
    anything else (``javascript:``, ``data:``…) would run in the page.
    """
    url = str(raw or "").strip()
    if not url:
        return ""
    if re.match(r"^(mailto|tel):[^\s<>\"']+$", url, re.IGNORECASE):
        return url
    if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.IGNORECASE) or re.match(r"^[^/:]+:\d", url):
        url = f"https://{url}"
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc or re.search(r"[\s<>\"']", url):
        return ""
    return url


def social_url(network: str, value) -> str:
    """Where a network's icon leads: the handle or number typed, or a full link."""
    spec = NETWORKS.get(network)
    value = str(value or "").strip()
    if not spec or not value:
        return ""
    kind = spec.get("kind")
    if kind == "email":
        return f"mailto:{value}" if re.match(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[^@\s<>\"']+$", value) else ""
    if re.match(r"^https?://", value, re.IGNORECASE):
        return normalize_url(value)
    if kind == "digits":
        digits = re.sub(r"\D", "", value)
        return f"{spec['prefix']}{digits}" if digits else ""
    handle = value.lstrip("@/").strip()
    return f"{spec['prefix']}{quote(handle, safe='._-/')}" if handle else ""


def whatsapp_url(phone, message="") -> str:
    digits = re.sub(r"\D", "", str(phone or ""))
    if not digits:
        return ""
    text = str(message or "").strip()
    return f"https://wa.me/{digits}?text={quote(text)}" if text else f"https://wa.me/{digits}"


def map_url(address) -> str:
    address = str(address or "").strip()
    return f"https://www.google.com/maps/search/?api=1&query={quote(address)}" if address else ""


def map_embed(address) -> str:
    """Google's map of ``address`` as a page to frame, which asks for no key."""
    address = str(address or "").strip()
    return f"https://www.google.com/maps?q={quote(address)}&output=embed" if address else ""


_YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com")  # fmt: skip
_YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def youtube_id(raw) -> str:
    """The video a YouTube link points at (watch, short link, Shorts, live, embed), or ""."""
    parts = urlsplit(normalize_url(raw))
    host = (parts.hostname or "").lower()
    path = [piece for piece in parts.path.split("/") if piece]
    candidate = ""
    if host == "youtu.be" and path:
        candidate = path[0]
    elif host in _YOUTUBE_HOSTS:
        if path[:1] == ["watch"]:
            candidate = (parse_qs(parts.query).get("v") or [""])[0]
        elif len(path) >= 2 and path[0] in ("shorts", "embed", "live", "v"):
            candidate = path[1]
    return candidate if _YOUTUBE_ID.match(candidate) else ""


_MUSIC_KINDS = ("track", "album", "playlist", "artist", "episode", "show")
_MUSIC_ID = re.compile(r"^[A-Za-z0-9]{1,40}$")


def music_embed(raw) -> dict:
    """The player of a Spotify or Deezer link: ``service``, ``embed`` and ``height``, or {}.

    The address of the player is built here from the kind and the id found in
    the link, never taken from what was typed.
    """
    parts = urlsplit(normalize_url(raw))
    host = (parts.hostname or "").lower()
    path = [piece for piece in parts.path.split("/") if piece]
    # Both services put a language in front of some links ("/intl-pt/", "/br/").
    if path and path[0] not in _MUSIC_KINDS:
        path = path[1:]
    if len(path) < 2 or path[0] not in _MUSIC_KINDS or not _MUSIC_ID.match(path[1]):
        return {}
    kind, item_id = path[0], path[1]
    compact = kind in ("track", "episode")
    if host == "open.spotify.com":
        return {
            "service": "spotify",
            "label": "Spotify",
            "color": "#1DB954",
            "embed": f"https://open.spotify.com/embed/{kind}/{item_id}",
            "height": 152 if compact else 352,
        }
    if host in ("deezer.com", "www.deezer.com"):
        return {
            "service": "deezer",
            "label": "Deezer",
            "color": "#A238FF",
            "embed": f"https://widget.deezer.com/widget/auto/{kind}/{item_id}",
            "height": 150 if compact else 300,
        }
    return {}


# ---------------------------------------------------------------------------
# The table of block kinds
# ---------------------------------------------------------------------------


def _text(key, label, limit, **extra):
    return {"key": key, "kind": "text", "label": label, "limit": limit, **extra}


def _area(key, label, limit, **extra):
    return {"key": key, "kind": "textarea", "label": label, "limit": limit, **extra}


def _url(key, label, **extra):
    return {"key": key, "kind": "url", "label": label, "limit": 300, "placeholder": "https://...", **extra}


def _choice(key, label, options, **extra):
    return {"key": key, "kind": "choice", "label": label, "options": options, **extra}


def _color(key, label, default, **extra):
    return {"key": key, "kind": "color", "label": label, "default": default, **extra}


def _range(key, label, least, most, default, **extra):
    return {"key": key, "kind": "range", "label": label, "min": least, "max": most, "default": default, **extra}


def _picture(key="image", label=None, **extra):
    """A place for one gallery file. It is filled by :func:`with_images`, never by a save of the fields."""
    return {"key": key, "kind": "picture", "label": label or gettext_lazy("Picture"), **extra}


# A way a button calls for the tap, for the one the brand wants pressed most.
_HIGHLIGHT = _choice(
    "highlight",
    gettext_lazy("Highlight"),
    [
        ("none", gettext_lazy("None")),
        ("pulse", gettext_lazy("Pulse")),
        ("shake", gettext_lazy("Shake")),
        ("shine", gettext_lazy("Shine")),
    ],
)

# ``fields`` are the values of a block. ``items`` names the list a block keeps
# beside them and ``clicks`` says its links are counted. A field with ``when``
# (another field's key and value) is offered only while that one holds.
BLOCK_TYPES: dict[str, dict[str, Any]] = {
    "link": {
        "label": gettext_lazy("Button / link"),
        "hint": gettext_lazy("A button that opens a link"),
        "clicks": True,
        "fields": [
            _text("label", gettext_lazy("Button text"), 60, placeholder=gettext_lazy("E.g.: See the catalog")),
            _url("url", gettext_lazy("Link")),
            _choice("style", gettext_lazy("Style"), [("filled", gettext_lazy("Filled")), ("outline", gettext_lazy("Outline"))]),
            _HIGHLIGHT,
        ],
    },
    "whatsapp": {
        "label": gettext_lazy("WhatsApp button"),
        "hint": gettext_lazy("Opens a chat with a ready message"),
        "clicks": True,
        "fields": [
            _text("label", gettext_lazy("Button text"), 60, placeholder=gettext_lazy("Chat on WhatsApp")),
            _text("phone", gettext_lazy("Number with country and area code"), 30, placeholder="5543999998888"),
            _area("message", gettext_lazy("Ready message"), 300, placeholder=gettext_lazy("Hi! I came from your bio link.")),
            _HIGHLIGHT,
        ],
    },
    "social": {
        "label": gettext_lazy("Social networks"),
        "hint": gettext_lazy("Icons of your profiles"),
        "clicks": True,
        "items": "social",
        "fields": [
            _choice(
                "style",
                gettext_lazy("Icon format"),
                [("brand", gettext_lazy("Network color")), ("solid", gettext_lazy("Single color")), ("plain", gettext_lazy("Icon only"))],
            ),
        ],
    },
    "heading": {
        "label": gettext_lazy("Section title"),
        "hint": gettext_lazy("Separates groups of blocks"),
        "fields": [_text("text", gettext_lazy("Title"), 80, placeholder=gettext_lazy("E.g.: Our products"))],
    },
    "text": {
        "label": gettext_lazy("Text"),
        "hint": gettext_lazy("A paragraph: opening hours, a notice"),
        "fields": [_area("text", gettext_lazy("Text"), 500)],
    },
    "image": {
        "label": gettext_lazy("Image / banner"),
        "hint": gettext_lazy("A picture, with a link if you want"),
        "clicks": True,
        "fields": [
            _text("alt", gettext_lazy("What the image shows"), 120, help=gettext_lazy("Read aloud to people who cannot see the image.")),
            _url("url", gettext_lazy("Link when clicked"), optional=True),
            _picture(),
        ],
    },
    "feature": {
        "label": gettext_lazy("Highlight card"),
        "hint": gettext_lazy("A colored card with a cut-out picture, a title and a seal"),
        "clicks": True,
        "fields": [
            _text("title", gettext_lazy("Title"), 60, placeholder=gettext_lazy("E.g.: Strategic consulting")),
            _area("description", gettext_lazy("Description"), 160, optional=True),
            _url("url", gettext_lazy("Link when clicked"), optional=True),
            _choice("fill", gettext_lazy("Card color"), [("solid", gettext_lazy("Solid color")), ("gradient", gettext_lazy("Gradient"))]),
            _color("color", gettext_lazy("Color"), "#1F4FA0"),
            _color("color_end", gettext_lazy("Second color"), "#0B1B34", when=("fill", "gradient")),
            _color("text_color", gettext_lazy("Text color"), "#FFFFFF"),
            _choice("corners", gettext_lazy("Corners"), [("round", pgettext_lazy("card corners", "Rounded")), ("straight", pgettext_lazy("card corners", "Straight"))]),
            _picture("image", gettext_lazy("Main picture"), help=gettext_lazy("A picture without background (PNG) looks best.")),
            _range("photo_x", gettext_lazy("Main picture: left to right"), 0, 100, 0, unit="%"),
            _range(
                "photo_size",
                gettext_lazy("Main picture: size"),
                40,
                160,
                110,
                unit="%",
                help=gettext_lazy("Above 100% the picture rises out of the card."),
            ),
            _picture("badge", gettext_lazy("Complementary picture"), help=gettext_lazy("A seal or an icon on the top edge of the card.")),
            _range("badge_x", gettext_lazy("Complementary picture: left to right"), 0, 100, 100, unit="%"),
            _range("badge_size", gettext_lazy("Complementary picture: size"), 24, 120, 56, unit="px"),
        ],
    },
    "gallery": {
        "label": gettext_lazy("Gallery"),
        "hint": gettext_lazy("Several pictures side by side"),
        "clicks": True,
        "items": "gallery",
        "fields": [],
    },
    "video": {
        "label": gettext_lazy("YouTube video"),
        "hint": gettext_lazy("Plays on the page itself"),
        "fields": [
            {"key": "url", "kind": "video", "label": gettext_lazy("Video link"), "limit": 300, "placeholder": "https://youtube.com/watch?v=..."},
            _text("title", gettext_lazy("Title"), 80, optional=True),
        ],
    },
    "music": {
        "label": gettext_lazy("Music"),
        "hint": gettext_lazy("Spotify or Deezer player"),
        "fields": [
            {
                "key": "url",
                "kind": "music",
                "label": gettext_lazy("Spotify or Deezer link"),
                "limit": 300,
                "placeholder": "https://open.spotify.com/...",
                "help": gettext_lazy("A song, album, playlist, artist or podcast. In the app, use Share and copy the link."),
            },
        ],
    },
    "product": {
        "label": gettext_lazy("Product / offer"),
        "hint": gettext_lazy("Picture, name, description, price and button"),
        "clicks": True,
        "fields": [
            _text("name", gettext_lazy("Name"), 80),
            _area("description", gettext_lazy("Description"), 300, optional=True),
            _text("price", gettext_lazy("Price"), 30, placeholder="R$ 99,90", optional=True),
            _url("url", gettext_lazy("Link to buy")),
            _text("button", gettext_lazy("Button text"), 40, placeholder=gettext_lazy("Buy")),
            _choice(
                "photo",
                gettext_lazy("Picture position"),
                [("top", gettext_lazy("Top")), ("left", gettext_lazy("Left")), ("right", gettext_lazy("Right"))],
            ),
            _picture(),
        ],
    },
    "map": {
        "label": gettext_lazy("Address / map"),
        "hint": gettext_lazy("Your address with directions"),
        "clicks": True,
        "fields": [
            _text("address", gettext_lazy("Address"), 200, placeholder=gettext_lazy("Street, number, city")),
            _text("label", gettext_lazy("Button text"), 60, placeholder=gettext_lazy("How to get there")),
            _choice(
                "show",
                gettext_lazy("Map"),
                [("button", gettext_lazy("Only the button")), ("map", gettext_lazy("Map on the page"))],
                help=gettext_lazy("The map is Google's own and loads with the page, without any key."),
            ),
        ],
    },
    "faq": {
        "label": gettext_lazy("Frequent questions"),
        "hint": gettext_lazy("Questions that open and close"),
        "items": "faq",
        "fields": [],
    },
    "countdown": {
        "label": gettext_lazy("Countdown"),
        "hint": gettext_lazy("Time left until a date"),
        "fields": [
            _text("title", gettext_lazy("Title"), 80, placeholder=gettext_lazy("E.g.: The sale ends in")),
            {"key": "ends_at", "kind": "datetime", "label": gettext_lazy("Date and time"), "help": gettext_lazy("In the brand's time zone. After that moment the block leaves the page.")},
        ],
    },
    "posts": {
        "label": gettext_lazy("Latest posts"),
        "hint": gettext_lazy("What you published through Connekt Flow"),
        "clicks": True,
        "fields": [
            _text("title", gettext_lazy("Title"), 80, optional=True),
            _choice("count", gettext_lazy("How many"), [("3", "3"), ("6", "6"), ("9", "9")], default="6"),
        ],
    },
    "form": {
        "label": gettext_lazy("Contact form"),
        "hint": gettext_lazy("Who fills it in becomes a contact"),
        "fields": [
            _text("title", gettext_lazy("Title"), 80, placeholder=gettext_lazy("Leave your contact")),
            _choice(
                "ask",
                gettext_lazy("What to ask besides the name"),
                [("both", gettext_lazy("E-mail and phone")), ("email", gettext_lazy("E-mail")), ("phone", gettext_lazy("Phone"))],
            ),
            _text("button", gettext_lazy("Button text"), 40, placeholder=gettext_lazy("Send")),
            _text("success", gettext_lazy("Message after sending"), 120, placeholder=gettext_lazy("Thank you! We will be in touch soon.")),
        ],
    },
    "divider": {
        "label": gettext_lazy("Divider"),
        "hint": gettext_lazy("A line or a space between blocks"),
        "fields": [_choice("style", gettext_lazy("Style"), [("line", gettext_lazy("Line")), ("space", gettext_lazy("Space"))])],
    },
}  # fmt: skip


def picture_keys(block_type: str) -> list[str]:
    """The places for a picture a kind of block has, in the editor's order."""
    return [field["key"] for field in BLOCK_TYPES.get(block_type, {}).get("fields", []) if field["kind"] == "picture"]


def default_settings(block_type: str) -> dict:
    spec = BLOCK_TYPES[block_type]
    defaults: dict[str, Any] = {}
    for field in spec["fields"]:
        if field["kind"] == "choice":
            defaults[field["key"]] = field.get("default") or field["options"][0][0]
        else:
            defaults[field["key"]] = field.get("default", "")
    if spec.get("items"):
        defaults["items"] = []
    return defaults


def _clean_field(field: dict, raw) -> Any:
    """The value to store for one field, or ``None`` to leave it as it is."""
    kind = field["kind"]
    if kind == "picture":
        return None
    if kind == "range":
        try:
            number = int(raw)
        except (TypeError, ValueError):
            return None
        return number if field["min"] <= number <= field["max"] and not isinstance(raw, bool) else None
    value = str(raw or "").strip()
    if kind == "color":
        return value.upper() if is_valid_hex_color(value) else None
    if kind == "choice":
        return value if value in [option for option, _label in field["options"]] else None
    if kind == "datetime":
        if not value:
            return ""
        try:
            return datetime.fromisoformat(value).replace(tzinfo=None).isoformat(timespec="minutes")
        except ValueError:
            raise BioError(_("This date is not valid.")) from None
    value = value[: field["limit"]]
    if kind == "url":
        url = normalize_url(value)
        if value and not url:
            raise BioError(_("This link is not valid. Use an address like https://example.com."))
        return url
    if kind == "video" and value and not youtube_id(value):
        raise BioError(_("This is not a YouTube video link."))
    if kind == "music" and value and not music_embed(value):
        raise BioError(_("Use the link of a song, album, playlist, artist or podcast on Spotify or Deezer."))
    return value


def _clean_items(kind: str, raw: list, current: list) -> list:
    items: list[dict] = []
    if kind == "social":
        seen = set()
        for item in raw[:MAX_SOCIAL_ITEMS]:
            network = item.get("network") if isinstance(item, dict) else None
            if network in NETWORKS and network not in seen:
                seen.add(network)
                items.append({"network": network, "value": str(item.get("value") or "").strip()[:200]})
    elif kind == "faq":
        for item in raw[:MAX_FAQ_ITEMS]:
            if isinstance(item, dict):
                items.append(
                    {
                        "question": str(item.get("question") or "").strip()[:120],
                        "answer": str(item.get("answer") or "").strip()[:600],
                    }
                )
    elif kind == "gallery":
        # A save may reorder the pictures, drop some and change their links.
        # Which file each one is comes from what is stored, never from the save.
        stored = {item["id"]: item for item in current if isinstance(item, dict) and item.get("id")}
        for item in raw[:MAX_GALLERY_ITEMS]:
            known = stored.pop(item.get("id"), None) if isinstance(item, dict) else None
            if known is None:
                continue
            typed = str(item.get("url") or "").strip()[:300]
            url = normalize_url(typed)
            if typed and not url:
                raise BioError(_("This link is not valid. Use an address like https://example.com."))
            items.append({"id": known["id"], "image": known["image"], "url": url})
    return items


def clean_settings(block_type: str, patch, current: dict | None = None) -> dict:
    """``current`` with ``patch`` applied, holding only what the block type keeps.

    A picture is never part of a patch: picture fields are set by
    :func:`with_images` alone, from gallery files checked against the brand, so
    a save cannot point a block at a file of another brand.
    """
    spec = BLOCK_TYPES[block_type]
    settings_now = {**default_settings(block_type), **(current or {})}
    if not isinstance(patch, dict):
        return settings_now
    for field in spec["fields"]:
        if field["key"] in patch:
            value = _clean_field(field, patch[field["key"]])
            if value is not None:
                settings_now[field["key"]] = value
    if spec.get("items") and isinstance(patch.get("items"), list):
        settings_now["items"] = _clean_items(spec["items"], patch["items"], settings_now["items"])
    return settings_now


# ---------------------------------------------------------------------------
# Pictures
# ---------------------------------------------------------------------------


def image_ids(block_type: str, settings: dict) -> set[str]:
    """The gallery files (``MediaAsset`` ids) a block's settings point at."""
    spec = BLOCK_TYPES.get(block_type, {})
    ids = {str(settings[key]) for key in picture_keys(block_type) if settings.get(key)}
    if spec.get("items") == "gallery":
        ids.update(str(item["image"]) for item in settings.get("items", []) if item.get("image"))
    return ids


def with_images(block_type: str, settings: dict, asset_ids: list[str], *, item_id: str = "") -> dict:
    """``settings`` showing the gallery files ``asset_ids``, which the caller has checked.

    A block with places for pictures puts the first in the place ``item_id``
    names (its first place when none is named). A picture gallery replaces the
    picture ``item_id`` names with the first, or else adds them all.
    """
    spec = BLOCK_TYPES[block_type]
    gallery = spec.get("items") == "gallery"
    places = picture_keys(block_type)
    if not (places or gallery) or not asset_ids or (places and item_id and item_id not in places):
        raise BioError(_("This block has no picture."))
    settings_now = {**default_settings(block_type), **settings}
    if not gallery:
        settings_now[item_id or places[0]] = asset_ids[0]
        return settings_now

    items = [dict(item) for item in settings_now["items"]]
    target = next((item for item in items if item.get("id") == item_id), None) if item_id else None
    if target is not None:
        target["image"] = asset_ids[0]
    else:
        if len(items) + len(asset_ids) > MAX_GALLERY_ITEMS:
            raise BioError(_("The gallery reached the limit of %(max)d pictures.") % {"max": MAX_GALLERY_ITEMS})
        items.extend({"id": uuid.uuid4().hex[:12], "image": asset_id, "url": ""} for asset_id in asset_ids)
    settings_now["items"] = items
    return settings_now


def without_image(block_type: str, settings: dict, place: str = "") -> dict:
    """``settings`` with the picture of ``place`` taken away (the block's first place when none is named)."""
    places = picture_keys(block_type)
    if not places or (place and place not in places):
        return settings
    return {**settings, place or places[0]: ""}


# ---------------------------------------------------------------------------
# The highlight card
# ---------------------------------------------------------------------------

# The card's least height, which its pictures are measured against.
FEATURE_HEIGHT_REM = 9
# How much of the complementary picture stands above the card's top edge.
FEATURE_BADGE_ABOVE = 0.35


def feature_style(config: dict, *, photo: bool, badge: bool) -> str:
    """The highlight card's colors and the place of its pictures, as CSS variables.

    Every value is read again against the block's own fields, so what reaches
    the page's ``style`` is a color or a number and nothing else.
    """
    fields = {field["key"]: field for field in BLOCK_TYPES["feature"]["fields"]}

    def value(key):
        cleaned = _clean_field(fields[key], config.get(key))
        return fields[key]["default"] if cleaned is None else cleaned

    color = value("color")
    fill = f"linear-gradient(135deg, {color}, {value('color_end')})" if config.get("fill") == "gradient" else color
    photo_height = FEATURE_HEIGHT_REM * value("photo_size") / 100
    photo_rise = max(0.0, photo_height - FEATURE_HEIGHT_REM) if photo else 0.0
    badge_rise = value("badge_size") * FEATURE_BADGE_ABOVE if badge else 0.0
    return "; ".join(
        [
            f"--feature-fill: {fill}",
            f"--feature-text: {value('text_color')}",
            f"--feature-photo-x: {value('photo_x')}%",
            f"--feature-photo: {photo_height:.2f}rem",
            f"--feature-photo-rise: {photo_rise:.2f}rem",
            f"--feature-badge-x: {value('badge_x')}%",
            f"--feature-badge: {value('badge_size')}px",
            f"--feature-badge-rise: {badge_rise:.1f}px",
        ]
    )
