"""MCP tool registry.

Each ``Tool`` bundles the protocol metadata a client needs to discover
and invoke the tool (name, description, JSON-schema'd input) with the
server-side handler that actually does the work. Handlers receive a
context dict containing the authenticated ``api_key``, the resolved
``workspace``, and the membership shim so they can re-check
permissions exactly the way REST routes do.

Tools are registered at import time from ``apps.mcp.handlers``; the
app's ``ready()`` hook forces that import so the catalog is always
complete by the time the transport starts serving.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from apps.mcp import confirmation
from apps.mcp.confirmation import CONFIRMATION_ARGUMENT

#: The argument every tool that works inside a brand takes besides its own.
#: The transport reads it, picks the brand and hands the handler a context
#: already narrowed to it (``apps.mcp.transport._brand_context``), so no
#: handler declares or reads it.
BRAND_ARGUMENT = "brand_id"

_BRAND_ARGUMENT_SCHEMA = {
    "type": "string",
    "format": "uuid",
    "description": (
        "The brand to work on, an id from list_brands. Required when the connection reaches "
        "more than one brand; with a single brand it may be left out."
    ),
}


#: How an agent treats every tool that writes: the user sees what will be sent
#: and says yes before the call. It is an instruction to the agent, sent in the
#: handshake (``transport.instructions``): the call itself saves, and nothing
#: in the server holds it back.
APPROVAL_RULE = (
    "Never write anything to Connekt Flow without the user's approval. Before calling a tool that "
    "creates, changes, schedules, sends or deletes something, show the user exactly what will be sent "
    "as a table (one row per item, with every field that will be saved), ask whether to send it, and "
    'call the tool only after the user explicitly confirms (e.g. "yes, send it to the server"). '
    "If the user asks for changes, show the new table and ask again. Never confirm on the user's behalf."
)

#: Appended to the description of every tool that writes, where a client that
#: drops the instructions still shows it.
_WRITE_NOTE = (
    "Writes to the brand's account, on the call itself: call it only after showing the user, as a table, "
    "exactly what will be sent and getting their explicit yes."
)

#: The rule and the note while the server holds the yes itself
#: (``confirmation.enforced``): a writing call without the user's confirmation
#: saves nothing and returns the table to show.
_HELD_APPROVAL_RULE = (
    "Never write anything to Connekt Flow without the user's approval. Every tool that creates, changes, "
    "schedules, sends or deletes something runs in two calls: the first, without confirmation_token, "
    "saves nothing and returns a table of exactly what would be saved and a confirmation_token. Show "
    "that table to the user, ask whether to send it, and call the tool again with the same arguments "
    'plus confirmation_token only after the user explicitly confirms (e.g. "yes, send it to the server"); '
    "what the table showed is what gets saved. If the user asks for changes, call it again without the "
    "token to get a new table. Never confirm on the user's behalf."
)

_HELD_WRITE_NOTE = (
    "Writes to the brand's account, in two calls: without confirmation_token it saves nothing and "
    "returns the table to show the user and the token; call again with the same arguments and the token "
    "only after the user's explicit yes."
)


def approval_rule() -> str:
    """The rule as the server applies it now."""
    return _HELD_APPROVAL_RULE if confirmation.enforced() else APPROVAL_RULE


_CONFIRMATION_SCHEMA = {
    "type": "string",
    "description": (
        "Leave it out on the first call, which returns the preview and this token. Send it back, with "
        "exactly the same arguments, only after the user approved the preview."
    ),
}


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict, Any], dict]
    # Read-only calls are counted but get no audit-log row (see
    # ``apps.api.middleware._keeps_audit_row``). Defaults to False so a new
    # tool keeps its audit trail until someone decides it doesn't need one.
    read_only: bool = False
    # True for a tool that works across the caller's brands rather than
    # inside one: it takes no ``brand_id`` and gets the caller's own context.
    brandless: bool = False
    # False for a writing tool that only completes what the user approved in
    # another call, so it runs without a table of its own: finalize_media_upload
    # registers the file whose upload request_media_upload showed.
    confirms: bool = True
    # Run with the call's arguments and context before anything is saved: on
    # every entry of a batch before any of them runs, and on the call that
    # brings the table while the server holds the yes. It refuses what cannot
    # go through, so a batch is not saved in part and nobody approves a request
    # that could not be saved, and returns the fields the server would fill in
    # for the ones left out (a default column, the usual priority), as the
    # arguments that would say them: the table shows them and the token keeps
    # them. The handler checks and fills the same when it runs.
    check: Callable[[dict, Any], dict | None] | None = None

    @property
    def asks_first(self) -> bool:
        """Whether the user approves a call of it first, as a table of its own: the agent's to
        show, or the server's while it holds the yes (``apps.mcp.confirmation``)."""
        return not self.read_only and self.confirms

    def to_mcp_dict(self) -> dict:
        """Wire shape returned by ``tools/list`` per the MCP spec."""
        schema = self.input_schema
        held = confirmation.enforced()
        extra = {} if self.brandless else {BRAND_ARGUMENT: _BRAND_ARGUMENT_SCHEMA}
        if self.asks_first and held:
            extra[CONFIRMATION_ARGUMENT] = _CONFIRMATION_SCHEMA
        if extra:
            schema = {**schema, "properties": {**schema.get("properties", {}), **extra}}
        note = _HELD_WRITE_NOTE if held else _WRITE_NOTE
        return {
            "name": self.name,
            "description": f"{self.description}\n\n{note}" if self.asks_first else self.description,
            "inputSchema": schema,
            "annotations": {"readOnlyHint": self.read_only},
        }


_REGISTRY: dict[str, Tool] = {}


def register_tool(tool: Tool) -> None:
    if tool.name in _REGISTRY:
        raise ValueError(f"Duplicate MCP tool registered: {tool.name}")
    _REGISTRY[tool.name] = tool


def all_tools() -> list[Tool]:
    """Sorted catalog — sort is stable so ``tools/list`` is deterministic."""
    return sorted(_REGISTRY.values(), key=lambda t: t.name)


def get_tool(name: str) -> Tool | None:
    return _REGISTRY.get(name)


def is_read_only_tool(name: str) -> bool:
    """Whether a call counted under ``name`` only reads: an action's own flag; an area tool's own
    answers always read (``areas.audit_name`` counts them as ``<tool>:overview`` and ``<tool>:help``,
    and no action has a colon in its name)."""
    if ":" in name:
        return True
    tool = _REGISTRY.get(name)
    return tool is not None and tool.read_only


def _reset_registry_for_tests() -> None:  # pragma: no cover
    """Test-only helper for re-importing handlers without collisions."""
    _REGISTRY.clear()
