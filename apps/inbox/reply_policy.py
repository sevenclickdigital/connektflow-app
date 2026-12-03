"""Send eligibility shared by inbox UI, REST and MCP."""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.credentials.models import resolve_platform_credentials
from providers.meta_messaging import META_DM_PLATFORMS, enabled, message_timestamp, resolve_recipient_id

from .models import InboxMessage

WEB_INBOX = "web_inbox"
PROGRAMMATIC = "programmatic"


def recipient_id(message):
    return resolve_recipient_id(message.extra) or message.sender_handle


def verified_timestamp(extra, received_at):
    extra = extra or {}
    if "platform_timestamp" in extra:
        return message_timestamp(extra["platform_timestamp"])
    if "timestamp" in extra:
        return message_timestamp(extra["timestamp"])
    # Historical polls stored the API's created_time in received_at. Legacy
    # webhook records without a timestamp cannot prove when the customer wrote.
    if extra.get("conversation_id") and extra.get("sender_id") and "message" not in extra:
        return received_at
    return None


def reply_eligibility(message, *, origin=PROGRAMMATIC, actor=None, credentials=None, now=None, replace=False):
    """Whether ``message`` can be answered now, and under which reply window.

    ``replace`` is a person's decision to rewrite the answer a Google review
    already has, which nothing else may overwrite.
    """
    result = {
        "can_send": True,
        "reason": "",
        "window": "unrestricted",
        "standard_reply_until": None,
        "human_reply_until": None,
        "human_agent": False,
        # A WhatsApp template goes out with the window open or closed.
        "can_send_template": False,
        # The answer a Google review already has, which only a person may rewrite.
        "current_reply": "",
    }
    account = message.social_account
    if message.message_type == InboxMessage.MessageType.TAG:
        result.update(can_send=False, window="unavailable")
        result["reason"] = _("Instagram doesn't let a business reply to a post it was only tagged in.")
        return result
    current_reply = str((message.extra or {}).get("review_reply") or "").strip()
    if message.message_type == InboxMessage.MessageType.REVIEW and current_reply and not replace:
        # A second answer would replace the one the customer already reads.
        result.update(can_send=False, window="unavailable", current_reply=current_reply)
        result["reason"] = _("This review was already answered on Google, and a review holds a single reply.")
        return result
    if message.message_type == "dm" and account.platform == "whatsapp":
        return _whatsapp_eligibility(message, result, now=now)
    if message.message_type != "dm" or account.platform not in META_DM_PLATFORMS:
        return result
    result.update(can_send=False, window="unavailable")

    def blocked(reason):
        result["reason"] = reason
        return result

    if account.needs_reconnect or not account.oauth_access_token:
        return blocked(_("Reconnect this account before sending DMs."))
    if account.instagram_dm_permission_request_disabled:
        return blocked(
            _("Instagram DM access is unavailable for this connection. Contact your administrator to enable it.")
        )
    if account.messaging_access is False:
        return blocked(_("Grant messaging access on the linked Facebook Page, then reconnect this account."))
    scope = {
        "facebook": "pages_messaging",
        "instagram": "instagram_manage_messages",
        "instagram_login": "instagram_business_manage_messages",
    }[account.platform]
    if scope in account.missing_scopes:
        return blocked(_("Reconnect this account and grant its messaging permission."))
    if account.platform == "instagram" and not account.webhook_target_id:
        return blocked(_("Reconnect Instagram to obtain its linked Page and Page token."))
    recipient = recipient_id(message)
    if not recipient:
        return blocked(_("The original message is missing its sender ID."))
    if recipient in {str(account.account_platform_id), str(account.webhook_target_id)}:
        return blocked(_("This activity was authored by the business rather than a customer."))
    now = now or timezone.now()
    candidates = (
        InboxMessage.objects.filter(
            social_account=account,
            message_type="dm",
        )
        .filter(
            Q(sender_handle=recipient)
            | Q(extra__recipient_id=recipient)
            | Q(extra__sender_id=recipient)
            | Q(extra__sender__id=recipient)
            | Q(extra__from__id=recipient)
        )
        .filter(Q(received_at__gte=now - timedelta(days=7)) | Q(pk=message.pk))
        .values("received_at", "extra")
    )
    stamps = []
    for candidate in candidates:
        extra = candidate["extra"] or {}
        raw = extra.get("message")
        if not isinstance(raw, dict):
            # A comment webhook keeps the comment's text under ``message``.
            raw = {}
        if extra.get("is_echo") or raw.get("is_echo") or extra.get("is_deleted") or raw.get("is_deleted"):
            continue
        stamp = verified_timestamp(extra, candidate["received_at"])
        if stamp and stamp <= now:
            stamps.append(stamp)
    if not stamps:
        return blocked(_("The customer message time could not be verified. Wait for a new message before replying."))
    latest = max(stamps)
    standard_until = latest + timedelta(hours=24)
    human_until = latest + timedelta(days=7)
    result.update(standard_reply_until=standard_until, human_reply_until=human_until)
    if now < standard_until:
        result.update(can_send=True, window="standard")
        return result
    if now >= human_until:
        result["window"] = "expired"
        return blocked(_("The seven-day reply window has closed. Wait for a new customer message."))
    result["window"] = "human_agent"
    if origin != WEB_INBOX or not actor or not actor.is_authenticated:
        return blocked(
            _("The 24-hour reply window has closed. A person must review and send this reply from the web inbox.")
        )
    if credentials is None:
        credentials = resolve_platform_credentials(account.platform, account.workspace.organization_id)
    if not enabled(credentials.get("human_agent_enabled")):
        return blocked(
            _(
                "Human Agent access is not enabled for this Meta app. An administrator must enable it after Meta approval."
            )
        )
    result.update(can_send=True, human_agent=True)
    return result


def _whatsapp_eligibility(message, result, *, now=None):
    """WhatsApp's customer service window: free-form text only within 24 hours.

    The window opens with each message the customer sends and there is no
    human-agent extension: past it, WhatsApp delivers only approved templates.
    ``received_at`` of a WhatsApp message is the platform's own timestamp
    (see ``inbox.webhooks._upsert_whatsapp_message``).
    """
    from django.db.models import Max

    account = message.social_account
    result.update(can_send=False, window="unavailable")
    if account.needs_reconnect or not account.oauth_access_token:
        result["reason"] = _("Reconnect this WhatsApp number before replying.")
        return result
    recipient = recipient_id(message)
    if not recipient:
        result["reason"] = _("The original message is missing the customer's number.")
        return result
    latest = (
        InboxMessage.objects.filter(social_account=account, message_type="dm", sender_handle=recipient)
        .aggregate(latest=Max("received_at"))
        .get("latest")
    )
    now = now or timezone.now()
    if latest is None or latest > now:
        latest = message.received_at
    until = latest + timedelta(hours=24)
    result.update(standard_reply_until=until, can_send_template=True)
    if now < until:
        result.update(can_send=True, window="standard")
        return result
    result["window"] = "expired"
    result["reason"] = _(
        "More than 24 hours have passed since the customer last wrote. "
        "WhatsApp only delivers approved template messages until they write again."
    )
    return result
