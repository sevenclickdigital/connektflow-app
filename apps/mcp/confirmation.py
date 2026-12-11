"""The user's yes before an MCP tool writes anything.

A tool that writes (``Tool.read_only`` False) runs in two calls. The first,
without ``confirmation_token``, saves nothing: it returns a table of exactly
what would be saved and a token. The agent shows the table to the user and,
after an explicit yes, calls again with the same arguments and the token,
which is when the tool runs. An instruction alone does not hold: agents
save straight away when nothing stops them.

The token is signed (``django.core.signing``) over the tool, the brand, the
connection and the arguments, and lasts ``TOKEN_MINUTES``. Different
arguments, another brand or another connection need a new preview. Nothing is
stored: an expired or mismatched token only brings a new preview.

``settings.MCP_CONFIRM_WRITES`` turns the step off (the test settings do, so the
tests of each tool call it once; ``tests/test_transport.TestConfirmation`` covers the step).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from django.core import signing

#: The argument that carries the token back on the second call.
CONFIRMATION_ARGUMENT = "confirmation_token"
TOKEN_MINUTES = 30
_SALT = "apps.mcp.confirmation"


def _digest(tool_name: str, caller: Any, context: dict[str, Any], arguments: dict) -> str:
    workspace = context.get("workspace")
    payload = {
        "tool": tool_name,
        "caller": str(getattr(caller, "pk", "")),
        "brand": str(getattr(workspace, "id", "")),
        "arguments": arguments,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def token_for(tool_name: str, caller: Any, context: dict[str, Any], arguments: dict) -> str:
    return signing.dumps(_digest(tool_name, caller, context, arguments), salt=_SALT)


def is_confirmed(token: Any, tool_name: str, caller: Any, context: dict[str, Any], arguments: dict) -> bool:
    """Whether ``token`` came from the preview of exactly this call, less than ``TOKEN_MINUTES`` ago."""
    if not isinstance(token, str) or not token:
        return False
    try:
        signed = signing.loads(token, salt=_SALT, max_age=TOKEN_MINUTES * 60)
    except signing.BadSignature:
        return False
    return signed == _digest(tool_name, caller, context, arguments)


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
        "The confirmation_token given does not match these arguments or has expired. " if expired else ""
    ) + "Nothing was saved."
    message = (
        f"{opening} Show the user this table (translate the field names to their language, keep every row), "
        "ask whether to send it, and wait. Only after the user explicitly confirms "
        f'(e.g. "yes, send it to the server"), call {tool_name} again with exactly the same arguments plus '
        f"{CONFIRMATION_ARGUMENT}. If the user asks for changes, call {tool_name} with the new arguments and no "
        "token to get a new table."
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
