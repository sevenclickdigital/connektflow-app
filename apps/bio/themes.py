"""The look of a bio page: ready-made templates, fonts, and the CSS they become."""

from __future__ import annotations

import re
import uuid
from urllib.parse import urlsplit

from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from apps.common.validators import is_valid_hex_color

from .blocks import normalize_url

# Font stacks of the visitor's own device: the public page loads nothing from
# another origin, so it opens at once and needs no consent for a font host.
# The families a page may be written in, by kind. "device" ones are whatever the visitor's
# phone already has; the others are files served from ``static/fonts/`` (each with its licence
# next to it), so the page still asks nothing of another origin.
FONT_GROUPS = {
    "device": _("From the device"),
    "sans": _("Straight"),
    "serif": _("With serif"),
    "display": pgettext_lazy("font kind", "Headline"),
    "script": _("Handwritten"),
}
_SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif"
_SERIF = "ui-serif, 'Iowan Old Style', 'Palatino Linotype', Palatino, Georgia, 'Times New Roman', serif"


def _webfont(family: str, group: str, *files: tuple[str, str]) -> dict:
    """A family served by us: its files under ``static/fonts/`` and the weights each one covers."""
    fallback = _SERIF if group == "serif" else "cursive, " + _SANS if group == "script" else _SANS
    return {"label": family, "family": family, "group": group, "stack": f"'{family}', {fallback}", "files": files}


FONTS = {
    "sans": {"label": _("Sans serif"), "group": "device", "stack": _SANS},
    "rounded": {
        "label": _("Rounded"),
        "group": "device",
        "stack": "ui-rounded, 'SF Pro Rounded', 'Hiragino Maru Gothic ProN', Quicksand, Nunito, system-ui, sans-serif",
    },
    "serif": {"label": _("Serif"), "group": "device", "stack": _SERIF},
    "mono": {
        "label": _("Monospace"),
        "group": "device",
        "stack": "ui-monospace, 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace",
    },
    "inter": _webfont("Inter", "sans", ("inter-latin-wght-normal.woff2", "100 900")),
    "poppins": _webfont(
        "Poppins", "sans", ("bio/poppins-latin-400.woff2", "400"), ("bio/poppins-latin-700.woff2", "700")
    ),
    "montserrat": _webfont("Montserrat", "sans", ("bio/montserrat-latin-wght.woff2", "400 700")),
    "open_sans": _webfont("Open Sans", "sans", ("bio/open-sans-latin-wght.woff2", "400 700")),
    "nunito": _webfont("Nunito", "sans", ("bio/nunito-latin-wght.woff2", "400 700")),
    "dm_sans": _webfont("DM Sans", "sans", ("bio/dm-sans-latin-wght.woff2", "400 700")),
    "raleway": _webfont("Raleway", "sans", ("bio/raleway-latin-wght.woff2", "400 700")),
    "playfair": _webfont("Playfair Display", "serif", ("bio/playfair-display-latin-wght.woff2", "400 700")),
    "lora": _webfont("Lora", "serif", ("bio/lora-latin-wght.woff2", "400 700")),
    "merriweather": _webfont("Merriweather", "serif", ("bio/merriweather-latin-wght.woff2", "400 700")),
    "bebas": _webfont("Bebas Neue", "display", ("bio/bebas-neue-latin-400.woff2", "400")),
    "oswald": _webfont("Oswald", "display", ("bio/oswald-latin-wght.woff2", "400 700")),
    "dancing": _webfont("Dancing Script", "script", ("bio/dancing-script-latin-wght.woff2", "400 700")),
    "pacifico": _webfont("Pacifico", "script", ("bio/pacifico-latin-400.woff2", "400")),
    "caveat": _webfont("Caveat", "script", ("bio/caveat-latin-wght.woff2", "400 700")),
    "great_vibes": _webfont("Great Vibes", "script", ("bio/great-vibes-latin-400.woff2", "400")),
}

SURFACES = {
    "flat": _("Flat"),
    "soft": _("Soft"),
    "outline": _("Outlined"),
    "hard": _("Hard shadow"),
}

# How round the corners of buttons and cards may be, in pixels: from square to a pill.
RADIUS_RANGE = (0, 32)

# Distances the brand may set, in pixels: the least, the most, and what a look starts with.
SPACING = {
    # Between one block and the next.
    "gap": (4, 32, 14),
    # Between the page's content and the sides of the screen.
    "side": (8, 40, 16),
    # Above the top of the page.
    "top": (8, 96, 40),
}
# Effects a brand turns on over its look. ``image_blur`` softens the background picture, ``press``
# makes a button give way under the finger, ``motion`` brings the blocks in one after the other.
SWITCHES = ("glass", "motion", "image_blur", "press")
# How the blocks come in when ``motion`` is on.
MOTIONS = {"rise": _("Rise"), "fade": _("Fade in"), "slide": _("Slide from the side"), "zoom": _("Grow")}

# What the page is painted with behind everything. "color" is the look's own background: its
# colour and whatever the look draws over it. The others replace that drawing.
BACKGROUNDS = {
    "color": _("Color"),
    "linear": _("Gradient"),
    "radial": _("Circular gradient"),
    "image": _("Image"),
}
# The angles a gradient may run at, in degrees as CSS reads them (0 is bottom to top).
GRADIENT_ANGLES = (0, 45, 90, 135, 180, 225, 270, 315)
# Ready-made gradients the editor suggests: first colour, second colour.
GRADIENT_PRESETS = (
    ("#0A0A2C", "#7B2FF7"),
    ("#4F6BFF", "#F5A3D7"),
    ("#EC4899", "#3B82F6"),
    ("#2DB5B5", "#8B5CF6"),
    ("#F6C343", "#F0527A"),
)
# Each option's label and the CSS it becomes.
# Where the picture sits, and where a circular gradient starts.
# In the order of a three by three grid, which is how the editor shows them.
BACKGROUND_POSITIONS = {
    "top_left": (_("Top left"), "0% 0%"),
    "top": (_("Top"), "50% 0%"),
    "top_right": (_("Top right"), "100% 0%"),
    "left": (_("Left"), "0% 50%"),
    "center": (_("Center"), "50% 50%"),
    "right": (_("Right"), "100% 50%"),
    "bottom_left": (_("Bottom left"), "0% 100%"),
    "bottom": (_("Bottom"), "50% 100%"),
    "bottom_right": (_("Bottom right"), "100% 100%"),
}
# "custom" is as wide as ``image_size`` says, a share of the screen's width.
IMAGE_FITS = {
    "cover": (pgettext_lazy("background image", "Fill"), "cover no-repeat"),
    "contain": (pgettext_lazy("background image", "Whole"), "contain no-repeat"),
    "repeat": (pgettext_lazy("background image", "Repeat"), "auto repeat"),
    "custom": (pgettext_lazy("background image", "Custom"), "auto no-repeat"),
}
# What a brand sets by hand on the background picture, in per cent: least, most and where it starts.
IMAGE_SLIDERS = {
    # The picture's width against the screen's, when its size is "custom".
    "image_size": (10, 300, 100),
    # How strong the blur is, when ``image_blur`` is on.
    "image_blur_amount": (5, 100, 35),
    # How much of the colour behind the picture is laid over it, so the text reads.
    "image_veil": (0, 90, 0),
}
# The blur, in pixels, at 100 per cent.
STRONGEST_BLUR = 40
BACKGROUND_CHOICES = {
    "background": BACKGROUNDS,
    "gradient_angle": {angle: f"{angle}°" for angle in GRADIENT_ANGLES},
    "background_position": {key: label for key, (label, _css) in BACKGROUND_POSITIONS.items()},
    "image_fit": {key: label for key, (label, _css) in IMAGE_FITS.items()},
}
# What a look leaves to these defaults. The second colour has none: it is drawn from the look's own colours.
BACKGROUND_DEFAULTS = {
    "background": "color",
    "gradient_angle": 135,
    "background_position": "center",
    "image_fit": "cover",
    "page_image": "",
    "motion_style": "rise",
    **{name: start for name, (_least, _most, start) in {**SPACING, **IMAGE_SLIDERS}.items()},
    **dict.fromkeys(SWITCHES, False),
}


# The glass effect's film: a white sheen from one corner to the other, its bright edge, the
# reflection along the top and the shadow under it. A light page needs more white to show at all.
GLASS_DARK = {
    "--bio-glass-top": "rgba(255,255,255,.24)",
    "--bio-glass-bottom": "rgba(255,255,255,.06)",
    "--bio-glass-edge": "rgba(255,255,255,.34)",
    "--bio-glass-shine": "rgba(255,255,255,.42)",
    "--bio-glass-shadow": "rgba(0,0,0,.5)",
}
GLASS_LIGHT = {
    "--bio-glass-top": "rgba(255,255,255,.72)",
    "--bio-glass-bottom": "rgba(255,255,255,.34)",
    "--bio-glass-edge": "rgba(255,255,255,.9)",
    "--bio-glass-shine": "rgba(255,255,255,.95)",
    "--bio-glass-shadow": "rgba(11,27,52,.3)",
}


def _is_hex(value) -> bool:
    return bool(value) and is_valid_hex_color(value)


def _is_uuid(value) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _is_within(least: int, most: int):
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and least <= v <= most


# What a template sets and a brand may override, with the check each value passes.
# ``page_image`` is a gallery file's id; that the brand may show it is checked where it is saved and drawn.
THEME_FIELDS = {
    "button_color": _is_hex,
    "page_color": _is_hex,
    "page_color_2": _is_hex,
    "radius": _is_within(*RADIUS_RANGE),
    "surface": lambda v: v in SURFACES,
    "font": lambda v: v in FONTS,
    "background": lambda v: v in BACKGROUNDS,
    "gradient_angle": lambda v: isinstance(v, int) and not isinstance(v, bool) and v in GRADIENT_ANGLES,
    "background_position": lambda v: v in BACKGROUND_POSITIONS,
    "image_fit": lambda v: v in IMAGE_FITS,
    "page_image": _is_uuid,
    "motion_style": lambda v: v in MOTIONS,
    "title_font": lambda v: v in FONTS,
    **{name: _is_within(least, most) for name, (least, most, _start) in {**SPACING, **IMAGE_SLIDERS}.items()},
    **dict.fromkeys(SWITCHES, lambda v: isinstance(v, bool)),
}


def _template(label, button_color, page_color, radius, surface, font, layers=""):
    return {
        "label": label,
        "button_color": button_color,
        "page_color": page_color,
        "radius": radius,
        "surface": surface,
        "font": font,
        # Extra background layers drawn over the page colour. Written here, never by a user.
        "layers": layers,
    }


TEMPLATES = {
    "classic": _template(_("Classic"), "#2D8CFF", "#F3F6FA", 16, "soft", "sans"),
    "air": _template(_("Air"), "#111827", "#FFFFFF", 28, "flat", "sans"),
    "midnight": _template(_("Midnight"), "#2D8CFF", "#0B1B34", 16, "soft", "sans"),
    "aurora": _template(
        _("Aurora"),
        "#A855F7",
        "#1B1033",
        28,
        "soft",
        "rounded",
        "radial-gradient(60rem 30rem at 0% 0%, rgba(168,85,247,.35), transparent 60%), "
        "radial-gradient(50rem 30rem at 100% 20%, rgba(59,130,246,.28), transparent 60%)",
    ),
    "blocks": _template(_("Blocks"), "#7C3AED", "#C9B6FB", 0, "hard", "sans"),
    "grid": _template(
        _("Grid"),
        "#111827",
        "#E7F49B",
        8,
        "hard",
        "sans",
        "linear-gradient(rgba(17,24,39,.08) 1px, transparent 1px) 0 0 / 28px 28px, "
        "linear-gradient(90deg, rgba(17,24,39,.08) 1px, transparent 1px) 0 0 / 28px 28px",
    ),
    "breeze": _template(
        _("Breeze"),
        "#C2508A",
        "#F6DCE8",
        28,
        "flat",
        "serif",
        "linear-gradient(180deg, rgba(255,255,255,.7), transparent 40%)",
    ),
    "mineral": _template(_("Mineral"), "#B4552F", "#FAF1E7", 16, "outline", "serif"),
    "forest": _template(_("Forest"), "#D7E36A", "#38452A", 16, "soft", "rounded"),
    "neon": _template(
        _("Neon"),
        "#3B82F6",
        "#0A0A0A",
        28,
        "flat",
        "sans",
        "radial-gradient(50rem 26rem at 50% -10%, rgba(59,130,246,.35), transparent 60%)",
    ),
    "coral": _template(_("Coral"), "#FF5A3C", "#FFF3EE", 16, "soft", "rounded"),
    "mono": _template(_("Mono"), "#111111", "#FFFFFF", 0, "outline", "mono"),
    "sunrise": _template(
        _("Sunrise"),
        "#F97316",
        "#FFE8D6",
        28,
        "soft",
        "rounded",
        "radial-gradient(50rem 26rem at 100% 0%, rgba(249,115,22,.25), transparent 60%), "
        "radial-gradient(40rem 26rem at 0% 30%, rgba(236,72,153,.18), transparent 60%)",
    ),
    "boutique": _template(_("Boutique"), "#C9A227", "#2A2118", 8, "outline", "serif"),
}

DEFAULT_TEMPLATE = "classic"


# How the top of the page is drawn: the values of each option, in the order the editor offers them.
HEADER_PHOTOS = {
    "circle": _("Round"),
    "square": pgettext_lazy("picture", "Square"),
    "cover": _("Wide cover"),
    "background": _("Page background"),
    "none": _("No picture"),
}
HEADER_SIZES = {"small": _("Small"), "medium": _("Medium"), "large": _("Large")}
HEADER_ALIGNMENTS = {"left": _("Left"), "center": _("Centered"), "right": _("Right")}
# Where the name and the description go: under the picture, or next to it on the side it leaves free.
HEADER_TEXT_PLACES = {"below": _("Below the picture"), "beside": _("Beside the picture")}
# Who receives what the "Subscribe" window asks: the brand's contacts here, or the form of the tool
# the brand keeps its list in (a mailing service, a CRM).
HEADER_SUBSCRIBE_TARGETS = {"contacts": _("This brand's contacts"), "form": _("Another tool's form")}
# ``align`` is the side the picture stays on; the text has its own, ``text_align``.
HEADER_CHOICES = {
    "photo": HEADER_PHOTOS,
    "size": HEADER_SIZES,
    "align": HEADER_ALIGNMENTS,
    "text_align": HEADER_ALIGNMENTS,
    "text_place": HEADER_TEXT_PLACES,
    "subscribe_to": HEADER_SUBSCRIBE_TARGETS,
}
# ``share`` and ``subscribe`` are the two buttons above the top: the page's share window, and the
# visitor leaving name and e-mail to become a contact, which the brand turns on itself.
# ``ring`` draws a ring in the buttons' colour around a round or square picture.
HEADER_SWITCHES = ("visible", "show_title", "show_headline", "share", "subscribe", "ring")
HEADER_DEFAULTS = {
    "photo": "circle",
    "size": "medium",
    "align": "center",
    "text_place": "below",
    "subscribe_to": "contacts",
    **dict.fromkeys(HEADER_SWITCHES, True),
    "subscribe": False,
    "ring": False,
}

# What the other tool calls the two fields the window asks, until the brand says otherwise.
SUBSCRIBE_FIELDS = {"name_field": "name", "email_field": "email"}
# A field's name as tools write them (EMAIL, mauticform[email], entry.123): no space, quote or tag.
_SUBSCRIBE_FIELD_NAME = re.compile(r"^[^\s<>\"']{1,100}$")
SUBSCRIBE_URL_LIMIT = 500
SUBSCRIBE_VALUE_LIMIT = 300
MAX_SUBSCRIBE_EXTRAS = 10


def clean_subscribe_form(raw) -> dict:
    """The other tool's form as it is stored and drawn: ``url``, ``name_field``, ``email_field`` and ``extra``.

    ``extra`` is what the tool expects besides the two fields (its list, the
    form's id), as ``{"name", "value"}`` pairs sent as they are. The address
    is kept only when it is an ``https`` one without a login in it, since a
    visitor's name and e-mail go there. What does not pass is left empty (the
    address), takes its default (a field's name) or is dropped (a parameter).
    """
    raw = raw if isinstance(raw, dict) else {}
    url = normalize_url(str(raw.get("url") or "")[:SUBSCRIBE_URL_LIMIT])
    parts = urlsplit(url)
    form: dict = {"url": url if parts.scheme.lower() == "https" and "@" not in parts.netloc else ""}
    for key, default in SUBSCRIBE_FIELDS.items():
        name = str(raw.get(key) or "").strip()
        form[key] = name if _SUBSCRIBE_FIELD_NAME.match(name) else default
    extra = []
    for item in raw.get("extra") if isinstance(raw.get("extra"), list) else []:
        name = str(item.get("name") or "").strip() if isinstance(item, dict) else ""
        if _SUBSCRIBE_FIELD_NAME.match(name):
            extra.append({"name": name, "value": str(item.get("value") or "").strip()[:SUBSCRIBE_VALUE_LIMIT]})
    form["extra"] = extra[:MAX_SUBSCRIBE_EXTRAS]
    return form


def clean_header(raw, current=None) -> dict:
    """Every option of the top of the page: ``current`` with the valid values of ``raw`` over it.

    Whatever is missing or unknown takes its default, so what is stored and
    drawn is always whole and only ever holds the values listed above.
    """
    header = dict(HEADER_DEFAULTS)
    for source in (current, raw):
        if not isinstance(source, dict):
            continue
        for key, options in HEADER_CHOICES.items():
            if source.get(key) in options:
                header[key] = source[key]
        for key in HEADER_SWITCHES:
            if isinstance(source.get(key), bool):
                header[key] = source[key]
        if isinstance(source.get("subscribe_form"), dict):
            header["subscribe_form"] = clean_subscribe_form(source["subscribe_form"])
    # A text nobody aligned yet goes with the picture.
    header.setdefault("text_align", header["align"])
    header.setdefault("subscribe_form", clean_subscribe_form(None))
    return header


def outside_form(header: dict) -> dict | None:
    """The other tool's form the "Subscribe" window of a cleaned ``header`` posts to, or None.

    None is the window writing to the brand's contacts, which it keeps doing
    while the other form has no address that passed: who subscribes meanwhile
    is not lost.
    """
    form = header["subscribe_form"]
    return form if header["subscribe"] and header["subscribe_to"] == "form" and form["url"] else None


# What the page says of itself outside: the texts and their limits, and the gallery files it shows
# (the icon of the browser's tab, the picture of a shared link).
SEO_TEXTS = {"title": 70, "description": 160}
SEO_PICTURES = ("favicon", "image")
# The brand's own Google Analytics, as the measurement id of a GA4 web stream. The page's script
# hands it to Google's tag, so nothing but such an id is kept.
ANALYTICS_ID = re.compile(r"^G-[A-Z0-9]{6,20}$")


def clean_seo(raw, current=None) -> dict:
    """``current`` with the valid values of ``raw`` over it; what is empty is left out.

    That a picture is one the brand may show is checked where it is saved and drawn.
    """
    seo: dict = {}
    for source in (current, raw):
        if not isinstance(source, dict):
            continue
        for key, limit in SEO_TEXTS.items():
            if isinstance(source.get(key), str):
                seo[key] = source[key].strip()[:limit]
        for key in SEO_PICTURES:
            if key in source:
                seo[key] = source[key] if _is_uuid(source[key]) else ""
        if isinstance(source.get("analytics"), str):
            typed = source["analytics"].strip().upper()
            seo["analytics"] = typed if ANALYTICS_ID.match(typed) else ""
    return {key: value for key, value in seo.items() if value}


def clean_theme(raw) -> dict:
    """Only the known theme fields whose value passes its check."""
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for key, valid in THEME_FIELDS.items():
        value = raw.get(key)
        if value is not None and valid(value):
            cleaned[key] = value.upper() if isinstance(value, str) and value.startswith("#") else value
    return cleaned


def is_dark(color: str) -> bool:
    red, green, blue = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.299 * red + 0.587 * green + 0.114 * blue < 140


def text_on(color: str) -> str:
    """A text colour that reads on ``color``."""
    return "#FFFFFF" if is_dark(color) else "#0B1B34"


def mix(first: str, second: str, share: float = 0.5) -> str:
    """The colour ``share`` of the way from ``first`` to ``second``."""
    channels = (round(int(first[i : i + 2], 16) * (1 - share) + int(second[i : i + 2], 16) * share) for i in (1, 3, 5))
    return "#" + "".join(f"{channel:02X}" for channel in channels)


def resolve(template_key: str, overrides: dict | None) -> dict:
    """The page's final tokens: the template with the brand's overrides on top."""
    template = TEMPLATES.get(template_key) or TEMPLATES[DEFAULT_TEMPLATE]
    tokens = {**BACKGROUND_DEFAULTS, **{key: template[key] for key in THEME_FIELDS if key in template}}
    tokens.update(clean_theme(overrides))
    # A gradient nobody chose the end of yet goes from the page's colour towards the buttons'.
    tokens.setdefault("page_color_2", mix(tokens["page_color"], tokens["button_color"], 0.45))
    # The name is written in the text's font until it is given one of its own.
    tokens.setdefault("title_font", tokens["font"])
    tokens["layers"] = template["layers"]
    return tokens


def font_faces(tokens: dict) -> list[dict]:
    """The font files the page has to load: those of the families in use, none for device fonts."""
    keys = dict.fromkeys((tokens["title_font"], tokens["font"]))
    return [
        {"family": FONTS[key]["family"], "path": f"fonts/{path}", "weight": weight}
        for key in keys
        for path, weight in FONTS[key].get("files", ())
    ]


def _background(tokens: dict, image_url: str) -> str:
    """The CSS ``background`` of the page."""
    page, kind = tokens["page_color"], tokens["background"]
    position = BACKGROUND_POSITIONS[tokens["background_position"]][1]
    if kind == "linear":
        return f"linear-gradient({tokens['gradient_angle']}deg, {page}, {tokens['page_color_2']})"
    if kind == "radial":
        return f"radial-gradient(circle at {position}, {page}, {tokens['page_color_2']})"
    if kind == "image":
        # The colour stays under the picture: it is what a transparent one lets through.
        size, repeat = IMAGE_FITS[tokens["image_fit"]][1].split()
        if tokens["image_fit"] == "custom":
            size = f"{tokens['image_size']}% auto"
        if not image_url:
            return page
        veil = f"color-mix(in srgb, {page} {tokens['image_veil']}%, transparent)"
        over = f"linear-gradient({veil}, {veil}), " if tokens["image_veil"] else ""
        return f'{over}url("{image_url}") {position} / {size} {repeat}, {page}'
    return f"{tokens['layers']}, {page}" if tokens["layers"] else page


def css_variables(tokens: dict, image_url: str = "") -> SafeString:
    """The tokens as the CSS declarations ``bio/public.html`` prints in its ``<style>``.

    Marked safe because escaping would break the quoted font names, and safe
    because nothing typed by a person reaches it as text: every value is built
    here or passed ``THEME_FIELDS``' checks (a hex colour, a number, a known key).
    ``image_url`` is the address of the background picture, which the caller
    only hands over when it cannot leave the quoted ``url()`` it is written in.
    """
    page = tokens["page_color"]
    button = tokens["button_color"]
    # Over a gradient the text is read against the middle of it.
    seen = mix(page, tokens["page_color_2"]) if tokens["background"] in ("linear", "radial") else page
    page_text = text_on(seen)
    surface = tokens["surface"]
    shadow, border = "none", "0 solid transparent"
    if surface == "soft":
        shadow = "0 14px 30px -18px rgba(11,27,52,.55)"
    elif surface == "outline":
        border = f"1px solid color-mix(in srgb, {page_text} 25%, transparent)"
    elif surface == "hard":
        border = f"2px solid {page_text}"
        shadow = f"5px 5px 0 {page_text}"
    variables = {
        "--bio-page": seen,
        "--bio-background": _background(tokens, image_url),
        "--bio-text": page_text,
        "--bio-muted": "#C3CCD9" if is_dark(seen) else "#4B5563",
        **(GLASS_DARK if is_dark(seen) else GLASS_LIGHT),
        "--bio-button": button,
        "--bio-button-text": text_on(button),
        "--bio-radius": f"{tokens['radius']}px",
        "--bio-shadow": shadow,
        "--bio-border": border,
        "--bio-font": FONTS[tokens["font"]]["stack"],
        "--bio-title-font": FONTS[tokens["title_font"]]["stack"],
        "--bio-gap": f"{tokens['gap']}px",
        "--bio-side": f"{tokens['side']}px",
        "--bio-top": f"{tokens['top']}px",
        "--bio-image-blur": f"{tokens['image_blur_amount'] * STRONGEST_BLUR / 100:g}px",
    }
    return mark_safe("; ".join(f"{name}: {value}" for name, value in variables.items()))  # noqa: S308
