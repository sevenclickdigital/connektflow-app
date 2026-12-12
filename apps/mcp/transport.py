"""Streamable HTTP MCP transport, mounted at ``/api/v1/mcp`` by ``apps/api/api.py``,
which also answers it at ``/mcp``.

Auth piggy-backs on the same ``ApiKeyAuth`` the REST surface uses, so
every MCP request carries a ``Authorization: Bearer bb_studio_...``
header — one credential surface, one audit trail, one revocation path.

For v1 we only implement the POST direction (client → server requests
and notifications). The spec's GET-with-SSE direction (server →
client) is unused because none of our tools need to stream progress
or send unsolicited messages.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from django.http import HttpRequest, HttpResponse, JsonResponse
from ninja import Router
from ninja.errors import HttpError

from apps.api.auth import (
    LOCKED_WORKSPACE_DETAIL,
    BrandLockedError,
    BrandNotReachableError,
    VirtualMembership,
    brand_actor,
    reachable_brands,
)
from apps.api.limits import enforce_http_rate_limits
from apps.api.middleware import log_audit_entry
from apps.mcp import areas, confirmation, names
from apps.mcp.protocol import (
    INVALID_PARAMS,
    INVALID_REQUEST,
    MCP_PROTOCOL_VERSION,
    PARSE_ERROR,
    SERVER_NAME,
    SERVER_VERSION,
    JsonRpcError,
    dispatch,
    make_error,
    text_result,
)
from apps.mcp.tools import BRAND_ARGUMENT, Tool, approval_rule, get_tool

logger = logging.getLogger(__name__)

router = Router(tags=["mcp"])


# ---------------------------------------------------------------------------
# Built-in methods (initialize, ping, tools/list, tools/call)
# ---------------------------------------------------------------------------


def _initialize(params: dict, context: dict[str, Any]) -> dict:
    """MCP handshake.

    The client sends its ``protocolVersion`` and ``capabilities``; we
    reply with ours plus ``serverInfo``. We don't return a
    ``Mcp-Session-Id`` because our bearer token already identifies the
    session — every authenticated request stands on its own.
    """
    return {
        "protocolVersion": MCP_PROTOCOL_VERSION,
        "capabilities": {
            # Static tool catalog; we don't send listChanged notifications.
            "tools": {"listChanged": False},
        },
        "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        "instructions": instructions(),
    }


def _initialized(params: dict, context: dict[str, Any]) -> None:
    """Notification — no reply, just acknowledge boot completion."""
    return None


def _ping(params: dict, context: dict[str, Any]) -> dict:
    """Keepalive / liveness probe per the MCP spec."""
    return {}


def _tools_list(params: dict, context: dict[str, Any]) -> dict:
    # Two tools per area, not one per action (apps/mcp/areas.py).
    return {"tools": [t.to_mcp_dict() for t in areas.listed_tools()]}


def _tools_call(params: dict, context: dict[str, Any]) -> dict:
    name = params.get("name")
    if not isinstance(name, str):
        raise JsonRpcError(INVALID_PARAMS, "tools/call: 'name' is required")
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise JsonRpcError(INVALID_PARAMS, "tools/call: 'arguments' must be an object")
    entry = areas.published(name)
    call = None
    batch = None
    if entry is not None:
        action, arguments, batch = areas.unwrap(entry, arguments)
        if action == areas.HELP:
            return areas.help_result(entry.area)
        if action == areas.OVERVIEW:
            return areas.overview_result(entry.area, _brand_context(context, arguments.get(BRAND_ARGUMENT)))
        call = f'{entry.name} with action "{action}"'
        name = action
    tool = get_tool(name)
    if tool is None:
        raise JsonRpcError(INVALID_PARAMS, f"tools/call: unknown tool '{name}'")
    # Validate against the tool's published ``inputSchema``. The schema
    # we advertise via ``tools/list`` is the contract clients see —
    # without this check it was a polite suggestion only, and clients
    # could pass e.g. ``caption: {"x": 1}`` (a dict where a string was
    # required) and reach the handler with a type mismatch. ``jsonschema``
    # is already a transitive dependency, so no new package is needed.
    brand_id = None
    token = None
    # Taken out before validation: the schemas close their own properties, and
    # the brand and the confirmation are this layer's arguments, not the handler's.
    arguments = dict(arguments)
    if not tool.brandless:
        brand_id = arguments.pop(BRAND_ARGUMENT, None)
    if not tool.read_only:
        token = arguments.pop(confirmation.CONFIRMATION_ARGUMENT, None)
    caller = context["api_key"]
    if not tool.brandless:
        context = _brand_context(context, brand_id)
    # Off, the user's yes is the agent's to get before the call, and the call saves.
    confirming = tool.asks_first and confirmation.enforced()
    if confirming and confirmation.is_batch_token(token):
        stored = confirmation.approved_batch(token, name, caller, context)
        if stored is not None:
            return _confirmed_batch(tool, stored, context)
        if batch is None and not arguments:
            # The token came alone, as a batch is confirmed: there is nothing to show a new table of.
            raise JsonRpcError(
                INVALID_PARAMS,
                f"tools/call '{name}': this {confirmation.CONFIRMATION_ARGUMENT} is of a batch that has expired, "
                "or is not from this action, brand and connection. Nothing was saved. Send the batch again with "
                "no token to get a new table.",
            )
    if batch is not None:
        entries = _batch_entries(tool, arguments, batch, context)
        if confirming:
            return confirmation.preview_batch(
                name,
                caller,
                context,
                entries,
                expired=token is not None,
                call=call,
                names=names.names_in(entries, context),
            )
        _charge_entries(context.get("request"), len(entries))
        return _batch_result(_run_entries(tool, entries, context))
    approved = confirmation.approved_arguments(token, name, caller, context) if confirming else None
    if approved is not None:
        # The confirmed call saves what the user saw, whatever the agent sent beside the token.
        arguments = approved
    try:
        _validate_tool_arguments(tool.input_schema, arguments)
    except _ToolValidationError as exc:
        raise JsonRpcError(INVALID_PARAMS, f"tools/call '{name}': {exc}") from exc
    if confirming and approved is None:
        if tool.check is not None:
            # Refused now, not after the user said yes to a table that could not be saved;
            # and what the server would fill in is approved with the rest.
            arguments = {**arguments, **(tool.check(arguments, context) or {})}
        return confirmation.preview(
            name,
            caller,
            context,
            arguments,
            expired=token is not None,
            call=call,
            names=names.names_in(arguments, context),
        )
    return tool.handler(arguments, context)


#: How many refused entries of a batch an error names; the rest are counted.
_REFUSALS_NAMED = 10


def _batch_entries(tool: Tool, shared: dict, batch: list[dict], context: dict[str, Any]) -> list[dict]:
    """The arguments of each run of a batch: the entry's own over the ones written for all of them,
    checked before any of them runs (the schema and ``Tool.check``, with what it fills in). One entry
    that cannot go through refuses the whole batch, so nothing is approved or saved in part, and
    every refusal is named at once."""
    entries = []
    refused = []
    for number, own in enumerate(batch, start=1):
        arguments = {**shared, **own}
        try:
            _validate_tool_arguments(tool.input_schema, arguments)
            if tool.check is not None:
                arguments = {**arguments, **(tool.check(arguments, context) or {})}
        except (_ToolValidationError, JsonRpcError) as exc:
            refused.append(f"entry {number}: {exc}")
        entries.append(arguments)
    if refused:
        more = len(refused) - _REFUSALS_NAMED
        raise JsonRpcError(
            INVALID_PARAMS,
            f"tools/call '{tool.name}': nothing was saved. "
            + "; ".join(refused[:_REFUSALS_NAMED])
            + (f"; and {more} more entries refused." if more > 0 else ""),
        )
    return entries


def _charge_entries(request: HttpRequest | None, entries: int) -> None:
    """Count each entry of a batch about to run as the call it stands for, before any of them runs.

    The message itself was counted on arrival. Without the rest, a batch would write past the
    per-minute limits that single calls meet.
    """
    if request is None:
        return
    try:
        for _ in range(entries - 1):
            enforce_http_rate_limits(request, is_write=True)
    except HttpError as exc:
        raise JsonRpcError(
            INVALID_REQUEST,
            f"A batch of {entries} entries does not fit this connection's write limit now ({exc.message}). "
            "Nothing was saved. Repeat this call after retry_after seconds, or send smaller batches.",
        ) from exc


def _brief(answer: dict) -> dict:
    """What one entry of a batch answers with: the id of what it saved, which the area's reading
    actions take for the rest, or its whole answer when that has no id (an upload address, a
    discarded draft)."""
    payload = json.loads(answer["content"][0]["text"])
    if isinstance(payload, dict) and payload.get("id"):
        return {"id": payload["id"]}
    return {"result": payload}


def _run_entries(tool: Tool, entries: list[dict], context: dict[str, Any]) -> list[dict]:
    """Run ``tool`` once per entry, each as its own call would run: one that fails says why and does
    not stop the others, since what an earlier one saved or sent cannot be taken back."""
    results = []
    for number, arguments in enumerate(entries, start=1):
        try:
            results.append({"entry": number, **_brief(tool.handler(arguments, context))})
        except JsonRpcError as exc:
            results.append({"entry": number, "error": exc.message})
        except Exception:  # noqa: BLE001 — the entries before it are saved and the answer has to say so
            # As in ``protocol.dispatch``: the exception's own text stays in the log.
            logger.exception("MCP tool '%s' raised on entry %s of a batch", tool.name, number)
            results.append({"entry": number, "error": "Internal error"})
    return results


def _batch_result(results: list[dict], *, repeated: bool = False) -> dict:
    failed = sum("error" in result for result in results)
    saved = len(results) - failed
    payload: dict[str, Any] = {"saved": saved, "failed": failed, "results": results}
    notes = []
    if repeated:
        notes.append(
            "This batch had already run with this token: nothing was sent again, and these are the results of that run."
        )
    if failed:
        notes.append(
            "The entries with an error were not saved and each says why; the others were. Fix those and send "
            "only them, not the whole batch."
        )
    if notes:
        payload["message"] = " ".join(notes)
    return text_result(payload, is_error=saved == 0)


def _confirmed_batch(tool: Tool, stored: Any, context: dict[str, Any]) -> dict:
    """Run a batch the user approved, once. Its token coming back answers with what that run saved,
    so a call repeated because its answer was lost does not save everything twice."""
    if stored.claimed_at is None:
        _charge_entries(context.get("request"), len(stored.entries))
    if not confirmation.claim_batch(stored):
        stored.refresh_from_db(fields=["results"])
        if stored.results is None:
            raise JsonRpcError(
                INVALID_REQUEST,
                f"tools/call '{tool.name}': an earlier call with this token is saving this batch now, or was cut "
                "before its end. Nothing was sent again. Call again in a moment for its results; if this answer "
                "comes back, read the area to see what was saved before sending anything again.",
            )
        return _batch_result(stored.results, repeated=True)
    results = _run_entries(tool, stored.entries, context)
    confirmation.keep_results(stored, results)
    return _batch_result(results)


def instructions() -> str:
    """Sent with the handshake. A client shows it to the model as how to use the server."""
    return f"{_HOW_TO_WORK}\n\n{approval_rule()} {_APPROVAL_HOLDS}"


_HOW_TO_WORK = (
    "Connekt Flow manages social media for one or more brands. Every tool except list_brands works "
    "inside one brand. Call list_brands first; when it returns more than one brand, ask the user which "
    "brand the work is for before reading or changing anything, and pass that brand's id as brand_id "
    "on every call. Never carry an id (account, post, media, task, idea) from one brand to another.\n\n"
    "The tools are grouped by area, one that reads and one that writes (tasks_read, tasks_write, posts_read…); "
    "each lists its actions. Enter an area by calling its _read tool with no action: the answer brings what "
    "the brand has there now (its tasks, its posts…), every action of the area with its fields, the writing "
    "ones included, and the steps of its usual requests. Then call the tool with the action and its fields "
    "in arguments. Use only the areas the request needs. A request that names an action (create_idea, "
    "list_tasks…) means that action of its area. A request for several of the same thing (twenty tasks, ten "
    "ideas) is one call, not one per item: the area's _write tool takes them in batch, a list with the fields "
    "of each, and the user approves them all in one table."
)

_APPROVAL_HOLDS = (
    "This holds even when the request says to save or schedule right away. Reading tools need no approval."
)


def _brand_context(context: dict[str, Any], brand_id: Any) -> dict[str, Any]:
    """The context of one tool call, narrowed to the brand it names.

    ``context`` is the caller's own, as authenticated. A caller with a single
    brand may leave ``brand_id`` out; one with several must name it, so a
    call never lands on a brand nobody chose. The request is moved to the
    brand as well: the audit row and the usage count of this call are read
    from it (``mcp_endpoint`` puts the caller's own back before each message).
    """
    caller = context["api_key"]
    if brand_id is None:
        brands = reachable_brands(caller)
        if len(brands) != 1:
            raise JsonRpcError(
                INVALID_PARAMS,
                f"{BRAND_ARGUMENT} is required: this connection reaches {len(brands)} brands. Call list_brands, "
                f"ask the user which brand the work is for, and pass its id as {BRAND_ARGUMENT}.",
            )
        workspace_id = brands[0].id
    else:
        try:
            workspace_id = UUID(brand_id) if isinstance(brand_id, str) else None
        except ValueError:
            workspace_id = None
        if workspace_id is None:
            raise JsonRpcError(INVALID_PARAMS, f"{BRAND_ARGUMENT} must be a brand id from list_brands")
    try:
        actor, membership = brand_actor(caller, workspace_id)
    except BrandNotReachableError as exc:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"{BRAND_ARGUMENT} is not a brand this connection can work on. Call list_brands to see the ones it can.",
        ) from exc
    except BrandLockedError as exc:
        raise JsonRpcError(INVALID_PARAMS, LOCKED_WORKSPACE_DETAIL) from exc
    if membership is None:
        return context
    virtual = VirtualMembership(
        effective_permissions=membership.effective_permissions,
        workspace=actor.workspace,
        user=actor.issued_by,
    )
    _place_request(context.get("request"), actor, virtual)
    return {**context, "api_key": actor, "workspace": actor.workspace, "membership": virtual}


def _place_request(request: HttpRequest | None, actor: Any, membership: Any) -> None:
    """Make ``actor`` and ``membership`` what the audit log and the usage count read off ``request``."""
    if request is None:
        return
    request.api_key = actor  # type: ignore[attr-defined]
    request.workspace = actor.workspace  # type: ignore[attr-defined]
    request.workspace_membership = membership  # type: ignore[attr-defined]


class _ToolValidationError(ValueError):
    """Raised when a tool's arguments don't conform to its inputSchema."""


def _validate_tool_arguments(schema: dict, arguments: dict) -> None:
    """Enforce the tool's published ``inputSchema`` against ``arguments``.

    Uses ``jsonschema`` (already pulled in transitively). We raise our
    own ``_ToolValidationError`` rather than letting the library's
    ``ValidationError`` escape so the JSON-RPC dispatcher receives a
    plain ValueError, and the error message we hand to the client is
    short and human-readable rather than a multi-line stack trace.
    """
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import ValidationError as _JsonSchemaValidationError

    try:
        Draft202012Validator(schema).validate(arguments)
    except _JsonSchemaValidationError as exc:
        # ``exc.path`` is a deque of the failing JSON pointer; render
        # it as "field.nested" for a friendly message.
        location = ".".join(str(p) for p in exc.path) or "(root)"
        raise _ToolValidationError(f"{location}: {exc.message}") from exc


METHODS = {
    "initialize": _initialize,
    "notifications/initialized": _initialized,
    "ping": _ping,
    "tools/list": _tools_list,
    "tools/call": _tools_call,
}


# ---------------------------------------------------------------------------
# Transport — single POST endpoint
# ---------------------------------------------------------------------------


# The no-slash alias matters: the RFC 9728 metadata names the endpoint with
# no slash, and a bare ``@router.post("/")`` would leave that URL to
# CommonMiddleware's APPEND_SLASH 301 — which HTTP clients follow as a
# GET, killing the MCP handshake before the 401 challenge is ever issued.
@router.post("", include_in_schema=False)
@router.post(
    "/",
    summary="MCP Streamable HTTP endpoint (JSON-RPC over POST)",
)
def mcp_endpoint(request: HttpRequest):
    """One endpoint handles single requests, notifications, and batches.

    Per the JSON-RPC 2.0 spec:
      * Body is either an object (single message) or an array (batch).
      * Notifications get no response — we return 202 Accepted with an
        empty body when every message in the input was a notification.
      * Otherwise we return 200 with the response JSON (object or array
        matching the request shape).

    Rate limiting is charged per JSON-RPC message, not per HTTP request,
    so a batch of N messages costs N tokens. We defer the
    ``enforce_http_rate_limits`` call until we know whether the body is
    a single message (charge once) or a batch (charge per element).
    Charging both up-front AND per-message would over-bill batches by
    one token, as Codex review flagged.
    """
    context: dict[str, Any] = {
        "api_key": request.api_key,  # type: ignore[attr-defined]  # set by ApiKeyAuth
        "workspace": request.workspace,  # type: ignore[attr-defined]
        "membership": request.workspace_membership,  # type: ignore[attr-defined]
        "request": request,
    }

    try:
        body = json.loads(request.body or b"null")
    except json.JSONDecodeError:
        # Charge the bad-request as one HTTP-tier hit so a flood of
        # malformed bodies still trips the throttle.
        enforce_http_rate_limits(request, is_write=True)
        return JsonResponse(make_error(None, PARSE_ERROR, "Invalid JSON"), status=400)

    # Batch.
    if isinstance(body, list):
        if not body:
            enforce_http_rate_limits(request, is_write=True)
            return JsonResponse(make_error(None, INVALID_REQUEST, "Empty batch"), status=400)
        responses = []
        for msg in body:
            # One rate-limit charge per JSON-RPC message — agents that
            # batch 100 calls into one HTTP request still consume 100
            # tokens, exactly as if they had sent 100 separate POSTs.
            _place_request(request, context["api_key"], context["membership"])
            enforce_http_rate_limits(request, is_write=True)
            r = dispatch(msg, context, METHODS)
            # Codex fix: always audit, even notifications (r is None),
            # and derive the status code from the dispatch envelope so
            # JSON-RPC errors don't masquerade as successes in the log.
            audit_status = _status_for_response(r)
            _log_mcp_audit(request, msg, status_code=audit_status)
            if r is not None:
                responses.append(r)
        if not responses:
            return HttpResponse(status=202)
        return JsonResponse(responses, safe=False, status=200)

    # Single message.
    if isinstance(body, dict):
        enforce_http_rate_limits(request, is_write=True)
        response = dispatch(body, context, METHODS)
        audit_status = _status_for_response(response)
        _log_mcp_audit(request, body, status_code=audit_status)
        if response is None:
            # Notification — fire-and-forget per JSON-RPC.
            return HttpResponse(status=202)
        return JsonResponse(response, status=200)

    enforce_http_rate_limits(request, is_write=True)
    return JsonResponse(
        make_error(None, INVALID_REQUEST, "Body must be a JSON object or array"),
        status=400,
    )


def _status_for_response(response: dict | None) -> int:
    """Pick the audit-log status code that reflects what actually happened.

    Codex review found that the previous code hardcoded ``200`` for every
    dispatched message — JSON-RPC errors travel inside HTTP 200, so the
    audit log silently lost the distinction between success and failure.
    We instead derive a synthetic status from the envelope:

    * ``None`` → notification → ``202 Accepted`` (no reply, but the
      message was received and processed).
    * envelope contains ``error`` → use a 4xx that roughly matches the
      JSON-RPC error code so a forensic query like
      ``WHERE status_code != 200`` actually finds failures.
    * otherwise → ``200`` (real success).
    """
    if response is None:
        return 202
    if not isinstance(response, dict):
        return 200
    err = response.get("error")
    if not isinstance(err, dict):
        return 200
    code = err.get("code")
    # JSON-RPC codes are mostly negative; map the conventional ones
    # to an approximate HTTP code so they're searchable. ``code`` arrives
    # via JSON parsing so it may be any type; coerce to int (or use the
    # 400 default) before the dict lookup.
    if not isinstance(code, int):
        return 400
    return {
        -32700: 400,  # parse error
        -32600: 400,  # invalid request
        -32601: 404,  # method not found
        -32602: 422,  # invalid params
        -32603: 500,  # internal error
    }.get(code, 400)


def _log_mcp_audit(request: HttpRequest, msg: dict, *, status_code: int) -> None:
    """Translate an MCP method into a coarse audit-log action label.

    For ``tools/call`` we drill in to ``params.name`` so a forensic
    review can tell ``list_accounts`` from ``schedule_post`` without
    digging into request bodies (which we deliberately don't store).

    The method and tool name come from the client, so names we don't
    recognise collapse to ``unknown``: each distinct label is its own
    ``ApiKeyUsageHourly`` row, and a client must not be able to mint those
    at will.
    """
    method = msg.get("method") if isinstance(msg, dict) else None
    if not isinstance(method, str) or (method not in METHODS and method not in _SPEC_METHODS_WE_DONT_SERVE):
        method = "unknown"
    action = f"mcp.{method}"
    if method == "tools/call":
        params = msg.get("params") if isinstance(msg, dict) else None
        tool_name = params.get("name") if isinstance(params, dict) else None
        counted = areas.audit_name(tool_name, params.get("arguments") if isinstance(params, dict) else None)
        action = f"mcp.tools/call:{counted or 'unknown'}"
    log_audit_entry(request, action=action, target_id=None, status_code=status_code)


# Client-to-server methods from the MCP spec that we answer with "method not
# found". Kept by name rather than collapsed to ``unknown`` because which of
# them clients actually send is what tells us whether to implement one.
_SPEC_METHODS_WE_DONT_SERVE = frozenset(
    {
        "completion/complete",
        "logging/setLevel",
        "notifications/cancelled",
        "notifications/progress",
        "notifications/roots/list_changed",
        "prompts/get",
        "prompts/list",
        "resources/list",
        "resources/read",
        "resources/subscribe",
        "resources/templates/list",
        "resources/unsubscribe",
    }
)
