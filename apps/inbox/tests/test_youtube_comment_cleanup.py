"""The YouTube comments stored before the poll filed them per video, without the channel's own."""

import importlib

import pytest
from django.apps import apps as global_apps
from django.utils import timezone

from apps.inbox.models import InboxMessage, InboxReply
from apps.inbox.services import thread_messages
from apps.notifications.models import EventType, Notification
from apps.social_accounts.models import SocialAccount

migration = importlib.import_module("apps.inbox.migrations.0012_youtube_comment_cleanup")

CHANNEL = "UC_channel"


@pytest.fixture
def youtube(inbox_workspace):
    return SocialAccount.objects.create(
        workspace=inbox_workspace, platform="youtube", account_platform_id=CHANNEL, account_name="Channel"
    )


def _comment(account, pid, *, video="vid1", sender="UC_viewer", body="oi", **extra):
    return InboxMessage.objects.create(
        workspace=account.workspace,
        social_account=account,
        platform_message_id=pid,
        message_type="comment",
        sender_name=f"@{sender}",
        sender_handle=sender,
        body=body,
        extra={"video_id": video, "comment_id": pid, **extra},
        received_at=timezone.now(),
    )


def _run():
    migration.tidy_youtube_comments(global_apps, None)


@pytest.mark.django_db
def test_what_the_channel_wrote_goes_with_its_notifications(youtube, user):
    own = _comment(youtube, "own", sender=CHANNEL, parent_id="asked")
    asked = _comment(youtube, "asked")
    notice = _comment(youtube, "yt:video:vid1", sender=CHANNEL, entry_id="yt:video:vid1")
    for message in (own, asked):
        Notification.objects.create(
            user=user, event_type=EventType.choices[0][0], title="t", data={"message_id": str(message.pk)}
        )

    _run()

    assert set(InboxMessage.objects.values_list("pk", flat=True)) == {asked.pk, notice.pk}
    assert list(Notification.objects.values_list("data__message_id", flat=True)) == [str(asked.pk)]


@pytest.mark.django_db
def test_a_reply_to_a_viewer_survives_and_another_platform_is_left_alone(youtube, inbox_account, user):
    asked = _comment(youtube, "asked")
    reply = InboxReply.objects.create(inbox_message=asked, author=user, body="obrigado")
    page_own = InboxMessage.objects.create(
        workspace=inbox_account.workspace,
        social_account=inbox_account,
        platform_message_id="fb-1",
        message_type="comment",
        sender_name="Page",
        sender_handle=inbox_account.account_platform_id,
        body="a &amp; b",
        extra={"video_id": "x", "comment_id": "fb-1"},
        received_at=timezone.now(),
    )

    _run()

    assert InboxReply.objects.filter(pk=reply.pk).exists()
    page_own.refresh_from_db()
    assert page_own.body == "a &amp; b"
    assert "stored_post_id" not in page_own.extra


@pytest.mark.django_db
def test_each_video_becomes_its_own_conversation(youtube):
    first = _comment(youtube, "c1", video="vid1")
    second = _comment(youtube, "c2", video="vid2")
    assert thread_messages(first).count() == 2

    _run()
    _run()

    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.extra["stored_post_id"], second.extra["stored_post_id"]) == ("vid1", "vid2")
    assert first.extra["comment_id"] == "c1"
    assert list(thread_messages(first)) == [first]


@pytest.mark.django_db
def test_html_becomes_text_only_where_the_poll_left_it(youtube):
    html_body = 'profissão..<br>Veja <a href="https://x.test/?a=1&amp;b=2">aqui</a> &lt;3 &quot;ok&quot;'
    polled = _comment(youtube, "polled", body=html_body)
    refreshed = _comment(youtube, "refreshed", body="1 &lt; 2 <b>")
    InboxMessage.objects.filter(pk=refreshed.pk).update(extra={"video_id": "vid1", "parent_id": ""})

    _run()

    polled.refresh_from_db()
    refreshed.refresh_from_db()
    assert polled.body == 'profissão..\nVeja aqui <3 "ok"'
    assert refreshed.body == "1 &lt; 2 <b>"
    assert refreshed.extra["stored_post_id"] == "vid1"
