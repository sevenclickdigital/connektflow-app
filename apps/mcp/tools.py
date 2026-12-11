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
#: and says yes before the call. Sent in the handshake (``transport.INSTRUCTIONS``)
#: and at the end of each writing tool's description, where a client that drops
#: the instructions still shows it.
APPROVAL_RULE = (
    "Never write anything to Connekt Flow without the user's approval. Before calling a tool that "
    "creates, changes, schedules, sends or deletes something, show the user exactly what will be sent "
    "as a table (one row per item, with every field that will be saved), ask whether to send it, and "
    'call the tool only after the user explicitly confirms (e.g. "yes, send it to the server"). '
    "If the user asks for changes, show the new table and ask again."
)

#: Appended to the description of every tool that writes.
_WRITE_NOTE = (
    "Writes to the brand's account: call it only after showing the user, as a table, exactly what "
    "will be sent and getting their explicit approval."
)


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

    def to_mcp_dict(self) -> dict:
        """Wire shape returned by ``tools/list`` per the MCP spec."""
        schema = self.input_schema
        if not self.brandless:
            schema = {
                **schema,
                "properties": {**schema.get("properties", {}), BRAND_ARGUMENT: _BRAND_ARGUMENT_SCHEMA},
            }
        return {
            "name": self.name,
            "description": self.description if self.read_only else f"{self.description}\n\n{_WRITE_NOTE}",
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
    tool = _REGISTRY.get(name)
    return tool is not None and tool.read_only


def _reset_registry_for_tests() -> None:  # pragma: no cover
    """Test-only helper for re-importing handlers without collisions."""
    _REGISTRY.clear()
