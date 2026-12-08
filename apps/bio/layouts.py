"""Ready-made sets of blocks, so a page does not start empty.

Each one names the blocks to add, in order, with the texts they start with.
The texts are written in the language of whoever applies the layout.
"""

from typing import Any

from django.utils.translation import gettext_lazy as _

LAYOUTS: dict[str, dict[str, Any]] = {
    "store": {
        "label": _("Store / local business"),
        "description": _("Order by WhatsApp, a promotion, your catalog and how to get there."),
        "blocks": [
            ("whatsapp", {"label": _("Order on WhatsApp")}),
            ("image", {}),
            ("link", {"label": _("See the catalog")}),
            ("link", {"label": _("Promotions")}),
            ("map", {}),
            ("social", {}),
        ],
    },
    "musician": {
        "label": _("Musician / band"),
        "description": _("Your music and your latest video, then shows and the store."),
        "blocks": [
            ("music", {}),
            ("video", {}),
            ("link", {"label": _("Tour dates")}),
            ("link", {"label": _("Store")}),
            ("social", {}),
        ],
    },
    "creator": {
        "label": _("Content creator"),
        "description": _("A featured video, partnerships and what you published last."),
        "blocks": [
            ("video", {}),
            ("link", {"label": _("Partnerships")}),
            ("link", {"label": _("Media kit")}),
            ("posts", {"title": _("Latest posts")}),
            ("social", {}),
        ],
    },
    "services": {
        "label": _("Service provider"),
        "description": _("Who you are, a quote by WhatsApp, your portfolio and the usual questions."),
        "blocks": [
            ("text", {}),
            ("whatsapp", {"label": _("Ask for a quote")}),
            ("link", {"label": _("Portfolio")}),
            ("faq", {}),
            ("form", {}),
        ],
    },
    "launch": {
        "label": _("Launch"),
        "description": _("A banner, the time left, one main button and a video."),
        "blocks": [
            ("image", {}),
            ("countdown", {"title": _("It starts in")}),
            ("link", {"label": _("I want to join")}),
            ("video", {}),
        ],
    },
}
