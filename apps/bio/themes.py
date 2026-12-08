"""The look of a bio page: ready-made templates, fonts, and the CSS they become."""

from __future__ import annotations

from django.utils.safestring import SafeString, mark_safe
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from apps.common.validators import is_valid_hex_color

# Font stacks of the visitor's own device: the public page loads nothing from
# another origin, so it opens at once and needs no consent for a font host.
FONTS = {
    "sans": {
        "label": _("Sans serif"),
        "stack": "system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif",
    },
    "rounded": {
        "label": _("Rounded"),
        "stack": "ui-rounded, 'SF Pro Rounded', 'Hiragino Maru Gothic ProN', Quicksand, Nunito, system-ui, sans-serif",
    },
    "serif": {
        "label": _("Serif"),
        "stack": "ui-serif, 'Iowan Old Style', 'Palatino Linotype', Palatino, Georgia, 'Times New Roman', serif",
    },
    "mono": {
        "label": _("Monospace"),
        "stack": "ui-monospace, 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace",
    },
}

SURFACES = {
    "flat": _("Flat"),
    "soft": _("Soft"),
    "outline": _("Outlined"),
    "hard": _("Hard shadow"),
}

RADII = (0, 8, 16, 28)

# What a template sets and a brand may override, with the check each value passes.
THEME_FIELDS = {
    "button_color": lambda v: bool(v) and is_valid_hex_color(v),
    "page_color": lambda v: bool(v) and is_valid_hex_color(v),
    "radius": lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 40,
    "surface": lambda v: v in SURFACES,
    "font": lambda v: v in FONTS,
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
HEADER_ALIGNMENTS = {"center": _("Centered"), "left": _("Left")}
HEADER_CHOICES = {"photo": HEADER_PHOTOS, "size": HEADER_SIZES, "align": HEADER_ALIGNMENTS}
# ``share`` and ``subscribe`` are the two buttons above the top: the page's share window, and the
# visitor leaving name and e-mail to become a contact, which the brand turns on itself.
HEADER_SWITCHES = ("visible", "show_title", "show_headline", "share", "subscribe")
HEADER_DEFAULTS = {
    "photo": "circle",
    "size": "medium",
    "align": "center",
    **dict.fromkeys(HEADER_SWITCHES, True),
    "subscribe": False,
}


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
    return header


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


def resolve(template_key: str, overrides: dict | None) -> dict:
    """The page's final tokens: the template with the brand's overrides on top."""
    template = TEMPLATES.get(template_key) or TEMPLATES[DEFAULT_TEMPLATE]
    tokens = {key: template[key] for key in THEME_FIELDS}
    tokens.update(clean_theme(overrides))
    tokens["layers"] = template["layers"]
    return tokens


def css_variables(tokens: dict) -> SafeString:
    """The tokens as the CSS declarations ``bio/public.html`` prints in its ``<style>``.

    Marked safe because escaping would break the quoted font names, and safe
    because nothing typed by a person reaches it as text: every value is built
    here or passed ``THEME_FIELDS``' checks (a hex colour, a number, a known key).
    """
    page = tokens["page_color"]
    button = tokens["button_color"]
    page_text = text_on(page)
    surface = tokens["surface"]
    shadow, border = "none", "0 solid transparent"
    if surface == "soft":
        shadow = "0 14px 30px -18px rgba(11,27,52,.55)"
    elif surface == "outline":
        border = f"1px solid color-mix(in srgb, {page_text} 25%, transparent)"
    elif surface == "hard":
        border = f"2px solid {page_text}"
        shadow = f"5px 5px 0 {page_text}"
    background = f"{tokens['layers']}, {page}" if tokens["layers"] else page
    variables = {
        "--bio-page": page,
        "--bio-background": background,
        "--bio-text": page_text,
        "--bio-muted": "#C3CCD9" if is_dark(page) else "#4B5563",
        "--bio-button": button,
        "--bio-button-text": text_on(button),
        "--bio-radius": f"{tokens['radius']}px",
        "--bio-shadow": shadow,
        "--bio-border": border,
        "--bio-font": FONTS[tokens["font"]]["stack"],
    }
    return mark_safe("; ".join(f"{name}: {value}" for name, value in variables.items()))  # noqa: S308
