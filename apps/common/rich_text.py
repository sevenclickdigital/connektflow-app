"""Markdown written for a page of the product, rendered to safe HTML.

For texts shown on screen (the help centre's tutorials and answers, a task's
description and briefing) and for the blog's articles, which the public site
shows. E-mail has its own renderer, ``apps.email_center.markdown_mail``, which inlines the
mail's styles. Whatever the Markdown holds, the result keeps only the tags
below (raw HTML, scripts and event attributes are dropped by nh3), and links
open in a new tab without handing over the page.

Style the result with the ``rich-text`` class (theme styles.css).
"""

from __future__ import annotations

import markdown  # type: ignore[import-untyped]
import nh3
from django.utils.safestring import SafeString, mark_safe

ALLOWED_TAGS = {
    "p",
    "br",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "strong",
    "em",
    "ul",
    "ol",
    "li",
    "a",
    "code",
    "pre",
    "blockquote",
    "hr",
    "table",
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
}


def render_markdown(source: str, *, line_breaks: bool = False, images: bool = False) -> SafeString:
    """``source`` as sanitised HTML; an empty text gives an empty string.

    ``line_breaks`` keeps every line of the text on its own line, for text people
    type or paste without Markdown in mind (a paragraph otherwise joins its lines).
    ``images`` keeps the pictures of the text (``![alt](address)``), which are
    otherwise dropped.
    """
    if not (source or "").strip():
        return mark_safe("")
    extensions = ["extra", "sane_lists"] + (["nl2br"] if line_breaks else [])
    html = markdown.markdown(source, extensions=extensions)
    attributes = {"a": {"href", "title"}}
    forced = {"a": {"target": "_blank"}}
    if images:
        attributes["img"] = {"src", "alt", "title"}
        forced["img"] = {"loading": "lazy"}
    cleaned = nh3.clean(
        html,
        tags=ALLOWED_TAGS | {"img"} if images else ALLOWED_TAGS,
        attributes=attributes,
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer",
        set_tag_attribute_values=forced,
    )
    return mark_safe(cleaned)  # noqa: S308 - cleaned by nh3 to the tags above
