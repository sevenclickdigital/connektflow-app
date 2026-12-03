"""The webhook step: tell a system outside this one that a flow reached a point.

A ``webhook`` step on a canvas holds an address and an optional note. When a
run walks through it (``engine._step_without_message``) the flow goes on at
once and :func:`deliver` is queued: it posts a JSON description of the moment
(which flow, which account, who wrote, what they wrote) to that address.

**The address is the author's, so it is not trusted.** Only ``https``, only a
host that resolves to public addresses (``is_safe_url``, checked again on
every attempt, since the answer of a name can change), and a redirect is a
failure, not something to follow: it could lead where the first check would
have refused.

**The author may shape the call** ("Advanced" in the editor). ``headers`` are
sent along, for a receiver that asks for a key; the ones that describe the
request itself (``Host``, ``Content-Length``…) are ours and cannot be set. A
``body`` replaces the standard content: it must be JSON, and the
``{placeholders}`` of :data:`BODY_PLACEHOLDERS` are filled in inside its text
values only, after it is read as JSON, so what a person wrote can never
change the structure of what is sent.

**A call that fails is tried again, then said.** ``ATTEMPTS`` tries,
``RETRY_SECONDS`` apart; after the last one the reason is written on the
automation log row of the comment or message that started the run, where the
author reads what the flow did. The address is never logged: services that
receive webhooks put their secret in it.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from django.utils import timezone

from apps.automations import flow as flow_compiler
from apps.common.validators import is_safe_url

logger = logging.getLogger(__name__)

#: How many times one call is tried before the failure is written down.
ATTEMPTS = 3
#: The pause before each new try.
RETRY_SECONDS = 60
#: How long the other side has to answer. Short: a worker waits on it.
TIMEOUT_SECONDS = 5
#: The longest address and note a step keeps.
MAX_URL_LENGTH = 2000
MAX_NOTE_LENGTH = 500

USER_AGENT = "ConnektFlow-Webhook/1.0"

#: The headers an author may add to a step, and how long each part may be.
MAX_HEADERS = 10
MAX_HEADER_NAME_LENGTH = 100
MAX_HEADER_VALUE_LENGTH = 2000
_HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$")
#: Headers that describe the request itself. They are set here, by what is sent.
RESERVED_HEADERS = frozenset(
    {"host", "content-length", "content-type", "transfer-encoding", "connection", "upgrade", "te", "trailer"}
)

#: The longest body an author may write.
MAX_BODY_LENGTH = 10000
#: What a written body may ask for, as ``{name}``.
BODY_PLACEHOLDERS = (
    "sender_name",
    "sender_id",
    "message_text",
    "account_name",
    "platform",
    "flow_name",
    "note",
    "sent_at",
)


def clean_url(value: Any) -> str:
    """The address a webhook step may call, or ``""`` when what was typed is not one.

    The shape only: ``https``, a host, no credentials in it, within the length
    kept. Where the host leads is checked when the call is made.
    """
    url = value.strip() if isinstance(value, str) else ""
    if not url or len(url) > MAX_URL_LENGTH:
        return ""
    try:
        parsed = urlparse(url)
    except ValueError:
        return ""
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        return ""
    return url


def clean_headers(value: Any) -> tuple[dict[str, str], int]:
    """The headers a step may send, and how many of the ones written were refused.

    A row with no name is an empty row of the editor and counts as nothing. A
    name that is not a header name, one of :data:`RESERVED_HEADERS`, or a
    value with a line break (which would start another header) is refused.
    """
    headers: dict[str, str] = {}
    refused = 0
    for row in value if isinstance(value, list) else []:
        name = row.get("name") if isinstance(row, dict) else None
        text = row.get("value") if isinstance(row, dict) else None
        name = name.strip() if isinstance(name, str) else ""
        text = text.strip() if isinstance(text, str) else ""
        if not name:
            continue
        if (
            len(headers) >= MAX_HEADERS
            or len(name) > MAX_HEADER_NAME_LENGTH
            or len(text) > MAX_HEADER_VALUE_LENGTH
            or not _HEADER_NAME.match(name)
            or name.lower() in RESERVED_HEADERS
            or not text.isprintable()
        ):
            refused += 1
            continue
        headers[name] = text
    return headers, refused


def parse_body(value: Any) -> tuple[Any, bool]:
    """A written body as JSON: ``(parsed, valid)``. Nothing written is ``(None, True)``."""
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return None, True
    if len(text) > MAX_BODY_LENGTH:
        return None, False
    try:
        parsed = json.loads(text)
    except ValueError:
        return None, False
    return (parsed, True) if isinstance(parsed, (dict, list)) else (None, False)


def problems(data: Any) -> list[str]:
    """What is wrong with a webhook step as written, for the canvas to say on save."""
    data = data if isinstance(data, dict) else {}
    found = []
    if not clean_url(data.get("url")):
        found.append("address")
    if clean_headers(data.get("headers"))[1]:
        found.append("headers")
    if not parse_body(data.get("body"))[1]:
        found.append("body")
    return found


_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _fill(value: Any, values: dict[str, str]) -> Any:
    """``value`` with the placeholders of its text values filled in. Keys are left as written."""
    if isinstance(value, str):
        # One pass: a placeholder inside what a person wrote stays as written.
        return _PLACEHOLDER.sub(lambda found: values.get(found.group(1), found.group(0)), value)
    if isinstance(value, list):
        return [_fill(item, values) for item in value]
    if isinstance(value, dict):
        return {key: _fill(item, values) for key, item in value.items()}
    return value


def _data(node: dict) -> dict[str, Any]:
    data = node.get("data")
    return data if isinstance(data, dict) else {}


def _node(run, node_id: str) -> dict | None:
    for node in flow_compiler.rule_graph(run.rule).get("nodes") or []:
        if isinstance(node, dict) and node.get("id") == node_id and node.get("type") == "webhook":
            return node
    return None


def build_payload(run, node: dict, message) -> Any:
    """What the address receives: the body the author wrote, or the standard content."""
    standard = standard_payload(run, node, message)
    written, valid = parse_body(_data(node).get("body"))
    if written is None or not valid:
        return standard
    values = {
        "sender_name": standard["contact"]["name"],
        "sender_id": standard["contact"]["id"],
        "message_text": (standard["message"] or {}).get("text", ""),
        "account_name": standard["account"]["name"],
        "platform": standard["account"]["platform"],
        "flow_name": standard["flow"]["name"],
        "note": standard["note"],
        "sent_at": standard["sent_at"],
    }
    return _fill(written, values)


def standard_payload(run, node: dict, message) -> dict[str, Any]:
    """The standard content. Only what the workspace already sees in its own inbox."""
    from apps.automations.engine import _context_for, _render

    account = run.social_account
    note = _render(_data(node).get("note"), _context_for(message, run))[:MAX_NOTE_LENGTH]
    payload: dict[str, Any] = {
        "event": "automation.webhook",
        "sent_at": timezone.now().isoformat(),
        "note": note,
        "flow": {"id": str(run.rule_id or ""), "name": getattr(run.rule, "name", "") or ""},
        "step_id": node["id"],
        "account": {"id": str(account.pk), "platform": account.platform, "name": account.account_name},
        "contact": {"id": run.recipient_id or getattr(message, "sender_handle", "") or "", "name": ""},
        "message": None,
    }
    if message is not None:
        payload["contact"]["name"] = message.spoken_sender_name
        payload["message"] = {
            "id": str(message.pk),
            "type": message.message_type,
            "text": message.body,
            "received_at": message.received_at.isoformat(),
        }
    return payload


def _post(url: str, payload: Any, headers: dict[str, str] | None = None) -> str:
    """Make the call. Returns ``""`` when it was accepted, or why it was not."""
    if not clean_url(url) or not is_safe_url(url):
        return "the address is not a public https address"
    try:
        response = httpx.post(
            url,
            json=payload,
            headers={"User-Agent": USER_AGENT, **(headers or {})},
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
        )
    except httpx.TimeoutException:
        return f"no answer in {TIMEOUT_SECONDS} seconds"
    except httpx.HTTPError as exc:
        return f"the connection failed ({type(exc).__name__})"
    if 200 <= response.status_code < 300:
        return ""
    return f"the address answered {response.status_code}"


def _record_failure(run, reason: str) -> None:
    """Write the failure where the author reads what the flow did."""
    from apps.automations import guards
    from apps.automations.actions import _MAX_DETAIL

    logger.warning("Flow run %s webhook was not delivered: %s", run.pk, reason)
    row = guards.claimed_comment(run.social_account, run.comment_id) if run.comment_id else None
    if row is None:
        return
    row.refresh_from_db(fields=["detail"])
    row.detail = f"{row.detail} Webhook not delivered: {reason}.".strip()[:_MAX_DETAIL]
    row.save(update_fields=["detail"])


def deliver(run_id: str, node_id: str, message_id: str = "", attempt: int = 1) -> bool:
    """Call the address of one webhook step for one run. Returns whether it was accepted.

    The step is read from the flow as it is now, so an address corrected
    between two tries is the one called. A run, a flow or a step that no
    longer exists has nobody to tell.
    """
    from apps.automations.models import FlowRun
    from apps.inbox.models import InboxMessage

    run = FlowRun.objects.filter(pk=run_id).select_related("rule", "social_account").first()
    if run is None or run.rule is None:
        return False
    node = _node(run, node_id)
    if node is None:
        return False
    message = None
    if message_id:
        message = InboxMessage.objects.filter(pk=message_id, social_account=run.social_account).first()

    url = _data(node).get("url")
    url = url if isinstance(url, str) else ""
    reason = _post(url, build_payload(run, node, message), clean_headers(_data(node).get("headers"))[0])
    if not reason:
        return True
    if clean_url(url) and attempt < ATTEMPTS:
        from apps.automations.tasks import deliver_flow_webhook

        deliver_flow_webhook(str(run_id), node_id, message_id, attempt + 1, schedule=RETRY_SECONDS)
        return False
    _record_failure(run, reason)
    return False
