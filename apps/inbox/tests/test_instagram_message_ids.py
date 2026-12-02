"""One Instagram message, one row: the webhook's id and the poll's id meet."""

import importlib
from datetime import timedelta

import pytest
from django.apps import apps as global_apps
from django.utils import timezone

from apps.inbox.models import InboxMessage, InboxReply, InternalNote
from apps.inbox.webhooks import _handle_facebook_messaging
from apps.social_accounts.models import SocialAccount
from providers.meta_messaging import canonical_instagram_mid

migration = importlib.import_module("apps.inbox.migrations.0011_instagram_message_ids")

# The two ids Meta gave one real message: its webhook ``mid`` and its Graph API ``id``.
WEBHOOK_MID = (
    "bmV3X2lnX2RtX2l0ZAW06MTpJR01lc3NhZA2VJRDoxNzg0MTQwNjEyMzA5ODk1NTozNDAyODIzNjY4NDE3MTAzMDEyNDQyNTgzNjU5MTg1"
    "NDY3NjQxNzc6MzMxMzQ2MTIxMjY1NTkwNDgxNTI3MjYzMjMxNjEyMDI2ODgZD"
)
API_ID = (
    "aWdfZAG1faXRlbToxOklHTWVzc2FnZAUlEOjE3ODQxNDA2MTIzMDk4OTU1OjM0MDI4MjM2Njg0MTcxMDMwMTI0NDI1ODM2NTkxODU0Njc2"
    "NDE3NzozMzEzNDYxMjEyNjU1OTA0ODE1MjcyNjMyMzE2MTIwMjY4OAZDZD"
)


@pytest.fixture
def instagram(inbox_workspace):
    return SocialAccount.objects.create(
        workspace=inbox_workspace, platform="instagram", account_platform_id="17841406123098955", account_name="IG"
    )


def _dm(account, pid, *, minutes_ago, **extra):
    return InboxMessage.objects.create(
        workspace=account.workspace,
        social_account=account,
        platform_message_id=pid,
        message_type="dm",
        sender_name="Cust",
        sender_handle="cust",
        body="ola",
        extra={"sender_id": "cust", **extra},
        received_at=timezone.now() - timedelta(minutes=minutes_ago),
    )


def test_the_webhook_id_becomes_the_api_id_and_anything_else_is_left_alone():
    assert canonical_instagram_mid(WEBHOOK_MID) == API_ID
    assert canonical_instagram_mid(API_ID) == API_ID
    for other in ("m_AbCdEf-123", "", "not base64 !", "wamid.HBgM"):
        assert canonical_instagram_mid(other) == other


@pytest.mark.django_db
def test_a_webhook_message_is_filed_under_the_id_the_poll_brings(instagram):
    event = {
        "sender": {"id": "cust"},
        "recipient": {"id": instagram.account_platform_id},
        "timestamp": int(timezone.now().timestamp() * 1000),
        "message": {"mid": WEBHOOK_MID, "text": "ola"},
    }

    _handle_facebook_messaging(instagram, event)
    _handle_facebook_messaging(instagram, {**event, "message": {"mid": WEBHOOK_MID, "is_deleted": True}})

    message = InboxMessage.objects.get()
    assert message.platform_message_id == API_ID
    assert message.erased_reason == InboxMessage.ERASED_BY_SENDER


@pytest.mark.django_db
def test_the_migration_merges_a_pair_and_renames_a_message_filed_once(instagram):
    kept = _dm(instagram, WEBHOOK_MID, minutes_ago=10)
    twin = _dm(instagram, API_ID, minutes_ago=10, team_reaction="❤️")
    reply = InboxReply.objects.create(inbox_message=twin, body="answer", status=InboxReply.Status.SENT)
    note = InternalNote.objects.create(inbox_message=twin, body="note")
    child = _dm(instagram, "child-1", minutes_ago=5)
    InboxMessage.objects.filter(pk=child.pk).update(parent_message=twin)
    other_webhook = WEBHOOK_MID.replace("MDI2ODgZD", "MDI2ODkZD")
    alone = _dm(instagram, other_webhook, minutes_ago=3)
    messenger = _dm(
        SocialAccount.objects.create(
            workspace=instagram.workspace, platform="facebook", account_platform_id="page-9", account_name="FB"
        ),
        "m_untouched",
        minutes_ago=1,
    )

    migration.merge_instagram_ids(global_apps, None)
    migration.merge_instagram_ids(global_apps, None)

    assert not InboxMessage.objects.filter(pk=twin.pk).exists()
    kept.refresh_from_db()
    assert kept.platform_message_id == API_ID
    assert kept.extra["team_reaction"] == "❤️"
    assert InboxReply.objects.get(pk=reply.pk).inbox_message_id == kept.pk
    assert InternalNote.objects.get(pk=note.pk).inbox_message_id == kept.pk
    assert InboxMessage.objects.get(pk=child.pk).parent_message_id == kept.pk
    alone.refresh_from_db()
    assert alone.platform_message_id == canonical_instagram_mid(other_webhook) != other_webhook
    messenger.refresh_from_db()
    assert messenger.platform_message_id == "m_untouched"


@pytest.mark.django_db
def test_a_poll_does_not_take_back_the_name_and_picture_the_profile_gave(instagram):
    from types import SimpleNamespace
    from unittest.mock import patch

    from apps.inbox.tasks import InboxSyncEngine

    named = _dm(instagram, API_ID, minutes_ago=5)
    InboxMessage.objects.filter(pk=named.pk).update(
        sender_name="Robison F. Borges", sender_avatar_url="https://cdn.example/r.jpg"
    )
    unnamed = _dm(instagram, "other-id", minutes_ago=4)
    InboxMessage.objects.filter(pk=unnamed.pk).update(sender_name="cust")

    def poll(pid):
        return SimpleNamespace(
            platform_message_id=pid,
            sender_name="cust",
            sender_id="cust",
            text="ola",
            message_type="dm",
            timestamp=named.received_at,
            extra={"sender_id": "cust", "sender_username": "robison.sevenclick"},
        )

    with patch.object(InboxSyncEngine, "_notify_new_message"):
        engine = InboxSyncEngine()
        engine._upsert_message(instagram, poll(API_ID))
        engine._upsert_message(instagram, poll("other-id"))

    named.refresh_from_db()
    assert (named.sender_name, named.sender_avatar_url) == ("Robison F. Borges", "https://cdn.example/r.jpg")
    assert named.extra["sender_username"] == "robison.sevenclick"
    unnamed.refresh_from_db()
    assert unnamed.sender_name == "cust"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        ({"name": "Robison F. Borges", "username": "robison.sevenclick"}, "Robison F. Borges"),
        ({}, "robison.sevenclick"),
    ],
)
def test_a_polled_message_is_named_from_the_profile_and_by_its_handle_as_a_last_resort(instagram, profile, expected):
    from unittest.mock import patch

    from apps.inbox import services
    from providers.instagram import InstagramProvider

    message = _dm(instagram, API_ID, minutes_ago=5, sender_username="robison.sevenclick")
    InboxMessage.objects.filter(pk=message.pk).update(sender_name="cust")

    with patch.object(InstagramProvider, "fetch_user_profile", return_value=profile):
        services.fill_sender_name(str(message.pk))

    message.refresh_from_db()
    assert message.sender_name == expected


@pytest.mark.django_db
def test_a_reply_never_calls_a_person_by_the_id_their_message_is_filed_under(instagram):
    unnamed = _dm(instagram, "dm-1", minutes_ago=3)
    InboxMessage.objects.filter(pk=unnamed.pk).update(sender_name="cust")
    unnamed.refresh_from_db()
    assert unnamed.spoken_sender_name == ""

    unnamed.extra = {**unnamed.extra, "sender_username": "robison.sevenclick"}
    assert unnamed.spoken_sender_name == "robison.sevenclick"

    unnamed.sender_name = "Robison F. Borges"
    assert unnamed.spoken_sender_name == "Robison F. Borges"

    comment = InboxMessage(message_type="comment", sender_name="ana.lima", sender_handle="ana.lima")
    assert comment.spoken_sender_name == "ana.lima"
