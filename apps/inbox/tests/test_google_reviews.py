"""Google Business reviews in the inbox: polled as reviews, answered on the review."""

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

from apps.inbox import services
from apps.inbox.models import InboxMessage, InboxReply
from apps.inbox.tasks import InboxSyncEngine
from apps.social_accounts.models import SocialAccount
from providers.types import InboxMessage as ProviderMessage
from providers.types import OAuthTokens, ReplyResult

pytestmark = pytest.mark.django_db

REVIEW = "accounts/1/locations/11/reviews/r1"


@pytest.fixture
def profile(inbox_workspace):
    return SocialAccount.objects.create(
        workspace=inbox_workspace,
        platform="google_business",
        account_platform_id="locations/11",
        account_name="Glass Shop",
        oauth_access_token="old-token",
        oauth_refresh_token="refresh",
        token_expires_at=timezone.now() + timedelta(hours=1),
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


def _review():
    return ProviderMessage(
        platform_message_id=REVIEW,
        sender_id="",
        sender_name="Dana",
        text="Great service",
        timestamp=timezone.now() - timedelta(minutes=5),
        message_type="review",
        extra={"star_rating": 5, "sender_handle": "", "sender_avatar_url": "https://lh3.example/p.jpg"},
    )


def _poll(account, provider):
    with (
        patch("apps.inbox.tasks.get_provider", return_value=provider),
        patch.object(InboxSyncEngine, "_notify_new_message"),
        patch("apps.automations.tasks.run_automation_for_message") as automation,
    ):
        InboxSyncEngine()._sync_account(account)
    return automation


def test_a_polled_review_is_filed_as_a_review_and_handed_to_the_automations(profile):
    provider = MagicMock()
    provider.get_messages.return_value = [_review()]

    automation = _poll(profile, provider)

    message = InboxMessage.objects.get(social_account=profile)
    assert message.message_type == InboxMessage.MessageType.REVIEW
    assert message.sender_name == "Dana"
    assert message.sender_handle == ""
    assert message.extra["star_rating"] == 5
    assert provider.get_messages.call_args.kwargs["access_token"] == "old-token"
    automation.assert_called_once_with(str(message.id))


def test_a_poll_renews_a_token_about_to_expire_first(profile):
    """Google's token lives an hour; the health check renews far less often than the inbox polls."""
    profile.token_expires_at = timezone.now() + timedelta(minutes=2)
    profile.save(update_fields=["token_expires_at"])
    provider = MagicMock()
    provider.get_messages.return_value = []
    provider.refresh_token.return_value = OAuthTokens(access_token="new-token", expires_in=3600)

    _poll(profile, provider)

    assert provider.get_messages.call_args.kwargs["access_token"] == "new-token"
    profile.refresh_from_db()
    assert profile.oauth_access_token == "new-token"


def test_a_reply_from_the_inbox_goes_to_the_review(profile):
    message = InboxMessage.objects.create(
        workspace=profile.workspace,
        social_account=profile,
        platform_message_id=REVIEW,
        message_type=InboxMessage.MessageType.REVIEW,
        sender_name="Dana",
        body="Great service",
        extra={"star_rating": 5},
        received_at=timezone.now(),
    )
    provider = MagicMock()
    provider.reply_to_comment.return_value = ReplyResult(platform_message_id=f"{REVIEW}/reply")

    with patch("apps.inbox.services.get_provider", return_value=provider):
        reply = services.send_reply(message=message, body="Thank you, Dana!", author=None)

    assert provider.reply_to_comment.call_args.kwargs["comment_id"] == REVIEW
    assert provider.reply_to_comment.call_args.kwargs["text"] == "Thank you, Dana!"
    assert provider.reply_to_message.call_count == 0
    assert reply.status == InboxReply.Status.SENT
