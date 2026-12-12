"""The user's yes before an MCP tool writes anything, held by the server.

Off unless ``settings.MCP_CONFIRM_WRITES`` (``enforced``). Without it the yes
is an instruction to the agent alone (``apps.mcp.tools.APPROVAL_RULE``): the
agent shows the table itself and a write is one call. That is the default
because the step costs a second call for every write, with the agent writing
the arguments out again, which makes a simple request slow; what it buys is
that an agent which skips the instruction still saves nothing.

With it on, a tool that writes (``Tool.read_only`` False) runs in two calls. The first,
without ``confirmation_token``, saves nothing: it returns a table of exactly
what would be saved and a token. The agent shows the table to the user and,
after an explicit yes, calls again with the token, which is when the tool
runs. What a tool can refuse without the user (``Tool.check``) is
refused on the first call, in place of the table, and what the server would
fill in for a field left out (a default column) joins the arguments there, so
the table shows it and the token keeps it. A tool that only completes what
another call had approved (``Tool.confirms`` False) runs at once.

The table shows an id as ``name (id)`` when the brand can name it
(``apps.mcp.names``): the user approves a column or a file by its name.

The token carries the arguments the table showed, signed
(``django.core.signing``) with the tool, the brand and the connection, and
lasts ``TOKEN_MINUTES``. The confirmed call runs with those arguments, not with
the ones sent beside the token: an agent rarely writes a long text back
byte for byte, and what is saved has to be what the user saw. Another tool,
brand or connection, or an expired token, only brings a new preview of what
was sent. Nothing is stored for a single call.

Several runs of one action go as a batch (the writing tool of an area takes
them in ``batch``, ``apps.mcp.areas``): one call brings one table for all of
them, with what every entry has in common shown once and then a row per entry,
and one token. Carried in the token, a batch would be thousands of characters
for the agent to write back without a slip, so its entries are kept in a
``PendingBatch`` and the token is that row's id; the confirming call sends the
token alone. A batch runs once: its token coming back answers with what that
run saved.

The tests of each tool call it once, with the step off;
``tests/test_transport.TestConfirmation`` turns it on to cover it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core import signing
from django.utils import timezone

from apps.mcp.models import PendingBatch
from apps.mcp.protocol import text_result

#: The argument that carries the token back on the second call.
CONFIRMATION_ARGUMENT = "confirmation_token"
#: The argument of an area's writing tool that lists the runs of a batch.
BATCH_ARGUMENT = "batch"
#: How many runs of an action one batch takes.
BATCH_LIMIT = 100
TOKEN_MINUTES = 30
_SALT = "apps.mcp.confirmation"


def enforced() -> bool:
    """Whether the server holds a writing call until the user's yes. Read on every call: what the
    agent is told (``tools.approval_rule``, the tools' descriptions) follows it."""
    return bool(settings.MCP_CONFIRM_WRITES)


def _scope(tool_name: str, caller: Any, context: dict[str, Any]) -> dict[str, str]:
    """What a token is bound to besides its arguments. An OAuth caller has an ``id`` and no ``pk``."""
    workspace = context.get("workspace")
    caller_id = getattr(caller, "pk", None) or getattr(caller, "id", "")
    return {"tool": tool_name, "caller": str(caller_id), "brand": str(getattr(workspace, "id", ""))}


def token_for(tool_name: str, caller: Any, context: dict[str, Any], arguments: dict) -> str:
    return signing.dumps({**_scope(tool_name, caller, context), "arguments": arguments}, salt=_SALT, compress=True)


def approved_arguments(token: Any, tool_name: str, caller: Any, context: dict[str, Any]) -> dict | None:
    """The arguments the user approved, when ``token`` came from this tool's preview for this brand and
    connection less than ``TOKEN_MINUTES`` ago; None otherwise."""
    if not isinstance(token, str) or not token:
        return None
    try:
        signed = signing.loads(token, salt=_SALT, max_age=TOKEN_MINUTES * 60)
    except signing.BadSignature:
        return None
    if not isinstance(signed, dict) or not isinstance(signed.get("arguments"), dict):
        return None
    if {key: signed.get(key) for key in ("tool", "caller", "brand")} != _scope(tool_name, caller, context):
        return None
    return signed["arguments"]


def _cell(value: Any, names: dict[str, str]) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, str) and (known := names.get(value.lower())):
        text = f"{known} ({value})"
    return text.replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>") or "(empty)"


def _rows(value: Any, name: str, names: dict[str, str]) -> list[tuple[str, str]]:
    """One row per field to be saved: nested objects and lists of objects are spread as ``name.key`` / ``name[1].key``.

    ``names`` is ``{id: name}``: an id in it is shown with its name.
    """
    if isinstance(value, dict):
        rows = []
        for key, item in value.items():
            rows += _rows(item, f"{name}.{key}" if name else str(key), names)
        return rows or [(name, "(empty)")]
    if isinstance(value, list) and any(isinstance(item, dict) for item in value):
        rows = []
        for number, item in enumerate(value, start=1):
            rows += _rows(item, f"{name}[{number}]", names)
        return rows
    if isinstance(value, list):
        return [(name, "; ".join(_cell(item, names) for item in value) or "(empty)")]
    return [(name, _cell(value, names))]


def _table(head: tuple[str, ...], rows: Iterable[tuple[str, ...]]) -> str:
    return "\n".join(f"| {' | '.join(line)} |" for line in (head, ("---",) * len(head), *rows))


def _brand_rows(context: dict[str, Any]) -> list[tuple[str, str]]:
    workspace = context.get("workspace")
    return [("brand", _cell(getattr(workspace, "name", ""), {}))] if workspace is not None else []


def _opening(expired: bool) -> str:
    said = "The confirmation_token given has expired or is not from this tool's preview. " if expired else ""
    return f"{said}Nothing was saved."


def preview(
    tool_name: str,
    caller: Any,
    context: dict[str, Any],
    arguments: dict,
    *,
    expired: bool = False,
    call: str | None = None,
    names: dict[str, str] | None = None,
) -> dict:
    """The answer to a writing call that is not confirmed yet: what would be saved, and the token to confirm it.

    ``call`` is how the agent made the call (an area with its action), when not by the action's own name.
    ``names`` is the name of each id in ``arguments`` the brand can name (``apps.mcp.names.names_in``).
    """
    again = call or tool_name
    message = (
        f"{_opening(expired)} Show the user this table (translate the field names to their language, keep every "
        "row), ask whether to send it, and wait. Only after the user explicitly confirms "
        f'(e.g. "yes, send it to the server"), call {again} again with the same arguments plus '
        f"{CONFIRMATION_ARGUMENT}: what the table shows is what gets saved. If the user asks for changes, call "
        f"{again} with the new arguments and no token to get a new table."
    )
    payload = {
        "status": "awaiting_confirmation",
        "saved": False,
        "message": message,
        "preview_table": _table(("Field", "Value"), [*_brand_rows(context), *_rows(arguments, "", names or {})]),
        CONFIRMATION_ARGUMENT: token_for(tool_name, caller, context, arguments),
        "expires_in_minutes": TOKEN_MINUTES,
    }
    return text_result(payload)


def _batch_tables(entries: list[dict], context: dict[str, Any], names: dict[str, str]) -> str:
    """What a batch would save, as two tables: the fields every entry has with the same value, once,
    then a row per entry with the fields that differ."""
    flat = [{field: value for field, value in _rows(entry, "", names) if field} for entry in entries]
    fields = list(dict.fromkeys(field for row in flat for field in row))
    same = [
        field
        for field in fields
        if len(flat) > 1 and all(field in row and row[field] == flat[0].get(field) for row in flat)
    ]
    differ = [field for field in fields if field not in same]
    shared = _table(
        ("Field", "Value"),
        [*_brand_rows(context), ("entries", str(len(flat))), *((field, flat[0][field]) for field in same)],
    )
    each = _table(
        ("#", *differ),
        [(str(number), *(row.get(field, "") for field in differ)) for number, row in enumerate(flat, start=1)],
    )
    return f"{shared}\n\n{each}"


def preview_batch(
    tool_name: str,
    caller: Any,
    context: dict[str, Any],
    entries: list[dict],
    *,
    expired: bool = False,
    call: str | None = None,
    names: dict[str, str] | None = None,
) -> dict:
    """The answer to a batch that is not confirmed yet: its entries kept in a ``PendingBatch``, the
    tables of what they would save, and the row's id as the token that confirms them all.

    ``entries`` are the arguments of each run; ``call`` and ``names`` are as in ``preview``.
    """
    again = call or tool_name
    now = timezone.now()
    # Nothing else clears this table: a batch nobody confirmed leaves when the next one is asked for.
    PendingBatch.objects.filter(expires_at__lt=now).delete()
    pending = PendingBatch.objects.create(
        workspace=context["workspace"],
        tool=tool_name,
        caller=_scope(tool_name, caller, context)["caller"],
        entries=entries,
        expires_at=now + timedelta(minutes=TOKEN_MINUTES),
    )
    message = (
        f"{_opening(expired)} Show the user both tables (translate the field names to their language, keep "
        f"every row): the first holds what is the same in all {len(entries)} entries, the second has a row per "
        "entry with what differs. Ask whether to send them, and wait. Only after the user explicitly confirms "
        f'(e.g. "yes, send it to the server"), call {again} again with {CONFIRMATION_ARGUMENT} alone, without '
        f"arguments or {BATCH_ARGUMENT}: the server kept the entries, and what the tables show is what gets "
        "saved. If the user asks for changes, send the batch again with no token to get new tables."
    )
    payload = {
        "status": "awaiting_confirmation",
        "saved": False,
        "entries": len(entries),
        "message": message,
        "preview_table": _batch_tables(entries, context, names or {}),
        CONFIRMATION_ARGUMENT: str(pending.id),
        "expires_in_minutes": TOKEN_MINUTES,
    }
    return text_result(payload)


def _batch_id(token: Any) -> uuid.UUID | None:
    """The row a batch's token names. A single call's token is signed text, never an id."""
    if not isinstance(token, str) or len(token) != 36:
        return None
    try:
        return uuid.UUID(token)
    except ValueError:
        return None


def is_batch_token(token: Any) -> bool:
    return _batch_id(token) is not None


def approved_batch(token: Any, tool_name: str, caller: Any, context: dict[str, Any]) -> PendingBatch | None:
    """The batch the user approved, when ``token`` came from this tool's preview for this brand and
    connection less than ``TOKEN_MINUTES`` ago; None otherwise."""
    batch_id = _batch_id(token)
    workspace = context.get("workspace")
    if batch_id is None or workspace is None:
        return None
    return (
        PendingBatch.objects.for_workspace(workspace.id)
        .filter(
            id=batch_id,
            tool=tool_name,
            caller=_scope(tool_name, caller, context)["caller"],
            expires_at__gt=timezone.now(),
        )
        .first()
    )


def claim_batch(batch: PendingBatch) -> bool:
    """Take ``batch`` to run it. False when a call already did: a batch runs once, however often its
    token comes back."""
    return bool(PendingBatch.objects.filter(id=batch.id, claimed_at__isnull=True).update(claimed_at=timezone.now()))


def keep_results(batch: PendingBatch, results: list[dict]) -> None:
    """Keep what each entry of ``batch`` answered, for a call that brings its token again."""
    PendingBatch.objects.filter(id=batch.id).update(results=results)
