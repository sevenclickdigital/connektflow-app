"""The user's yes before an MCP tool writes anything.

A tool that writes (``Tool.read_only`` False) runs in two calls. The first,
without ``confirmation_token``, saves nothing: it returns a table of exactly
what would be saved and a token. The agent shows the table to the user and,
after an explicit yes, calls again with the token, which is when the tool
runs. An instruction alone does not hold: agents save straight away when
nothing stops them.

The token carries the arguments the table showed, signed
(``django.core.signing``) with the tool, the brand and the connection, and
lasts ``TOKEN_MINUTES``. The confirmed call runs with those arguments, not with
the ones sent beside the token: an agent rarely writes a long text back
byte for byte, and what is saved has to be what the user saw. Another tool,
brand or connection, or an expired token, only brings a new preview of what
was sent. Nothing is stored.

``settings.MCP_CONFIRM_WRITES`` turns the step off (the test settings do, so the
tests of each tool call it once; ``tests/test_transport.TestConfirmation`` covers the step).
"""

from __future__ import annotations

import json
from typing import Any

from django.core import signing

#: The argument that carries the token back on the second call.
CONFIRMATION_ARGUMENT = "confirmation_token"
TOKEN_MINUTES = 30
_SALT = "apps.mcp.confirmation"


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


def _cell(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text.replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>") or "(empty)"


def _rows(value: Any, name: str) -> list[tuple[str, str]]:
    """One row per field to be saved: nested objects and lists of objects are spread as ``name.key`` / ``name[1].key``."""
    if isinstance(value, dict):
        rows = []
        for key, item in value.items():
            rows += _rows(item, f"{name}.{key}" if name else str(key))
        return rows or [(name, "(empty)")]
    if isinstance(value, list) and any(isinstance(item, dict) for item in value):
        rows = []
        for number, item in enumerate(value, start=1):
            rows += _rows(item, f"{name}[{number}]")
        return rows
    if isinstance(value, list):
        return [(name, "; ".join(_cell(item) for item in value) or "(empty)")]
    return [(name, _cell(value))]


def preview(tool_name: str, caller: Any, context: dict[str, Any], arguments: dict, *, expired: bool = False) -> dict:
    """The answer to a writing call that is not confirmed yet: what would be saved, and the token to confirm it."""
    workspace = context.get("workspace")
    rows = [("brand", _cell(getattr(workspace, "name", "")))] if workspace is not None else []
    rows += _rows(arguments, "")
    table = "\n".join(["| Field | Value |", "| --- | --- |", *(f"| {field} | {value} |" for field, value in rows)])
    opening = (
        "The confirmation_token given has expired or is not from this tool's preview. " if expired else ""
    ) + "Nothing was saved."
    message = (
        f"{opening} Show the user this table (translate the field names to their language, keep every row), "
        "ask whether to send it, and wait. Only after the user explicitly confirms "
        f'(e.g. "yes, send it to the server"), call {tool_name} again with the same arguments plus '
        f"{CONFIRMATION_ARGUMENT}: what the table shows is what gets saved. If the user asks for changes, call "
        f"{tool_name} with the new arguments and no token to get a new table."
    )
    payload = {
        "status": "awaiting_confirmation",
        "saved": False,
        "message": message,
        "preview_table": table,
        CONFIRMATION_ARGUMENT: token_for(tool_name, caller, context, arguments),
        "expires_in_minutes": TOKEN_MINUTES,
    }
    return {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}], "isError": False}
