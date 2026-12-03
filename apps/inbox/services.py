"""Service layer for the Unified Social Inbox (F-3.1).

Both the HTMX views and the programmatic surfaces (the ``/api/v1/inbox``
REST router and the MCP inbox tools) go through these functions so the
three can't drift — the same rule the composer follows with
``apps.composer.services``.

A reply now has a lifecycle: it is created as a ``draft``, then a separate
send step delivers it to the platform and moves it to ``sent`` (or
``failed`` if the platform refused it). The platform-dispatch logic used
to live in ``apps/inbox/views.py``; it moved here verbatim.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from providers import get_provider
from providers.exceptions import MessagingError
from providers.meta_messaging import META_DM_PLATFORMS

from .models import ClearedConversation, InboxMessage, InboxReply, InboxSLAConfig
from .reply_policy import PROGRAMMATIC, recipient_id, reply_eligibility

logger = logging.getLogger(__name__)

# Message types answered on a comment edge rather than a messaging endpoint.
_COMMENT_LIKE_TYPES = {
    InboxMessage.MessageType.COMMENT,
    InboxMessage.MessageType.MENTION,
    InboxMessage.MessageType.REVIEW,
}

# How close to expiry a token is renewed before a comment-edge reply.
_REPLY_REFRESH_WINDOW = timedelta(minutes=5)

# States a reply can be sent (or re-sent) from.
_SENDABLE_STATUSES = {InboxReply.Status.DRAFT, InboxReply.Status.FAILED}


# The reactions the chat offers, the same first row WhatsApp shows.
REACTION_EMOJI = ("👍", "❤️", "😂", "😮", "😢", "🙏")

# How much of a quoted message a reply keeps to show above its own text.
QUOTE_SNIPPET_LENGTH = 280


class ReplyStateError(ValueError):
    """Raised when an operation is not valid for a reply's current status."""


# The reactions each platform's messaging API sends; a platform that is not
# here has no menu to quote or react on its chat bubbles. Instagram's Send API
# only knows ``love``.
PLATFORM_REACTIONS = {"whatsapp": REACTION_EMOJI, "instagram": ("❤️",)}


def supports_message_actions(message: InboxMessage) -> bool:
    """Whether a chat message can be quoted and reacted to: WhatsApp and Instagram chats."""
    return message.message_type == InboxMessage.MessageType.DM and message.social_account.platform in PLATFORM_REACTIONS


def reaction_emoji(message: InboxMessage) -> tuple[str, ...]:
    """The reactions on offer in ``message``'s conversation."""
    return PLATFORM_REACTIONS.get(message.social_account.platform, ())


def quote_for(message: InboxMessage, quoted_id) -> dict | None:
    """The snapshot a reply to ``message``'s conversation keeps of the message it quotes.

    ``quoted_id`` comes from the browser, so it only counts when it names a
    message of this same conversation: one the customer wrote, or a reply the
    team sent in it. Returns None when nothing is quoted; raises ValueError
    when the id is not one this reply may quote.
    """
    from django.core.exceptions import ValidationError

    if not quoted_id:
        return None
    if not supports_message_actions(message):
        raise ValueError(_("This conversation cannot quote a message."))
    try:
        thread = thread_messages(message)
        quoted = thread.filter(pk=quoted_id).first()
        own = (
            None
            if quoted
            else InboxReply.objects.filter(
                pk=quoted_id, inbox_message__in=thread.values("pk"), status=InboxReply.Status.SENT
            ).first()
        )
    except (ValueError, ValidationError):
        quoted = own = None
    if own is not None and own.platform_reply_id and not own.is_erased:
        return {
            "message_id": str(own.pk),
            "platform_id": own.platform_reply_id,
            "sender_name": message.social_account.account_name,
            "text": (own.body or "")[:QUOTE_SNIPPET_LENGTH],
        }
    if quoted is None or not quoted.platform_message_id:
        raise ValueError(_("The quoted message is not part of this conversation."))
    return {
        "message_id": str(quoted.pk),
        "platform_id": quoted.platform_message_id,
        "sender_name": quoted.sender_name,
        "text": (quoted.body or "")[:QUOTE_SNIPPET_LENGTH],
    }


# ---------------------------------------------------------------------------
# Platform dispatch (moved from views.py, behaviour unchanged)
# ---------------------------------------------------------------------------


def reply_failure_reason(exc: Exception) -> str:
    """A short, actionable reason for the user.

    The platform's own error text carries internal diagnostics (trace IDs,
    raw API JSON) that mean nothing to a workspace member, so it stays in
    the log and the UI/API gets a stable sentence instead.
    """
    import httpx

    from providers.exceptions import OAuthError, RateLimitError, TokenExpiredError

    if isinstance(exc, MessagingError):
        return str(exc)
    if isinstance(exc, httpx.TransportError):
        return _("Delivery could not be confirmed. Check the conversation before retrying.")
    if isinstance(exc, RateLimitError):
        return _("the account has hit its rate limit. Wait a few minutes and try again.")
    if isinstance(exc, TokenExpiredError | OAuthError):
        return _("the connection has expired. Reconnect the account in Workspace Settings.")
    return _("the platform rejected it. Try again, or reconnect the account if this keeps happening.")


def provider_error_detail(exc: Exception) -> str:
    """What the platform answered, for the log: HTTP status, error code and message.

    ``reply_failure_reason`` gives the person a stable sentence; this is the
    other half, the platform's own words, without which a refusal cannot be
    diagnosed afterwards. Platform error bodies carry no credentials.
    """
    raw = getattr(exc, "raw_response", None)
    error = raw.get("error") if isinstance(raw, dict) else None
    if isinstance(error, dict):
        text = f"code={error.get('code')} subcode={error.get('error_subcode')} message={error.get('message')}"
    else:
        text = str(exc)
    return f"status={getattr(exc, 'status_code', None)} {text}"[:500]


def _dispatch_to_platform(
    message: InboxMessage,
    body: str,
    *,
    origin=PROGRAMMATIC,
    actor=None,
    quote_platform_id: str = "",
    template: dict | None = None,
    replace: bool = False,
) -> str:
    """Post ``body`` back to the platform and return the platform's reply ID.

    ``quote_platform_id`` is the platform id of the customer's message the
    reply quotes, when the person picked one. ``template`` (``{"name",
    "language"}``) sends that WhatsApp template in place of ``body``, which
    the reply window does not hold back. ``replace`` rewrites the answer a
    Google review already has. Raises if the platform refuses
    the reply, so the caller can avoid recording it as delivered when it never
    was.
    """
    from apps.publisher.engine import _resolve_publish_credentials

    account = message.social_account
    credentials = _resolve_publish_credentials(account)
    provider = get_provider(account.platform, credentials)

    # The messaging endpoints address a person, not a message, so carry the
    # sender's platform-scoped ID alongside the original payload.
    extra = dict(message.extra or {})
    recipient = recipient_id(message)
    if recipient:
        extra.setdefault("recipient_id", recipient)
    if quote_platform_id:
        extra["quote_message_id"] = quote_platform_id

    if message.message_type == InboxMessage.MessageType.MENTION:
        # A mention sits on media another account owns, which the platforms
        # answer on a different edge from a comment on our own post.
        extra["mention"] = True

    if message.message_type in _COMMENT_LIKE_TYPES:
        policy = reply_eligibility(message, origin=origin, actor=actor, credentials=credentials, replace=replace)
        if not policy["can_send"]:
            raise MessagingError(policy["reason"], platform=account.platform)
        result = provider.reply_to_comment(
            # Renewed first when about to expire: a Google token lives an hour,
            # less than the gap between two health checks.
            access_token=account.fresh_access_token(provider, _REPLY_REFRESH_WINDOW),
            comment_id=message.platform_message_id,
            text=body,
            extra=extra,
        )
    elif message.message_type == InboxMessage.MessageType.TAG:
        raise MessagingError(reply_eligibility(message)["reason"], platform=account.platform)
    else:
        policy = reply_eligibility(message, origin=origin, actor=actor, credentials=credentials)
        if template:
            if not policy["can_send_template"]:
                raise MessagingError(
                    policy["reason"] or _("This conversation cannot receive a template."), platform=account.platform
                )
            extra["template"] = template
        elif not policy["can_send"]:
            raise MessagingError(policy["reason"], platform=account.platform)
        result = provider.reply_to_message(
            access_token=account.oauth_access_token,
            message_id=message.platform_message_id,
            text=body,
            extra=extra,
            human_agent=policy["human_agent"],
        )

    if message.message_type == "dm" and account.platform in META_DM_PLATFORMS and not result.platform_message_id:
        raise MessagingError(
            "Delivery could not be confirmed. Check the conversation before retrying.", platform=account.platform
        )
    return result.platform_message_id


def _apply_post_send_side_effects(message: InboxMessage) -> None:
    """Resolve or open the message after a reply goes out, per SLA config."""
    sla_config = InboxSLAConfig.objects.filter(workspace=message.workspace, is_active=True).first()
    if sla_config and sla_config.auto_resolve_on_reply:
        if message.status != InboxMessage.Status.RESOLVED:
            message.status = InboxMessage.Status.RESOLVED
            message.save(update_fields=["status"])
    elif message.status == InboxMessage.Status.UNREAD:
        message.status = InboxMessage.Status.OPEN
        message.save(update_fields=["status"])


# ---------------------------------------------------------------------------
# Draft lifecycle
# ---------------------------------------------------------------------------


def reply_signature(message: InboxMessage, user) -> str:
    """The name ``user``'s reply to ``message`` is signed with, or ``""`` when it cannot be signed.

    Only a direct conversation is signed: there the customer talks to an
    account and the name says who is answering. An account without a name of
    its own (only the e-mail) has nothing to sign with.
    """
    if message.message_type != InboxMessage.MessageType.DM or user is None:
        return ""
    name = user.first_name.strip() or (user.name.split() or [""])[0]
    return "" if "@" in name else name


def signature_from_form(message: InboxMessage, user, wanted: bool) -> str:
    """The signature of a reply written in the reply box, remembering the box's choice for next time."""
    name = reply_signature(message, user)
    if not name:
        return ""
    if user.sign_inbox_replies != wanted:
        user.sign_inbox_replies = wanted
        user.save(update_fields=["sign_inbox_replies"])
    return name if wanted else ""


def signed_body(reply: InboxReply) -> str:
    """The text of ``reply`` as the customer receives it: under the writer's name when it is signed.

    WhatsApp shows text between asterisks in bold.
    """
    signature = (reply.extra or {}).get("signature")
    if not signature or (reply.extra or {}).get("template"):
        return reply.body
    bold = "*" if reply.inbox_message.social_account.platform == "whatsapp" else ""
    return f"{bold}{signature}:{bold}\n{reply.body}"


def create_reply_draft(
    *,
    message: InboxMessage,
    body: str,
    author=None,
    quote: dict | None = None,
    template: dict | None = None,
    signature: str = "",
    replace: bool = False,
) -> InboxReply:
    """Create a ``draft`` reply against ``message``. Not sent anywhere.

    ``quote`` is the snapshot from ``quote_for`` when the reply quotes one of
    the customer's messages. ``template`` (``{"name", "language"}``) marks the
    reply as a WhatsApp template, whose text is ``body``. ``signature`` (from
    ``reply_signature``) is the name the reply goes out under. ``replace``
    marks it as the rewrite of the answer a Google review already has.
    """
    body = (body or "").strip()
    if not body:
        raise ValueError("Reply body cannot be empty.")
    extra = {
        key: value
        for key, value in (("quote", quote), ("template", template), ("signature", signature), ("replace", replace))
        if value
    }
    return InboxReply.objects.create(
        inbox_message=message, author=author, body=body, status=InboxReply.Status.DRAFT, extra=extra
    )


def _lock_reply(reply: InboxReply) -> None:
    """Refresh the caller's instance while locking the row for this transaction."""
    try:
        reply.refresh_from_db(from_queryset=InboxReply.objects.select_for_update())
    except InboxReply.DoesNotExist as exc:
        raise ReplyStateError("This reply has been discarded.") from exc


@transaction.atomic
def update_reply_draft(reply: InboxReply, *, body: str) -> InboxReply:
    """Edit a draft (or failed) reply's body."""
    _lock_reply(reply)
    if reply.status not in _SENDABLE_STATUSES:
        raise ReplyStateError(f"A {reply.get_status_display().lower()} reply cannot be edited.")
    body = (body or "").strip()
    if not body:
        raise ValueError("Reply body cannot be empty.")
    reply.body = body
    reply.save(update_fields=["body", "updated_at"])
    return reply


@transaction.atomic
def discard_reply_draft(reply: InboxReply) -> None:
    """Delete a draft (or failed) reply. Sent replies are permanent."""
    _lock_reply(reply)
    if reply.status not in _SENDABLE_STATUSES:
        raise ReplyStateError(f"A {reply.get_status_display().lower()} reply cannot be discarded.")
    reply.delete()


def _record_review_reply(reply: InboxReply) -> None:
    """``reply`` is now the review's answer on Google, where a review holds a single one.

    The review keeps its text, as the next poll would bring it, and the
    earlier replies are marked as no longer published.
    """
    message = reply.inbox_message
    message.extra = {**(message.extra or {}), "review_reply": reply.body}
    message.save(update_fields=["extra"])
    earlier = InboxReply.objects.filter(inbox_message=message, status=InboxReply.Status.SENT).exclude(pk=reply.pk)
    for replaced in earlier:
        replaced.extra = {**(replaced.extra or {}), "replaced": True}
        replaced.save(update_fields=["extra", "updated_at"])


def send_reply_now(reply: InboxReply, *, actor=None, origin=PROGRAMMATIC) -> InboxReply:
    """Deliver an existing draft/failed reply to the platform.

    On a platform refusal the row is kept and moved to ``failed`` with a
    human-readable ``send_error`` so the team can retry; the underlying
    exception is re-raised for the caller to shape into its own error.
    Providers without a reply API retain the historical local-record behavior,
    except Meta DMs: those must be confirmed by the platform before becoming sent.
    """
    failure = None
    with transaction.atomic():
        # Keep the lock through delivery and persistence. Every competing send,
        # edit or discard must check the latest state after acquiring this lock.
        _lock_reply(reply)
        if reply.status not in _SENDABLE_STATUSES:
            raise ReplyStateError(f"A {reply.get_status_display().lower()} reply cannot be sent again.")

        message = reply.inbox_message
        if actor is not None and reply.author_id is None:
            reply.author = actor

        try:
            platform_reply_id = _dispatch_to_platform(
                message,
                signed_body(reply),
                origin=origin,
                actor=actor,
                quote_platform_id=((reply.extra or {}).get("quote") or {}).get("platform_id", ""),
                template=(reply.extra or {}).get("template"),
                replace=bool((reply.extra or {}).get("replace")),
            )
        except Exception as exc:
            if isinstance(exc, NotImplementedError) and not (
                message.message_type == "dm" and message.social_account.platform in META_DM_PLATFORMS
            ):
                platform_reply_id = ""
            else:
                if isinstance(exc, NotImplementedError):
                    exc = MessagingError(
                        "This connection cannot send DMs. Reconnect the account or check its configuration."
                    )
                logger.warning(
                    "Inbox reply failed: reply_id=%s platform=%s error_type=%s %s",
                    reply.id,
                    message.social_account.platform,
                    type(exc).__name__,
                    provider_error_detail(exc),
                )
                reply.status = InboxReply.Status.FAILED
                reply.send_error = reply_failure_reason(exc)
                reply.save(update_fields=["status", "send_error", "author", "updated_at"])
                failure = exc

        if failure is None:
            reply.status = InboxReply.Status.SENT
            reply.platform_reply_id = platform_reply_id
            reply.send_error = ""
            reply.sent_at = timezone.now()
            reply.save(update_fields=["status", "platform_reply_id", "send_error", "sent_at", "author", "updated_at"])
            if message.message_type == InboxMessage.MessageType.REVIEW and platform_reply_id:
                _record_review_reply(reply)

    # Raising inside atomic would roll back the failed status and its reason.
    if failure is not None:
        raise failure
    # SLA bookkeeping must not roll back a reply already delivered externally.
    try:
        _apply_post_send_side_effects(message)
    except Exception:
        logger.exception("Inbox reply %s was sent, but updating the message status failed", reply.id)
    return reply


def send_reply(
    *,
    message: InboxMessage,
    body: str,
    author=None,
    origin=PROGRAMMATIC,
    quote: dict | None = None,
    template: dict | None = None,
) -> InboxReply:
    """Create a reply and send it in one step (the classic composer flow).

    Refused Meta DM replies are retained as failed drafts for human review.
    Other providers retain their existing failed-row cleanup behavior.
    """
    with transaction.atomic():
        reply = create_reply_draft(message=message, body=body, author=author, quote=quote, template=template)
    try:
        return send_reply_now(reply, actor=author, origin=origin)
    except Exception:
        if not (message.message_type == "dm" and message.social_account.platform in META_DM_PLATFORMS):
            InboxReply.objects.filter(pk=reply.pk, status=InboxReply.Status.FAILED).delete()
        raise


def reply_templates(message: InboxMessage) -> list:
    """The WhatsApp templates that can be sent into ``message``'s conversation.

    Read from Meta on each call. Raises ``MessagingError`` with a sentence for
    the person when the conversation takes no template or the list fails.
    """
    from apps.social_accounts.whatsapp_templates import TemplateError, sendable_templates

    if message.message_type != InboxMessage.MessageType.DM or message.social_account.platform != "whatsapp":
        raise MessagingError(_("This conversation cannot receive a template."), platform="whatsapp")
    try:
        return sendable_templates(message.social_account)
    except TemplateError as exc:
        raise MessagingError(str(exc), platform="whatsapp") from exc


# What a template variable is called, or follows in the text, when it stands for the customer's name.
_NAME_VARIABLE = re.compile(r"name|nome|client|customer", re.IGNORECASE)
_GREETING_BEFORE = re.compile(
    r"(?:\bol[áa]|\boi|\bhello|\bhi|\bhey|\bhola|\bprezad[oa]|\bcar[oa]|\bdear|\bbom dia|\bboa tarde|\bboa noite"
    r"|\bsra?\.?)[\s,]*$",
    re.IGNORECASE,
)


def template_fields(template, message: InboxMessage) -> list[dict]:
    """The variables of ``template`` for the person sending it into ``message``'s conversation.

    One ``{"name", "value"}`` per variable. The value starts as the
    customer's first name where the variable stands for it: a named variable
    called after a name (``first_name``, ``nome_cliente``), or a numbered one
    right after a greeting ("Olá, {{1}}"). Every value can be changed.
    """
    from providers.whatsapp import TEMPLATE_VARIABLE

    first_name = (message.sender_name or "").split(" ")[0].lstrip("@+")
    if not any(character.isalpha() for character in first_name):
        # A customer WhatsApp gave no name for is known by the number.
        first_name = ""
    before = {
        found.group(1): template.body[: found.start()]
        for found in reversed(list(TEMPLATE_VARIABLE.finditer(template.body)))
    }
    fields = []
    for name in template.variables:
        is_name = (
            bool(_NAME_VARIABLE.search(name)) if not name.isdigit() else bool(_GREETING_BEFORE.search(before[name]))
        )
        fields.append({"name": name, "value": first_name if is_name else ""})
    return fields


def create_template_reply_draft(
    *, message: InboxMessage, name: str, language: str, values: dict | None = None, author=None
) -> InboxReply:
    """A draft reply that sends the approved template ``name`` in ``language`` to the customer.

    The name comes from the browser, so it only counts when the account's own
    list at Meta has it approved. ``values`` fills the variables of its text,
    by name; the reply keeps the text as the customer reads it. Raises
    ``MessagingError`` before anything is recorded when it cannot be sent.
    """
    from providers.whatsapp import fill_template

    template = next((t for t in reply_templates(message) if t.name == name and t.language == language), None)
    if template is None:
        raise MessagingError(_("This template is not approved for this WhatsApp number."), platform="whatsapp")
    # WhatsApp refuses a value with a line break, a tab or a run of spaces.
    filled = {variable: " ".join(str((values or {}).get(variable) or "").split()) for variable in template.variables}
    if not all(filled.values()):
        raise MessagingError(_("Fill in every field of the template before sending."), platform="whatsapp")
    sent = {"name": template.name, "language": template.language}
    if filled:
        sent["parameters"] = [{"name": variable, "text": text} for variable, text in filled.items()]
    return create_reply_draft(
        message=message,
        body=fill_template(template.body, filled),
        author=author,
        template=sent,
    )


def react_to_message(*, message: InboxMessage, emoji: str, actor=None, origin=PROGRAMMATIC) -> InboxMessage:
    """Put ``emoji`` on a customer's chat message, or take the reaction off with ``""``.

    The reaction is recorded on the message (``extra["team_reaction"]``) only
    after the platform accepted it. It is a message to the platform, so it
    follows the conversation's reply window, judged by its latest message.
    """
    from apps.publisher.engine import _resolve_publish_credentials

    if not supports_message_actions(message):
        raise MessagingError(_("This conversation cannot react to a message."))
    if emoji and emoji not in reaction_emoji(message):
        raise ValueError(_("That reaction is not available."))
    account = message.social_account
    credentials = _resolve_publish_credentials(account)
    latest = thread_messages(message).order_by("-received_at").first() or message
    policy = reply_eligibility(latest, origin=origin, actor=actor, credentials=credentials)
    if not policy["can_send"]:
        raise MessagingError(policy["reason"], platform=account.platform)
    get_provider(account.platform, credentials).react_to_message(
        account.oauth_access_token, message.platform_message_id, emoji, recipient_id(message)
    )
    extra = dict(message.extra or {})
    if emoji:
        extra["team_reaction"] = emoji
    else:
        extra.pop("team_reaction", None)
    message.extra = extra
    message.save(update_fields=["extra"])
    return message


def delete_message(message: InboxMessage) -> InboxMessage:
    """Erase a customer's direct message from the inbox, for good.

    Its text and attachments leave Connekt Flow; the platform keeps its own
    copy, which no messaging API lets a business delete. The emptied row stays
    in the conversation, marked as deleted by the team.
    """
    if message.message_type != InboxMessage.MessageType.DM:
        raise ValueError(_("Only direct messages can be deleted from the inbox."))
    with transaction.atomic():
        locked = InboxMessage.objects.select_for_update().get(pk=message.pk)
        if not locked.erased_reason:
            locked.erase_content(InboxMessage.ERASED_BY_TEAM)
            locked.save(update_fields=["body", "extra"])
    return locked


def delete_reply(reply: InboxReply) -> InboxReply:
    """Erase a reply the team sent in a direct conversation from the inbox, for good.

    As with :func:`delete_message`, only Connekt Flow's copy goes: no messaging
    API lets a business take back what it sent, so the customer keeps it.
    """
    if reply.inbox_message.message_type != InboxMessage.MessageType.DM or reply.status != InboxReply.Status.SENT:
        raise ValueError(_("Only direct messages can be deleted from the inbox."))
    with transaction.atomic():
        locked = InboxReply.objects.select_for_update().get(pk=reply.pk)
        if not locked.is_erased:
            locked.erase_content()
            locked.save(update_fields=["body", "extra", "updated_at"])
    return locked


# How far back a browser's "what arrived since" question may reach: a tab left
# asleep for hours wakes up to one alert, not to a count of the whole afternoon.
ALERT_LOOKBACK = timedelta(minutes=10)
# An entry stored now but written long ago is history arriving (an import, a
# poll catching up), not news.
ALERT_MAX_AGE = timedelta(hours=1)


def new_entry_alerts(workspace_id, since: datetime | None) -> dict:
    """What landed in the workspace's inbox after ``since`` that its accounts ask to be alerted of.

    ``{"count": entries to show in the browser tab's title, "sound": whether any
    of them asks for the sound}``, by each account's settings for the entry's
    type (``SocialAccount.inbox_alert_settings``); a tag follows the mention's
    settings and a review the comment's. A sound is only made for an entry
    that also notifies, and history filed late does not count.
    """
    alerts = {"count": 0, "sound": False}
    if since is None:
        return alerts
    since = max(since, timezone.now() - ALERT_LOOKBACK)
    arrived = list(
        InboxMessage.objects.for_workspace(workspace_id)
        .filter(created_at__gt=since, received_at__gt=timezone.now() - ALERT_MAX_AGE)
        .values_list("social_account_id", "message_type")[:200]
    )
    if not arrived:
        return alerts
    from apps.social_accounts.models import SocialAccount

    settings_by_account = {
        account.pk: account.inbox_alert_settings
        for account in SocialAccount.objects.for_workspace(workspace_id)
        .filter(pk__in={account_id for account_id, _kind in arrived})
        .only("id", "inbox_alerts")
    }
    kinds = {InboxMessage.MessageType.TAG: "mention", InboxMessage.MessageType.REVIEW: "comment"}
    for account_id, message_type in arrived:
        chosen = settings_by_account.get(account_id, {}).get(kinds.get(message_type, message_type))
        if chosen and chosen["notify"]:
            alerts["count"] += 1
            alerts["sound"] = alerts["sound"] or chosen["sound"]
    return alerts


def cleared_conversations(account) -> dict[tuple, datetime]:
    """The conversations of ``account`` deleted from the inbox: ``(kind, person, post)`` -> ``cleared_at``."""
    return {
        (row.message_type, row.sender, row.post): row.cleared_at
        for row in ClearedConversation.objects.filter(social_account=account)
    }


def is_cleared(message: InboxMessage, cleared: dict[tuple, datetime] | None = None) -> bool:
    """Whether ``message`` (not stored yet) belongs to what the team deleted from the inbox.

    ``cleared`` is ``cleared_conversations`` of its account, for a caller filing
    many messages; without it the conversation is looked up.
    """
    _account, message_type, sender, post = thread_key(message)
    if cleared is None:
        cleared_at = (
            ClearedConversation.objects.filter(
                social_account_id=message.social_account_id, message_type=message_type, sender=sender, post=post
            )
            .values_list("cleared_at", flat=True)
            .first()
        )
    else:
        cleared_at = cleared.get((message_type, sender, post))
    return cleared_at is not None and message.received_at is not None and message.received_at <= cleared_at


def delete_conversations(messages) -> int:
    """Delete from the inbox the whole conversation of each of ``messages``; returns how many went.

    Messages, replies, drafts and notes leave Connekt Flow for good. The
    platform keeps its copy, so each conversation is recorded as cleared up to
    its last message (``ClearedConversation``), which keeps a later poll or a
    late webhook from filing the same messages again.
    """
    from django.db.models import Max

    deleted = 0
    for message in messages:
        with transaction.atomic():
            thread = thread_messages(message)
            last = thread.aggregate(at=Max("received_at"))["at"]
            if last is None:
                # Already gone with an earlier entry of the same conversation.
                continue
            _account, message_type, sender, post = thread_key(message)
            ClearedConversation.objects.update_or_create(
                social_account_id=message.social_account_id,
                message_type=message_type,
                sender=sender[:255],
                post=post[:255],
                defaults={"cleared_at": last},
            )
            InboxMessage.objects.filter(pk__in=list(thread.values_list("pk", flat=True))).delete()
            deleted += 1
    return deleted


def fill_instagram_mention(message_id) -> bool:
    """Fetch the text, author and link of an Instagram mention filed as a placeholder.

    Idempotent: a message that no longer carries the placeholder is left alone,
    so a re-run never overwrites a body a person already read. A refused lookup
    keeps the placeholder, which already tells the team to open the post, and
    is logged — Meta refuses it when comments are off on the post.
    """
    from apps.publisher.engine import _resolve_publish_credentials
    from providers.exceptions import ProviderError
    from providers.instagram import InstagramProvider

    from .sentiment import analyze_sentiment
    from .webhooks import INSTAGRAM_MENTION_PLACEHOLDER

    message = (
        InboxMessage.objects.select_related("social_account")
        .filter(pk=message_id, message_type=InboxMessage.MessageType.MENTION, social_account__platform="instagram")
        .first()
    )
    if not message or message.body != INSTAGRAM_MENTION_PLACEHOLDER:
        return False
    account = message.social_account
    extra = dict(message.extra or {})
    provider = get_provider(account.platform, _resolve_publish_credentials(account))
    if not isinstance(provider, InstagramProvider):
        return False
    try:
        mention = provider.get_mention(
            account.oauth_access_token,
            media_id=str(extra.get("media_id") or ""),
            comment_id=str(extra.get("comment_id") or ""),
        )
    except ProviderError as exc:
        logger.warning("Could not read Instagram mention %s: %s", message.platform_message_id, exc)
        return False
    if not mention["text"]:
        return False

    message.body = mention["text"]
    if message.sentiment_source == InboxMessage.SentimentSource.AUTO:
        message.sentiment = analyze_sentiment(message.body)
    if mention["username"]:
        message.sender_name = mention["username"]
        message.sender_handle = mention["username"]
    if mention["permalink"]:
        extra["permalink"] = mention["permalink"]
    message.extra = extra
    message.save(update_fields=["body", "sentiment", "sender_name", "sender_handle", "extra"])
    return True


# ---------------------------------------------------------------------------
# Conversations: one list entry per person, channel and kind
# ---------------------------------------------------------------------------

# The fields a conversation is keyed on. Direct messages, comments and
# mentions stay apart (the type); comments also stay apart per post, since
# each post is its own public thread.
THREAD_FIELDS = ("social_account_id", "message_type", "thread_sender", "thread_post")


def queue_sender_name(message: InboxMessage) -> None:
    """Ask for the sender's name once a private message filed under their id is committed."""
    from providers.meta_messaging import SENDER_NAME_FIELDS

    if (
        message.message_type != InboxMessage.MessageType.DM
        or message.social_account.platform not in SENDER_NAME_FIELDS
        or not message.sender_handle
        or message.sender_name != message.sender_handle
    ):
        return
    from .tasks import fill_sender_name as task

    message_id = str(message.pk)
    transaction.on_commit(lambda: task(message_id))


def fill_sender_name(message_id) -> bool:
    """Put the person's name on a private message filed under their platform id.

    The Messenger and Instagram message webhooks name the sender only by id, so
    the conversation would read as a number. The name is copied from an earlier
    message of the same person when one has it, and otherwise read from the
    platform; it lands on every message of that person still showing the id,
    and on the contact created from it. Idempotent, and a refused read (Meta
    answers only for a person who wrote to the business, to an app allowed to
    read profiles) leaves the @handle a poll recorded, or the id.
    """
    from apps.contacts.models import Contact
    from apps.contacts.services import contact_for_message
    from apps.publisher.engine import _resolve_publish_credentials
    from providers.meta_messaging import SENDER_NAME_FIELDS

    message = InboxMessage.objects.select_related("social_account").filter(pk=message_id).first()
    if message is None or message.message_type != InboxMessage.MessageType.DM:
        return False
    account = message.social_account
    sender_id = message.sender_handle
    if account.platform not in SENDER_NAME_FIELDS or not sender_id or message.sender_name != sender_id:
        return False

    unnamed = InboxMessage.objects.filter(
        social_account=account, message_type=InboxMessage.MessageType.DM, sender_handle=sender_id
    )
    known = unnamed.exclude(sender_name=sender_id).exclude(sender_name="").order_by("-received_at").first()
    if known is not None:
        name, avatar = known.sender_name, known.sender_avatar_url
    else:
        provider = get_provider(account.platform, _resolve_publish_credentials(account))
        profile = provider.fetch_user_profile(
            account.oauth_access_token, sender_id, fields=SENDER_NAME_FIELDS[account.platform]
        )
        handle = (message.extra or {}).get("sender_username")
        name = str(profile.get("name") or profile.get("username") or handle or "").strip()
        avatar = str(profile.get("profile_pic") or "")
    if not name:
        return False

    fitted = InboxMessage.fit_platform_fields({"sender_name": name, "sender_avatar_url": avatar})
    unnamed.filter(sender_name=sender_id).update(sender_name=fitted["sender_name"])
    if fitted["sender_avatar_url"]:
        unnamed.filter(sender_avatar_url="").update(sender_avatar_url=fitted["sender_avatar_url"])
    contact = contact_for_message(message)
    if contact is not None and contact.name == sender_id:
        Contact.objects.filter(pk=contact.pk, name=sender_id).update(name=fitted["sender_name"][:200])
    return True


def with_thread_key(qs, *, by_post: bool = False):
    """Annotate ``thread_sender`` and ``thread_post`` on inbox messages.

    ``by_post`` blanks ``thread_sender`` on comments, so every comment on a post
    shares one key: the inbox list grouped by post (one entry per post instead
    of one per person and post).
    """
    from django.db.models import Case, CharField, Value, When
    from django.db.models.fields.json import KeyTextTransform
    from django.db.models.functions import Coalesce, NullIf

    sender = Coalesce(NullIf("sender_handle", Value("")), "sender_name")
    if by_post:
        sender = Case(
            When(message_type=InboxMessage.MessageType.COMMENT, then=Value("")),
            default=sender,
            output_field=CharField(),
        )
    return qs.annotate(
        thread_sender=sender,
        thread_post=Case(
            When(
                message_type=InboxMessage.MessageType.COMMENT,
                then=Coalesce(
                    NullIf(KeyTextTransform("stored_post_id", "extra"), Value("")),
                    NullIf(KeyTextTransform("post_id", "extra"), Value("")),
                    Value(""),
                ),
            ),
            default=Value(""),
            output_field=CharField(),
        ),
    )


def latest_per_thread(qs, *, by_post: bool = False):
    """The latest message of each conversation among ``qs``, keyed by ``with_thread_key``."""
    latest_ids = [
        row["id"]
        for row in with_thread_key(qs, by_post=by_post)
        .order_by(*THREAD_FIELDS, "-received_at")
        .distinct(*THREAD_FIELDS)
        .values("id", *THREAD_FIELDS)
    ]
    return with_thread_key(InboxMessage.objects.filter(id__in=latest_ids), by_post=by_post)


def post_comments(workspace_id, social_account_id, post_key: str):
    """Every comment on one post of one account, as the list grouped by post keys it."""
    return with_thread_key(
        InboxMessage.objects.filter(
            workspace_id=workspace_id,
            social_account_id=social_account_id,
            message_type=InboxMessage.MessageType.COMMENT,
        )
    ).filter(thread_post=post_key)


def thread_key(message: InboxMessage) -> tuple:
    """The conversation ``message`` belongs to, as ``THREAD_FIELDS`` values."""
    extra = message.extra or {}
    post = ""
    if message.message_type == InboxMessage.MessageType.COMMENT:
        post = str(extra.get("stored_post_id") or extra.get("post_id") or "")
    return (message.social_account_id, message.message_type, message.sender_handle or message.sender_name, post)


def thread_version(message: InboxMessage) -> str:
    """A token that moves when ``message``'s conversation gains a message or a reply of it changes.

    The open conversation polls it (through ``inbox:message_thread``) to draw
    what arrived since: a new message from the customer, a reply a colleague
    sent, the emoji the customer put on a reply, a message the customer unsent
    or a message or reply a colleague deleted.
    """
    from django.db.models import Count, Max, Q

    messages = thread_messages(message)
    erased = Q()
    for reason in InboxMessage.ERASED_REASONS:
        erased |= Q(**{f"extra__{reason}": True})
    received = messages.aggregate(n=Count("pk"), at=Max("created_at"), erased=Count("pk", filter=erased))
    replied = InboxReply.objects.filter(inbox_message__in=messages.values("pk")).aggregate(
        n=Count("pk"), at=Max("updated_at")
    )
    stamps = (int(side["at"].timestamp() * 1000) if side["at"] else 0 for side in (received, replied))
    return "-".join(str(part) for part in (received["n"], replied["n"], received["erased"], *stamps))


def review_reply_on_google(message: InboxMessage) -> str:
    """The answer a Google review already has that the conversation does not show as a reply.

    ``extra["review_reply"]`` is whatever the profile answered, wherever it
    was written. One sent from this inbox is already a reply bubble, so it is
    left out here.
    """
    answer = str((message.extra or {}).get("review_reply") or "").strip()
    if message.message_type != InboxMessage.MessageType.REVIEW or not answer:
        return ""
    sent = InboxReply.objects.filter(inbox_message=message, status=InboxReply.Status.SENT).values_list(
        "body", flat=True
    )
    return "" if any((body or "").strip() == answer for body in sent) else answer


REVIEWS_URL_TTL = 7 * 24 * 60 * 60


def review_url(message: InboxMessage) -> str:
    """Where a Google review is read on Google: its place's reviews, since a review has no link of its own.

    Read from Google once per profile and cached; "" when Google refused the
    read or the profile has no place on Maps.
    """
    from django.core.cache import cache

    from apps.publisher.engine import _resolve_publish_credentials
    from providers.exceptions import ProviderError

    account = message.social_account
    if message.message_type != InboxMessage.MessageType.REVIEW:
        return ""
    key = f"inbox:reviews-url:{account.id}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        provider = get_provider(account.platform, _resolve_publish_credentials(account))
        url = provider.get_reviews_url(account.fresh_access_token(provider, _REPLY_REFRESH_WINDOW))
    except ProviderError as exc:
        # Only the shortcut is missing; the next opening asks again.
        logger.warning("Reviews link of account %s could not be read: %s", account.id, exc)
        return ""
    cache.set(key, url, REVIEWS_URL_TTL)
    return url


def thread_messages(message: InboxMessage):
    """Every message of ``message``'s conversation, in its workspace."""
    account_id, message_type, sender, post = thread_key(message)
    return with_thread_key(
        InboxMessage.objects.filter(
            workspace_id=message.workspace_id, social_account_id=account_id, message_type=message_type
        )
    ).filter(thread_sender=sender, thread_post=post)


# ---------------------------------------------------------------------------
# The post a comment hangs off
# ---------------------------------------------------------------------------

POST_PREVIEW_TTL = 6 * 60 * 60


def post_preview(message: InboxMessage) -> dict | None:
    """What the entry shows of its post: caption, image, link and origin.

    A post published through Connekt Flow is read locally; a tag or mention shows
    what the sync recorded of the other account's post; a comment's post is read
    from the platform once and cached, so the inbox shows it whoever published
    it. ``{"error": True}`` when the platform refused the read.
    """
    from django.core.cache import cache

    from providers.exceptions import ProviderError

    if message.related_post_id:
        return _local_post_preview(message)
    extra = message.extra or {}
    if message.message_type in (InboxMessage.MessageType.TAG, InboxMessage.MessageType.MENTION):
        # Another account's post: what the sync recorded of it is all there is.
        if not (message.post_url or extra.get("post_image")):
            return None
        return {
            "caption": message.body,
            "image_url": extra.get("post_image") or "",
            "url": message.post_url,
            "product_type": extra.get("post_origin") or "",
        }
    # A YouTube comment names its video in ``video_id``.
    post_id = str(extra.get("stored_post_id") or extra.get("post_id") or extra.get("video_id") or "")
    if message.message_type != InboxMessage.MessageType.COMMENT or not post_id:
        return None
    account = message.social_account
    key = f"inbox:post-preview:{account.id}:{post_id}"
    cached = cache.get(key)
    if cached is not None:
        return cached or None
    from apps.publisher.engine import _resolve_publish_credentials

    raw_id = str(extra.get("post_id") or post_id)
    try:
        provider = get_provider(account.platform, _resolve_publish_credentials(account))
        preview = provider.get_post_preview(account.oauth_access_token, raw_id)
    except ProviderError as exc:
        logger.warning("Post %s of inbox message %s could not be read: %s", raw_id, message.id, exc)
        return {"error": True, "url": message.post_url}
    if preview:
        preview = {**preview, "url": preview.get("url") or message.post_url}
        _remember_post_origin(message, post_id, preview.get("product_type") or "")
    cache.set(key, preview or {}, POST_PREVIEW_TTL)
    return preview


def cached_post_previews(messages) -> dict:
    """``{message.id: preview}`` for the posts of ``messages``, without a platform read.

    The inbox list grouped by post shows each post's caption and picture: posts
    published through Connekt Flow are read locally and the others come from
    the cache ``post_preview`` fills when a comment is opened. A post nobody
    opened yet has no entry, and the list shows it without them.
    """
    from django.core.cache import cache

    previews, keys = {}, {}
    for message in messages:
        if message.related_post_id:
            previews[message.id] = _local_post_preview(message)
            continue
        extra = message.extra or {}
        post_id = str(extra.get("stored_post_id") or extra.get("post_id") or "")
        if message.message_type == InboxMessage.MessageType.COMMENT and post_id:
            keys[f"inbox:post-preview:{message.social_account_id}:{post_id}"] = message.id
    for key, preview in cache.get_many(list(keys)).items():
        if preview:
            previews[keys[key]] = preview
    return previews


def _remember_post_origin(message: InboxMessage, post_id: str, origin: str) -> None:
    """Keep the post's origin on its comments, so the list shows it without a platform read."""
    if not origin:
        return
    comments = InboxMessage.objects.filter(
        workspace_id=message.workspace_id,
        social_account_id=message.social_account_id,
        message_type=InboxMessage.MessageType.COMMENT,
        extra__stored_post_id=post_id,
    )
    for comment in comments:
        if (comment.extra or {}).get("post_origin") == origin:
            continue
        comment.extra = {**(comment.extra or {}), "post_origin": origin}
        comment.save(update_fields=["extra"])


def _local_post_preview(message: InboxMessage) -> dict:
    platform_post = message.related_post
    assert platform_post is not None  # post_preview only calls this with a related post
    post = platform_post.post
    first = post.media_attachments.select_related("media_asset").first()
    image_url = ""
    if first:
        asset = first.media_asset
        image_url = asset.thumbnail.url if asset.thumbnail else ("" if asset.is_video else asset.file.url)
    origin = InboxMessage.FORMAT_ORIGINS.get(platform_post.format, "")
    return {
        "caption": post.caption or "",
        "image_url": image_url,
        "url": message.post_url,
        "product_type": origin,
        "post_id": post.id,
    }


def unread_count(workspace_id) -> int:
    """Unread inbox messages of a workspace: the sidebar badge and the dashboard's summary."""
    return InboxMessage.objects.for_workspace(workspace_id).filter(status=InboxMessage.Status.UNREAD).count()
