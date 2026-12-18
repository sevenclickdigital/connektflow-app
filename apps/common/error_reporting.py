"""What this deployment sends to its error tracker, and how it is kept safe.

The tracker speaks the Sentry protocol (production runs GlitchTip), so
``sentry_sdk`` is the client. Everything is off without ``SENTRY_DSN``.

Imported by the settings module: keep Django out of the module level.
"""

import logging
import re
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration, ignore_logger
from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber
from sentry_sdk.utils import AnnotatedValue

# A variable, header or field whose name contains one of these never leaves
# the process. The SDK's own list matches whole names only, which lets
# ``access_token``, ``page_access_token`` or ``client_secret`` through - and
# the event carries the local variables of every frame of the traceback.
SECRET_NAME_PARTS = ("token", "secret", "password", "passwd", "credential", "authorization", "cookie", "api_key")

# What a browser may report (``capture_client_error``), with the level it gets.
CLIENT_ERROR_KINDS: dict[str, Literal["error", "warning"]] = {
    "error": "error",  # an uncaught JavaScript error
    "rejection": "error",  # an unhandled promise rejection
    "resource": "error",  # a script or stylesheet that failed to load
    "htmx": "error",  # a swap HTMX could not do (target missing, swap failed)
    "freeze": "warning",  # the page stopped responding for seconds
}


# What this process is ("app", "worker-sync"...), and the background task the
# current thread is running, if any. Issues get them as tags from the scope;
# log lines do not read the scope's tags, so ``_label_log`` writes them.
_service = "app"
_task: ContextVar[tuple[str, str] | None] = ContextVar("reported_task", default=None)


def _names_a_secret(name: object, denylist: Any = DEFAULT_DENYLIST) -> bool:
    if not isinstance(name, str):
        return False
    name = name.lower()
    return name in denylist or any(part in name for part in SECRET_NAME_PARTS)


class SecretScrubber(EventScrubber):
    """The SDK's scrubber, matching a secret's name by what it contains."""

    def scrub_dict(self, d: object) -> None:
        if not isinstance(d, dict):
            return
        for key, value in d.items():
            if _names_a_secret(key, self.denylist):
                d[key] = AnnotatedValue.substituted_because_contains_sensitive_data()
            elif self.recursive:
                self.scrub_dict(value)
                self.scrub_list(value)


# A secret with no name of its own: inside a query string, a URL quoted in a
# message, the repr of a request or of a token set. ``SecretScrubber`` sees the
# whole string under an innocent name ("http.query", "url", "value") and lets it
# through, and the HTTP client records the query of every call it makes, where
# the platforms take the app secret and the account's token.
FILTERED = "[Filtered]"

# Parameters that are credentials whatever their name says: an OAuth callback's
# authorization code and signed state, a Google API key, a signed URL's
# signature. Too common as words to mask anywhere but right after "?" or "&".
SECRET_QUERY_NAMES = frozenset({"code", "state", "key", "sig", "signature"})

# Where a query string travels without its "?": an outgoing call's (the
# breadcrumbs and spans of the HTTP client) and the request's own.
QUERY_KEYS = frozenset({"http.query", "url.query", "query_string"})

# A frame's source lines are code, not what the code held: left as written.
SOURCE_KEYS = frozenset({"context_line", "pre_context", "post_context"})

# The lookbehind and the possessive quantifiers keep both linear on a long run
# of name characters with no "=" in it (a base64url blob in a local variable).
_NAME_VALUE = re.compile(r"""(?<![\w.\-])([\w.\-]++)(=["']?)[^&\s"'<>#)\]]++""")
_QUOTED_ITEM = re.compile(r"""(["'])([\w.\-]++)\1(\s*:\s*["'])[^"']++""")
_BEARER = re.compile(r"(?i)\b(bearer\s+)[\w\-.~+/=]{8,}")


def _mask_name_value(match: re.Match[str]) -> str:
    name = match[1]
    in_query = match.start() > 0 and match.string[match.start() - 1] in "?&"
    if _names_a_secret(name) or (in_query and name.lower() in SECRET_QUERY_NAMES):
        return f"{name}{match[2]}{FILTERED}"
    return match[0]


def _mask_quoted_item(match: re.Match[str]) -> str:
    if _names_a_secret(match[2]):
        return f"{match[1]}{match[2]}{match[1]}{match[3]}{FILTERED}"
    return match[0]


def scrub_text(text: str) -> str:
    """``text`` with the secrets written inside it masked; the names and the rest stay.

    ``name=value`` (a query string, a repr), ``"name": "value"`` (a JSON body,
    a dict's repr) and ``Bearer value``, for the names ``SecretScrubber`` masks.
    """
    if "=" in text:
        text = _NAME_VALUE.sub(_mask_name_value, text)
    if ":" in text:
        text = _QUOTED_ITEM.sub(_mask_quoted_item, text)
    return _BEARER.sub(rf"\1{FILTERED}", text)


def _masked(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        for key, item in value.items():
            if key in SOURCE_KEYS:
                continue
            if key in QUERY_KEYS and isinstance(item, str):
                # The "?" it travels without is what marks its first parameter.
                value[key] = scrub_text("?" + item)[1:]
            else:
                value[key] = _masked(item)
    elif isinstance(value, list):
        value[:] = [_masked(item) for item in value]
    return value


def _mask_secrets(event: Any, hint: Any) -> Any:
    """The last step before an event or a transaction is sent: no secret in any of its strings.

    The SDK has turned every value into text by now, so this also covers what
    was an object when ``SecretScrubber`` ran (a request, a response).
    """
    return _masked(event)


def init(
    dsn: str,
    *,
    environment: str,
    traces_sample_rate: float,
    profiles_sample_rate: float,
    logs_level: str,
) -> None:
    """Start reporting to the tracker at ``dsn``.

    Errors (uncaught exceptions and ``logger.error``) become issues.
    ``logs_level`` names the level from which log lines are also kept as
    searchable logs, which is what survives a deploy (``docker logs`` does
    not); "" keeps none. ``traces_sample_rate`` is the share of requests and
    background tasks timed for the performance view.
    """
    level = logging.getLevelName(logs_level.upper()) if logs_level else None
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        traces_sample_rate=traces_sample_rate,
        profiles_sample_rate=profiles_sample_rate,
        # GlitchTip has no sessions; the SDK would send one per request.
        auto_session_tracking=False,
        enable_logs=isinstance(level, int),
        integrations=[LoggingIntegration(sentry_logs_level=level if isinstance(level, int) else None)],
        before_send_log=_send_log,
        event_scrubber=SecretScrubber(denylist=DEFAULT_DENYLIST, recursive=True),
        before_send=_mask_secrets,
        before_send_transaction=_mask_secrets,
    )
    # Every scanner probing the server with a foreign Host header logs an
    # error here; none of them is ours to fix.
    ignore_logger("django.security.DisallowedHost")
    tag_service("app")


def tag_service(name: str) -> None:
    """Mark everything this process reports with the service it is ("app", "worker-sync"...)."""
    global _service
    _service = name
    sentry_sdk.get_global_scope().set_tag("service", name)


@contextmanager
def task_scope(lane: str, task_name: str) -> Iterator[None]:
    """Mark what is reported while a background task runs with its lane and name.

    Also times the task as a transaction, when the sample rate picks it.
    """
    token = _task.set((lane, task_name))
    try:
        with sentry_sdk.isolation_scope() as scope:
            scope.set_tag("lane", lane)
            scope.set_tag("task", task_name)
            with sentry_sdk.start_transaction(op="queue.task", name=task_name):
                yield
    finally:
        _task.reset(token)


def _label_log(log: Any, hint: Any) -> Any:
    """Give a log line the service, host and task its issue would be tagged with.

    Under the attribute names the tracker reads its own columns from
    (``service.name``, ``host.name``), so its service and host filters work.
    """
    attributes = log.setdefault("attributes", {})
    attributes["service.name"] = _service
    attributes["host.name"] = socket.gethostname()
    task = _task.get()
    if task:
        attributes["lane"], attributes["task"] = task
    return log


def _send_log(log: Any, hint: Any) -> Any:
    """A log line as it leaves: labelled, and without the secrets in its text."""
    return _masked(_label_log(log, hint))


def capture_client_error(*, kind: str, message: str, user_id: object, details: dict[str, object]) -> None:
    """Record an error a browser reported, as its own issue per distinct error.

    Grouped by kind, message and where it was raised, so one broken button is
    one issue however many people hit it.
    """
    with sentry_sdk.new_scope() as scope:
        scope.set_user({"id": str(user_id)})
        scope.set_tag("source", "browser")
        scope.set_tag("kind", kind)
        sentry_sdk.capture_event(
            {
                "level": CLIENT_ERROR_KINDS[kind],
                "logger": "browser",
                "message": message,
                "extra": details,
                "fingerprint": ["browser", kind, message, str(details.get("source", "")), str(details.get("line", ""))],
            }
        )
