"""The requests customers hand to their AI agent (models.AgentPrompt): reading
the blanks of a request's text and what the request builder on the page needs.

A request's text is written by the operator and has blanks the customer fills
in before copying it:

- ``{marca}`` (or ``{brand}``): the brand the request is for;
- ``{redes}`` (or ``{networks}``): the networks ticked among the brand's
  connected ones, or "all connected networks" when none is ticked;
- ``{mes}`` (or ``{month}``): one of the coming twelve months, next month to
  begin with;
- ``[[Label]]``: a line of free text, asked under that label;
- ``[[Label: first | second | third]]``: one of the options, the first to
  begin with (a long list of them is shown as a menu).

The same label written twice is one blank, filled in once.

Every request ends with ``approval_step()``, added here rather than written in
each text, so no request (the operator's included) lets the agent save
anything before the customer has seen it and said yes.
"""

import re
from datetime import date

from django.utils import formats, timezone
from django.utils.translation import gettext as _

from apps.social_accounts.models import SocialAccount

from .models import AgentPrompt

_BLANK = re.compile(r"\{(marca|brand|redes|networks|mes|month)\}|\[\[(.+?)\]\]")
_TEXT, _CHOICE = "text", "choice"
_BUILT_IN = {
    "marca": "brand",
    "brand": "brand",
    "redes": "networks",
    "networks": "networks",
    "mes": "month",
    "month": "month",
}


def parse(body: str) -> dict:
    """Split a request's text at its blanks.

    Returns ``parts``, the text in order as ``{"text": ...}`` and
    ``{"blank": key}`` (``"brand"``, ``"networks"``, ``"month"`` or a field's key), and
    ``fields``, the blanks the operator named, each ``{"key", "label",
    "kind": "text" | "choice", "options"}``.
    """
    parts: list[dict] = []
    fields: dict[str, dict] = {}
    cursor = 0
    for match in _BLANK.finditer(body):
        if match.start() > cursor:
            parts.append({"text": body[cursor : match.start()]})
        cursor = match.end()
        if match.group(1):
            parts.append({"blank": _BUILT_IN[match.group(1)]})
            continue
        label, _sep, choices = match.group(2).partition(":")
        label = " ".join(label.split())
        options = [" ".join(option.split()) for option in choices.split("|")]
        options = [option for option in options if option]
        if not label:
            parts.append({"text": match.group(0)})
            continue
        key = f"field:{label.lower()}"
        known = fields.setdefault(key, {"key": key, "label": label, "kind": _TEXT, "options": []})
        if options and not known["options"]:
            known.update(kind=_CHOICE, options=options)
        parts.append({"blank": key})
    if cursor < len(body):
        parts.append({"text": body[cursor:]})
    return {"parts": parts, "fields": list(fields.values())}


def approval_step() -> str:
    """The closing paragraph of every request: show it all first, save only after a yes."""
    return _(
        "Before saving anything in Connekt Flow (ideas, drafts, schedules, tasks, replies or profile "
        "suggestions), show me everything you are going to send in a table, one row per item, with every "
        "field that will be saved. Then ask me whether you can send it, and only save after I explicitly "
        'confirm, for example "yes, you can send it to the server". If I ask for changes, show me the new '
        "table and ask again. This holds even where this request says to save or schedule."
    )


def published(page: str | None = None):
    """The requests customers see: every one, or those of a page's banner."""
    found = AgentPrompt.objects.filter(is_published=True)
    return found.filter(pages__contains=[page]) if page is not None else found


def connected_networks(workspace) -> list[str]:
    """The names of the networks the brand has an account connected on, each once."""
    accounts = (
        SocialAccount.objects.filter(workspace=workspace, connection_status=SocialAccount.ConnectionStatus.CONNECTED)
        .order_by("platform")
        .only("platform")
    )
    names: list[str] = []
    for account in accounts:
        name = account.get_platform_display()
        if name not in names:
            names.append(name)
    return names


def coming_months(today: date | None = None) -> list[str]:
    """This month and the eleven after it, written out in the reader's language ("March 2027")."""
    today = today or timezone.localdate()
    months = []
    for step in range(12):
        year, month = divmod(today.month - 1 + step, 12)
        months.append(formats.date_format(date(today.year + year, month + 1, 1), "YEAR_MONTH_FORMAT"))
    return months


def builder(prompts, workspaces) -> dict | None:
    """What the request builder reads (static/js/agent-prompts.js), or None
    without a request to offer.

    ``prompts``: the requests to list. ``workspaces``: the brands the person
    may ask for, the first one chosen to begin with; with none, the brand
    blank is left for the person to write.
    """
    listed = [
        {
            "id": prompt.pk,
            "category": prompt.category,
            "title": prompt.title,
            "description": prompt.description,
            **parse(prompt.body),
        }
        for prompt in prompts
    ]
    closing = {"text": f"\n\n{approval_step()}"}
    for item in listed:
        item["parts"].append(closing)
    if not listed:
        return None
    # A category's requests stay together, the categories in the order their first request comes.
    first_seen: dict[str, int] = {}
    for index, item in enumerate(listed):
        first_seen.setdefault(item["category"], index)
    listed.sort(key=lambda item: first_seen[item["category"]])
    return {
        "prompts": listed,
        "brands": [{"name": workspace.name, "networks": connected_networks(workspace)} for workspace in workspaces],
        "months": coming_months(),
        "labels": {
            "all_networks": _("all connected networks"),
            "brand": _("the brand"),
        },
    }
