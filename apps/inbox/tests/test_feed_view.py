"""The inbox page: filters, sort, entry details and the actions that redraw them."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.composer.models import PlatformPost, Post
from apps.inbox.models import InboxMessage
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace


@pytest.fixture
def member_client(client, inbox_workspace, org_owner, user):
    WorkspaceMembership.objects.create(
        user=user, workspace=inbox_workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    client.force_login(user)
    return client


def _feed(workspace):
    return reverse("inbox:feed", kwargs={"workspace_id": workspace.id})


def _message(workspace, account, pid, *, hours_ago, related_post=None, **fields):
    return InboxMessage.objects.create(
        workspace=workspace,
        social_account=account,
        platform_message_id=pid,
        sender_name=pid,
        body=f"body {pid}",
        received_at=timezone.now() - timedelta(hours=hours_ago),
        related_post=related_post,
        **fields,
    )


def _platform_post(workspace, account, fmt):
    post = Post.objects.create(workspace=workspace, caption=f"{fmt} caption")
    return PlatformPost.objects.create(
        post=post, social_account=account, format=fmt, status=PlatformPost.Status.PUBLISHED
    )


@pytest.mark.django_db
class TestFeedFilters:
    def test_the_type_buttons_count_unread_entries_under_the_channel(
        self, member_client, inbox_workspace, inbox_account
    ):
        instagram = SocialAccount.objects.create(
            workspace=inbox_workspace, platform="instagram", account_platform_id="ig-1", account_name="IG"
        )
        _message(inbox_workspace, inbox_account, "dm-1", hours_ago=1, message_type="dm")
        _message(inbox_workspace, inbox_account, "dm-read", hours_ago=1, message_type="dm", status="open")
        _message(inbox_workspace, inbox_account, "c-1", hours_ago=1, message_type="comment")
        _message(inbox_workspace, instagram, "c-ig", hours_ago=1, message_type="comment")
        url = _feed(inbox_workspace)

        response = member_client.get(url, {"platform": "facebook", "type": "dm"}, HTTP_HX_REQUEST="true")

        # The counts ignore the type picked, so every button keeps its number.
        assert response.context["type_counts"] == {"dm": 1, "comment": 1, "mention": 0, "review": 0}
        assert response.context["total"] == 2
        assert 'id="inbox-type-counts"' in response.content.decode()

    def test_oldest_first(self, member_client, inbox_workspace, inbox_account):
        newer = _message(inbox_workspace, inbox_account, "newer", hours_ago=1)
        older = _message(inbox_workspace, inbox_account, "older", hours_ago=5)
        url = _feed(inbox_workspace)

        response = member_client.get(url, {"sort": "oldest"}, HTTP_HX_REQUEST="true")

        assert [m.id for m in response.context["inbox_messages"]] == [older.id, newer.id]

    def test_one_platform_button_per_connected_platform(self, member_client, inbox_workspace, inbox_account):
        SocialAccount.objects.create(
            workspace=inbox_workspace,
            platform="facebook",
            account_platform_id="page-2",
            account_name="Second page",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        url = _feed(inbox_workspace)

        response = member_client.get(url)

        assert response.content.decode().count("filterPlatform('facebook')") == 1

    def test_another_workspaces_entries_are_not_listed(
        self, member_client, inbox_workspace, inbox_account, organization
    ):
        other = Workspace.objects.create(name="Other", organization=organization)
        other_account = SocialAccount.objects.create(
            workspace=other, platform="facebook", account_platform_id="page-x", account_name="X"
        )
        _message(other, other_account, "foreign", hours_ago=1)
        url = _feed(inbox_workspace)

        response = member_client.get(url, HTTP_HX_REQUEST="true")

        assert response.context["total"] == 0

    def test_the_menu_has_no_whatsapp_shortcut(self, member_client, inbox_workspace):
        url = _feed(inbox_workspace)

        page = member_client.get(url).content.decode()

        assert "?platform=whatsapp" not in page


@pytest.mark.django_db
class TestEntryActions:
    def test_changing_the_sentiment_redraws_the_entry(self, member_client, inbox_workspace, inbox_message):
        url = reverse(
            "inbox:change_sentiment", kwargs={"workspace_id": inbox_workspace.id, "message_id": inbox_message.id}
        )

        response = member_client.post(url, {"sentiment": "negative"})

        assert response.status_code == 200
        assert 'class="inbox-details"' in response.content.decode()
        inbox_message.refresh_from_db()
        assert inbox_message.sentiment == "negative"
        assert inbox_message.sentiment_source == InboxMessage.SentimentSource.MANUAL

    def test_bulk_action_answers_without_a_list(self, member_client, inbox_workspace, inbox_message):
        url = reverse("inbox:bulk_action", kwargs={"workspace_id": inbox_workspace.id})

        response = member_client.post(url, {"message_ids": str(inbox_message.id), "action": "resolve"})

        assert response.status_code == 204
        inbox_message.refresh_from_db()
        assert inbox_message.status == InboxMessage.Status.RESOLVED

    def test_a_conversation_is_marked_as_unread_from_its_menu(self, member_client, inbox_workspace, inbox_message):
        inbox_message.status = InboxMessage.Status.OPEN
        inbox_message.save(update_fields=["status"])
        url = reverse("inbox:bulk_action", kwargs={"workspace_id": inbox_workspace.id})

        response = member_client.post(url, {"message_ids": str(inbox_message.id), "action": "mark_unread"})

        assert response.status_code == 204
        inbox_message.refresh_from_db()
        assert inbox_message.status == InboxMessage.Status.UNREAD

    def test_the_entry_shows_its_post(self, member_client, inbox_workspace, inbox_account):
        message = _message(
            inbox_workspace,
            inbox_account,
            "on-reel",
            hours_ago=1,
            related_post=_platform_post(inbox_workspace, inbox_account, "reel"),
            extra={"post_permalink_url": "https://www.instagram.com/reel/abc/"},
        )
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})

        body = member_client.get(url, HTTP_HX_REQUEST="true").content.decode()

        assert "reel caption" in body
        assert 'href="https://www.instagram.com/reel/abc/"' in body


@pytest.mark.django_db
class TestConversations:
    def test_one_entry_per_person_and_kind(self, member_client, inbox_workspace, inbox_account):
        old = _message(inbox_workspace, inbox_account, "dm-a", hours_ago=5, message_type="dm", sender_handle="ana")
        new = _message(inbox_workspace, inbox_account, "dm-b", hours_ago=1, message_type="dm", sender_handle="ana")
        comment = _message(
            inbox_workspace, inbox_account, "c-a", hours_ago=2, message_type="comment", sender_handle="ana"
        )

        response = member_client.get(_feed(inbox_workspace), HTTP_HX_REQUEST="true")

        entries = response.context["inbox_messages"]
        assert [m.id for m in entries] == [new.id, comment.id]
        assert entries[0].thread_count == 2
        assert entries[0].thread_unread == 2
        assert old.id not in [m.id for m in entries]

    def test_comments_on_different_posts_stay_apart(self, member_client, inbox_workspace, inbox_account):
        for pid, post in (("c1", "p1"), ("c2", "p2")):
            _message(
                inbox_workspace,
                inbox_account,
                pid,
                hours_ago=1,
                message_type="comment",
                sender_handle="ana",
                extra={"post_id": post},
            )

        response = member_client.get(_feed(inbox_workspace), HTTP_HX_REQUEST="true")

        assert response.context["total"] == 2

    def test_opening_the_entry_shows_and_reads_the_whole_conversation(
        self, member_client, inbox_workspace, inbox_account
    ):
        old = _message(inbox_workspace, inbox_account, "dm-a", hours_ago=5, message_type="dm", sender_handle="ana")
        new = _message(inbox_workspace, inbox_account, "dm-b", hours_ago=1, message_type="dm", sender_handle="ana")
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": new.id})

        body = member_client.get(url, HTTP_HX_REQUEST="true").content.decode()

        assert "body dm-a" in body
        old.refresh_from_db()
        assert old.status == InboxMessage.Status.OPEN

    def test_resolving_resolves_the_conversation(self, member_client, inbox_workspace, inbox_account):
        old = _message(inbox_workspace, inbox_account, "dm-a", hours_ago=5, message_type="dm", sender_handle="ana")
        new = _message(inbox_workspace, inbox_account, "dm-b", hours_ago=1, message_type="dm", sender_handle="ana")
        other = _message(inbox_workspace, inbox_account, "dm-c", hours_ago=1, message_type="dm", sender_handle="bob")
        url = reverse("inbox:change_status", kwargs={"workspace_id": inbox_workspace.id, "message_id": new.id})

        member_client.post(url, {"status": "resolved"})

        statuses = dict(InboxMessage.objects.values_list("id", "status"))
        assert statuses[old.id] == statuses[new.id] == "resolved"
        assert statuses[other.id] == "unread"


@pytest.mark.django_db
class TestPostPreview:
    def _comment(self, workspace, account):
        return _message(
            workspace,
            account,
            "c-1",
            hours_ago=1,
            message_type="comment",
            extra={"post_id": "123_456", "stored_post_id": "456"},
        )

    def test_a_youtube_comment_opens_with_its_video(self, member_client, inbox_workspace):
        from unittest import mock

        from django.core.cache import cache

        cache.clear()
        account = SocialAccount.objects.create(
            workspace=inbox_workspace,
            platform="youtube",
            account_platform_id="UC-1",
            account_name="FireGlass",
            oauth_access_token="tok",
        )
        message = _message(
            inbox_workspace, account, "yt-1", hours_ago=1, message_type="comment", extra={"video_id": "vid1"}
        )
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})
        preview = {
            "caption": "Vidraria de laboratório",
            "image_url": "https://i.ytimg.com/vi/vid1/mqdefault.jpg",
            "url": "https://www.youtube.com/watch?v=vid1",
            "product_type": "",
        }

        with mock.patch("providers.youtube.YouTubeProvider.get_post_preview", return_value=preview) as read:
            page = member_client.get(url, HTTP_HX_REQUEST="true").content.decode()

        read.assert_called_once_with("tok", "vid1")
        assert "Vidraria de laboratório" in page
        assert 'href="https://www.youtube.com/watch?v=vid1"' in page
        assert "YouTube · FireGlass" in page

    def test_a_post_published_elsewhere_is_read_from_the_platform_once(
        self, member_client, inbox_workspace, inbox_account
    ):
        from unittest import mock

        from django.core.cache import cache

        cache.clear()
        message = self._comment(inbox_workspace, inbox_account)
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})
        preview = {
            "caption": "Catálogo Online",
            "image_url": "https://cdn/x.jpg",
            "url": "https://fb/p",
            "product_type": "feed",
        }

        with mock.patch("providers.facebook.FacebookProvider.get_post_preview", return_value=preview) as read:
            first = member_client.get(url, HTTP_HX_REQUEST="true").content.decode()
            member_client.get(url, HTTP_HX_REQUEST="true")

        assert "Catálogo Online" in first
        assert 'src="https://cdn/x.jpg"' in first
        read.assert_called_once_with("tok", "123_456")

    def test_a_refused_read_says_so(self, member_client, inbox_workspace, inbox_account):
        from unittest import mock

        from django.core.cache import cache

        from providers.exceptions import APIError

        cache.clear()
        message = self._comment(inbox_workspace, inbox_account)
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})

        with mock.patch(
            "providers.facebook.FacebookProvider.get_post_preview", side_effect=APIError("nope", platform="facebook")
        ):
            response = member_client.get(url, HTTP_HX_REQUEST="true")

        assert response.status_code == 200
        assert response.context["post_preview"]["error"] is True


@pytest.mark.django_db
class TestChat:
    def test_the_conversation_reads_as_a_chat_in_order(self, member_client, inbox_workspace, inbox_account, user):
        from apps.inbox.models import InboxReply, InternalNote

        first = _message(inbox_workspace, inbox_account, "dm-a", hours_ago=3, message_type="dm", sender_handle="ana")
        InboxReply.objects.create(
            inbox_message=first,
            author=user,
            body="our answer",
            status=InboxReply.Status.SENT,
            sent_at=timezone.now() - timedelta(hours=2),
        )
        last = _message(inbox_workspace, inbox_account, "dm-b", hours_ago=1, message_type="dm", sender_handle="ana")
        InternalNote.objects.create(inbox_message=last, author=user, body="team only")
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": last.id})

        response = member_client.get(url, HTTP_HX_REQUEST="true")

        chat = response.context["chat"]
        assert [item["kind"] for item in chat] == ["in", "out", "in", "note"]
        assert chat[0]["day"]  # the first bubble opens its day
        assert chat[1]["tail"] and not chat[3].get("day")
        body = response.content.decode()
        assert body.index("body dm-a") < body.index("our answer") < body.index("body dm-b") < body.index("team only")


@pytest.mark.django_db
class TestOrigin:
    def test_each_entry_shows_its_posts_origin(self, member_client, inbox_workspace, inbox_account):
        instagram = SocialAccount.objects.create(
            workspace=inbox_workspace, platform="instagram", account_platform_id="ig-1", account_name="IG"
        )
        _message(
            inbox_workspace,
            instagram,
            "on-reel",
            hours_ago=1,
            message_type="comment",
            extra={"post_id": "m1", "stored_post_id": "m1", "post_origin": "reel"},
        )

        body = member_client.get(_feed(inbox_workspace), HTTP_HX_REQUEST="true").content.decode()

        assert "Reels" in body

    def test_reading_the_post_keeps_its_origin_on_the_comments(self, member_client, inbox_workspace):
        from unittest import mock

        from django.core.cache import cache

        cache.clear()
        instagram = SocialAccount.objects.create(
            workspace=inbox_workspace,
            platform="instagram",
            account_platform_id="ig-1",
            account_name="IG",
            oauth_access_token="tok",
        )
        opened = _message(
            inbox_workspace,
            instagram,
            "c1",
            hours_ago=1,
            message_type="comment",
            sender_handle="ana",
            extra={"post_id": "m1", "stored_post_id": "m1"},
        )
        sibling = _message(
            inbox_workspace,
            instagram,
            "c2",
            hours_ago=2,
            message_type="comment",
            sender_handle="bia",
            extra={"post_id": "m1", "stored_post_id": "m1"},
        )
        preview = {"caption": "x", "image_url": "", "url": "https://ig/p", "product_type": "story"}
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": opened.id})

        with mock.patch("providers.instagram.InstagramProvider.get_post_preview", return_value=preview):
            member_client.get(url, HTTP_HX_REQUEST="true")

        sibling.refresh_from_db()
        assert sibling.extra["post_origin"] == "story"


@pytest.mark.django_db
class TestTagPost:
    def test_a_tag_shows_the_post_it_came_from_without_a_platform_read(self, member_client, inbox_workspace):
        from unittest import mock

        instagram = SocialAccount.objects.create(
            workspace=inbox_workspace, platform="instagram", account_platform_id="ig-1", account_name="IG"
        )
        tag = _message(
            inbox_workspace,
            instagram,
            "tag_1",
            hours_ago=1,
            message_type="tag",
            sender_handle="webdelivery.app",
            extra={
                "media_id": "1",
                "permalink": "https://www.instagram.com/p/abc/",
                "post_image": "https://cdn/tag.jpg",
                "post_origin": "feed",
            },
        )
        url = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": tag.id})

        with mock.patch("providers.instagram.InstagramProvider.get_post_preview") as read:
            body = member_client.get(url, HTTP_HX_REQUEST="true").content.decode()

        read.assert_not_called()
        assert 'src="https://cdn/tag.jpg"' in body
        assert 'href="https://www.instagram.com/p/abc/"' in body


@pytest.mark.django_db
class TestGroupByPost:
    def _comments(self, workspace, account):
        for pid, handle, post, hours in (
            ("c1", "ana", "p1", 3),
            ("c2", "bia", "p1", 2),
            ("c3", "ana", "p2", 1),
        ):
            _message(
                workspace,
                account,
                pid,
                hours_ago=hours,
                message_type="comment",
                sender_handle=handle,
                extra={"post_id": post},
            )

    def _post_url(self, workspace, account):
        return reverse("inbox:post_comments", kwargs={"workspace_id": workspace.id, "account_id": account.id})

    def test_comments_come_one_entry_per_post_and_the_choice_is_remembered(
        self, member_client, inbox_workspace, inbox_account
    ):
        self._comments(inbox_workspace, inbox_account)
        dm = _message(inbox_workspace, inbox_account, "dm", hours_ago=4, message_type="dm", sender_handle="ana")

        grouped = member_client.get(_feed(inbox_workspace), {"group": "post"}, HTTP_HX_REQUEST="true")
        again = member_client.get(_feed(inbox_workspace), HTTP_HX_REQUEST="true")
        by_person = member_client.get(_feed(inbox_workspace), {"group": "person"}, HTTP_HX_REQUEST="true")

        rows = {(m.thread_post, m.thread_count, m.is_post_group) for m in grouped.context["inbox_messages"]}
        assert rows == {("p1", 2, True), ("p2", 1, True), ("", 1, False)}
        assert dm.id in {m.id for m in grouped.context["inbox_messages"]}
        assert again.context["group"] == "post"
        assert by_person.context["total"] == 4

    def test_the_post_lists_its_comments_and_reads_them(self, member_client, inbox_workspace, inbox_account):
        from unittest import mock

        from django.core.cache import cache

        cache.clear()
        self._comments(inbox_workspace, inbox_account)
        url = self._post_url(inbox_workspace, inbox_account)

        with mock.patch("providers.facebook.FacebookProvider.get_post_preview", return_value={"caption": "Launch"}):
            response = member_client.get(url, {"post": "p1"}, HTTP_HX_REQUEST="true")

        assert [c.platform_message_id for c in response.context["comments"]] == ["c2", "c1"]
        assert "Launch" in response.content.decode()
        assert set(
            InboxMessage.objects.filter(platform_message_id__in=["c1", "c2"]).values_list("status", flat=True)
        ) == {InboxMessage.Status.OPEN}
        assert InboxMessage.objects.get(platform_message_id="c3").status == InboxMessage.Status.UNREAD

    def test_unanswered_leaves_out_the_comments_with_a_sent_reply(self, member_client, inbox_workspace, inbox_account):
        from apps.inbox.models import InboxReply

        self._comments(inbox_workspace, inbox_account)
        answered = InboxMessage.objects.get(platform_message_id="c2")
        InboxReply.objects.create(inbox_message=answered, body="Thanks", status=InboxReply.Status.SENT)
        url = self._post_url(inbox_workspace, inbox_account)

        rows = member_client.get(url, {"post": "p1", "show": "unanswered", "rows": "1"}).context["comments"]

        assert [c.platform_message_id for c in rows] == ["c1"]

    def test_another_workspaces_post_is_not_found(self, member_client, inbox_workspace, organization):
        other = Workspace.objects.create(organization=organization, name="Other")
        account = SocialAccount.objects.create(
            workspace=other, platform="facebook", account_platform_id="pg-x", account_name="X"
        )
        _message(other, account, "c-x", hours_ago=1, message_type="comment", extra={"post_id": "p1"})

        url = reverse("inbox:post_comments", kwargs={"workspace_id": inbox_workspace.id, "account_id": account.id})

        response = member_client.get(url, {"post": "p1"})

        assert response.status_code == 404


@pytest.mark.django_db
class TestDeleteMessage:
    def _dm(self, workspace, account, pid="dm-1", **fields):
        extra = {"sender_id": "cust", "attachments": [{"type": "image", "url": "https://cdn.example/a.jpg"}]}
        extra["message"] = {"mid": pid, "text": f"body {pid}", "attachments": [{"type": "image"}]}
        return _message(workspace, account, pid, hours_ago=1, message_type="dm", extra=extra, **fields)

    def _url(self, message, workspace=None):
        return reverse(
            "inbox:delete_message",
            kwargs={"workspace_id": (workspace or message.workspace).id, "message_id": message.id},
        )

    def test_the_content_is_erased_and_the_conversation_says_so(self, member_client, inbox_workspace, inbox_account):
        from apps.inbox import services

        message = self._dm(inbox_workspace, inbox_account)
        before = services.thread_version(message)
        detail = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})
        assert self._url(message) in member_client.get(detail).content.decode()

        response = member_client.post(self._url(message), {"open": str(message.id)})

        assert response.status_code == 200
        assert response["HX-Trigger"] == "inboxMessageErased"
        page = response.content.decode()
        assert [item["obj"].erased_reason for item in response.context["chat"]] == ["is_removed"]
        assert self._url(message) not in page
        assert "body dm-1" not in page
        message.refresh_from_db()
        assert message.body == ""
        assert message.extra["is_removed"] is True
        assert message.extra["attachments"] == []
        assert message.extra["message"] == {"mid": "dm-1"}
        assert services.thread_version(message) != before

    def test_a_poll_does_not_bring_the_content_back(self, inbox_workspace, inbox_account):
        from types import SimpleNamespace
        from unittest.mock import patch

        from apps.inbox import services
        from apps.inbox.tasks import InboxSyncEngine

        message = self._dm(inbox_workspace, inbox_account)
        services.delete_message(message)
        poll = SimpleNamespace(
            platform_message_id="dm-1",
            sender_name="dm-1",
            sender_id="cust",
            text="body dm-1",
            message_type="dm",
            timestamp=message.received_at,
            extra={"sender_id": "cust", "attachments": [{"type": "image", "url": "https://cdn.example/a.jpg"}]},
        )

        with patch.object(InboxSyncEngine, "_notify_new_message"):
            InboxSyncEngine()._upsert_message(inbox_account, poll)

        message.refresh_from_db()
        assert message.body == ""
        assert message.extra["attachments"] == []
        assert message.extra["is_removed"] is True

    def test_a_comment_is_left_alone(self, member_client, inbox_workspace, inbox_account):
        comment = _message(inbox_workspace, inbox_account, "c-1", hours_ago=1, message_type="comment")

        response = member_client.post(self._url(comment))

        assert response.status_code == 204
        assert "showToast" in response["HX-Trigger"]
        comment.refresh_from_db()
        assert comment.body == "body c-1"

    def test_a_viewer_cannot_delete(self, client, inbox_workspace, inbox_account, org_owner, user):
        WorkspaceMembership.objects.create(
            user=user, workspace=inbox_workspace, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
        )
        client.force_login(user)
        message = self._dm(inbox_workspace, inbox_account)

        response = client.post(self._url(message))

        assert response.status_code == 403
        message.refresh_from_db()
        assert message.body == "body dm-1"

    def test_a_message_of_another_workspace_is_not_found(self, member_client, inbox_workspace, organization):
        other = Workspace.objects.create(organization=organization, name="Other")
        account = SocialAccount.objects.create(
            workspace=other, platform="instagram", account_platform_id="ig-x", account_name="X"
        )
        foreign = self._dm(other, account, "dm-x")

        response = member_client.post(self._url(foreign, inbox_workspace))

        assert response.status_code == 404
        foreign.refresh_from_db()
        assert foreign.body == "body dm-x"


@pytest.mark.django_db
class TestDeleteReply:
    def _reply(self, workspace, account, pid="dm-1", message_type="dm", **fields):
        from apps.inbox.models import InboxReply

        message = _message(workspace, account, pid, hours_ago=1, message_type=message_type)
        values = {"body": "our answer", "status": InboxReply.Status.SENT, "sent_at": message.received_at, **fields}
        return InboxReply.objects.create(inbox_message=message, **values)

    def _url(self, reply, workspace=None):
        return reverse(
            "inbox:delete_reply",
            kwargs={"workspace_id": (workspace or reply.inbox_message.workspace).id, "reply_id": reply.id},
        )

    def test_the_reply_is_erased_and_the_conversation_says_so(self, member_client, inbox_workspace, inbox_account):
        from apps.inbox import services

        reply = self._reply(
            inbox_workspace, inbox_account, extra={"quote": {"text": "what they wrote"}, "customer_reaction": "👍"}
        )
        message = reply.inbox_message
        before = services.thread_version(message)
        detail = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})
        panel = member_client.get(detail).content.decode()
        assert self._url(reply) in panel
        assert inbox_account.account_name in panel

        response = member_client.post(self._url(reply), {"open": str(message.id)})

        assert response.status_code == 200
        assert response["HX-Trigger"] == "inboxMessageErased"
        page = response.content.decode()
        assert self._url(reply) not in page
        assert "our answer" not in page
        assert "what they wrote" not in page
        reply.refresh_from_db()
        assert reply.body == ""
        assert reply.extra == {"customer_reaction": "👍", "is_removed": True}
        assert services.thread_version(message) != before

    def test_a_reply_to_a_comment_is_left_alone(self, member_client, inbox_workspace, inbox_account):
        reply = self._reply(inbox_workspace, inbox_account, "c-1", message_type="comment")

        response = member_client.post(self._url(reply))

        assert response.status_code == 204
        assert "showToast" in response["HX-Trigger"]
        reply.refresh_from_db()
        assert reply.body == "our answer"

    def test_a_viewer_cannot_delete(self, client, inbox_workspace, inbox_account, org_owner, user):
        WorkspaceMembership.objects.create(
            user=user, workspace=inbox_workspace, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
        )
        client.force_login(user)
        reply = self._reply(inbox_workspace, inbox_account)

        response = client.post(self._url(reply))

        assert response.status_code == 403
        reply.refresh_from_db()
        assert reply.body == "our answer"

    def test_a_reply_of_another_workspace_is_not_found(self, member_client, inbox_workspace, organization):
        other = Workspace.objects.create(organization=organization, name="Other")
        account = SocialAccount.objects.create(
            workspace=other, platform="instagram", account_platform_id="ig-x", account_name="X"
        )
        foreign = self._reply(other, account, "dm-x")

        response = member_client.post(self._url(foreign, inbox_workspace))

        assert response.status_code == 404
        foreign.refresh_from_db()
        assert foreign.body == "our answer"


@pytest.mark.django_db
class TestInstagramMessageActions:
    @pytest.fixture
    def instagram(self, inbox_workspace):
        return SocialAccount.objects.create(
            workspace=inbox_workspace, platform="instagram", account_platform_id="ig-1", account_name="Loja"
        )

    def test_the_chat_offers_the_heart_and_quoting_either_side(self, member_client, inbox_workspace, instagram):
        from apps.inbox import services
        from apps.inbox.models import InboxReply

        message = _message(inbox_workspace, instagram, "mid.in", hours_ago=1, message_type="dm")
        reply = InboxReply.objects.create(
            inbox_message=message,
            body="our answer",
            status=InboxReply.Status.SENT,
            platform_reply_id="mid.out",
            sent_at=message.received_at,
        )
        detail = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})

        response = member_client.get(detail)

        assert response.context["reaction_emoji"] == ("❤️",)
        page = response.content.decode()
        assert f'data-id="{message.id}"' in page and f'data-id="{reply.id}"' in page
        assert services.quote_for(message, str(reply.id)) == {
            "message_id": str(reply.id),
            "platform_id": "mid.out",
            "sender_name": "Loja",
            "text": "our answer",
        }
        assert services.quote_for(message, str(message.id))["platform_id"] == "mid.in"

    def test_a_reply_of_another_conversation_cannot_be_quoted(self, inbox_workspace, instagram):
        from apps.inbox import services
        from apps.inbox.models import InboxReply

        message = _message(inbox_workspace, instagram, "mid.in", hours_ago=1, message_type="dm")
        other = _message(inbox_workspace, instagram, "mid.other", hours_ago=1, message_type="dm")
        foreign = InboxReply.objects.create(
            inbox_message=other, body="x", status=InboxReply.Status.SENT, platform_reply_id="mid.x"
        )
        draft = InboxReply.objects.create(inbox_message=message, body="x", platform_reply_id="mid.d")

        for quoted in (foreign, draft):
            with pytest.raises(ValueError):
                services.quote_for(message, str(quoted.id))

    def test_a_reaction_instagram_does_not_have_is_refused(self, member_client, inbox_workspace, instagram):
        from unittest.mock import patch

        from providers.instagram import InstagramProvider

        message = _message(inbox_workspace, instagram, "mid.in", hours_ago=1, message_type="dm")
        url = reverse("inbox:react_message", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})

        with patch.object(InstagramProvider, "_request") as request:
            response = member_client.post(url, {"emoji": "👍"})

        request.assert_not_called()
        assert response.status_code == 204
        message.refresh_from_db()
        assert "team_reaction" not in message.extra


@pytest.mark.django_db
class TestSignedReplies:
    def _send(self, client, message, **fields):
        from unittest.mock import patch

        url = reverse("inbox:send_reply", kwargs={"workspace_id": message.workspace_id, "message_id": message.id})
        with patch("apps.inbox.services._dispatch_to_platform", return_value="mid.out") as dispatch:
            response = client.post(url, {"body": "Dois dias", **fields})
        assert response.status_code == 200
        return dispatch.call_args.args[1]

    def test_a_signed_reply_reaches_the_customer_under_the_writers_name(
        self, member_client, inbox_workspace, inbox_account, user
    ):
        from apps.inbox.models import InboxReply

        message = _message(inbox_workspace, inbox_account, "dm-1", hours_ago=1, message_type="dm")
        detail = reverse("inbox:message_detail", kwargs={"workspace_id": inbox_workspace.id, "message_id": message.id})
        assert member_client.get(detail).context["reply_signature"] == "Test"

        assert self._send(member_client, message, sign="1") == "Test:\nDois dias"

        reply = InboxReply.objects.get(inbox_message=message)
        assert (reply.body, reply.extra["signature"]) == ("Dois dias", "Test")
        user.refresh_from_db()
        assert user.sign_inbox_replies is True

        assert self._send(member_client, message) == "Dois dias"
        user.refresh_from_db()
        assert user.sign_inbox_replies is False

    def test_whatsapp_gets_the_name_in_bold(self, inbox_workspace, user):
        from apps.inbox import services

        whatsapp = SocialAccount.objects.create(
            workspace=inbox_workspace, platform="whatsapp", account_platform_id="wa-1", account_name="WA"
        )
        message = _message(inbox_workspace, whatsapp, "wamid.in", hours_ago=1, message_type="dm")
        reply = services.create_reply_draft(
            message=message, body="Oi", author=user, signature=services.reply_signature(message, user)
        )

        assert services.signed_body(reply) == "*Test:*\nOi"

    def test_a_comment_and_a_nameless_account_are_not_signed(self, member_client, inbox_workspace, inbox_account, user):
        from apps.inbox import services

        comment = _message(inbox_workspace, inbox_account, "c-1", hours_ago=1, message_type="comment")
        assert self._send(member_client, comment, sign="1") == "Dois dias"

        user.name = "someone@example.com"
        user.save(update_fields=["name"])
        dm = _message(inbox_workspace, inbox_account, "dm-1", hours_ago=1, message_type="dm")
        assert services.reply_signature(dm, user) == ""
        assert self._send(member_client, dm, sign="1") == "Dois dias"


@pytest.mark.django_db
class TestDeleteConversations:
    def _delete(self, client, workspace, *messages):
        url = reverse("inbox:bulk_action", kwargs={"workspace_id": workspace.id})
        return client.post(url, {"message_ids": ",".join(str(m.id) for m in messages), "action": "delete"})

    def _conversation(self, workspace, account, sender="cust"):
        from apps.inbox.models import InboxReply, InternalNote

        first = _message(workspace, account, f"{sender}-1", hours_ago=3, message_type="dm", sender_handle=sender)
        last = _message(workspace, account, f"{sender}-2", hours_ago=1, message_type="dm", sender_handle=sender)
        InboxReply.objects.create(inbox_message=first, body="answer", status=InboxReply.Status.SENT)
        InternalNote.objects.create(inbox_message=last, body="note")
        return first, last

    def test_the_whole_conversation_goes_and_the_others_stay(self, member_client, inbox_workspace, inbox_account):
        from apps.inbox.models import ClearedConversation, InboxReply, InternalNote

        first, last = self._conversation(inbox_workspace, inbox_account)
        other, _other_last = self._conversation(inbox_workspace, inbox_account, sender="someone-else")

        response = self._delete(member_client, inbox_workspace, last)

        assert response.status_code == 204
        assert not InboxMessage.objects.filter(pk__in=[first.pk, last.pk]).exists()
        assert InboxReply.objects.count() == 1 and InternalNote.objects.count() == 1
        assert InboxMessage.objects.filter(pk=other.pk).exists()
        cleared = ClearedConversation.objects.get()
        assert (cleared.social_account, cleared.message_type, cleared.sender, cleared.post) == (
            inbox_account,
            "dm",
            "cust",
            "",
        )
        assert cleared.cleared_at == last.received_at

    def test_old_messages_do_not_come_back_and_new_ones_do(self, member_client, inbox_workspace, inbox_account):
        from types import SimpleNamespace
        from unittest.mock import patch

        from apps.inbox.tasks import InboxSyncEngine
        from apps.inbox.webhooks import _create_if_new

        first, last = self._conversation(inbox_workspace, inbox_account)
        self._delete(member_client, inbox_workspace, last)

        def poll(pid, at):
            return SimpleNamespace(
                platform_message_id=pid,
                sender_name="Cust",
                sender_id="cust",
                text="again",
                message_type="dm",
                timestamp=at,
                extra={"sender_id": "cust", "sender_handle": "cust"},
            )

        with patch.object(InboxSyncEngine, "_notify_new_message"):
            engine = InboxSyncEngine()
            engine._upsert_message(inbox_account, poll("cust-1", first.received_at))
            engine._upsert_message(inbox_account, poll("cust-3", timezone.now()))
            late = _create_if_new(inbox_account, "cust-2", "dm", "Cust", "cust", "old", {}, last.received_at)

        assert late is None
        assert list(InboxMessage.objects.values_list("platform_message_id", flat=True)) == ["cust-3"]

    def test_a_conversation_of_another_workspace_is_left_alone(self, member_client, inbox_workspace, organization):
        other = Workspace.objects.create(organization=organization, name="Other")
        account = SocialAccount.objects.create(
            workspace=other, platform="instagram", account_platform_id="ig-x", account_name="X"
        )
        foreign, _last = self._conversation(other, account)

        assert self._delete(member_client, inbox_workspace, foreign).status_code == 204
        assert InboxMessage.objects.filter(pk=foreign.pk).exists()

    def test_a_viewer_cannot_delete(self, client, inbox_workspace, inbox_account, org_owner, user):
        WorkspaceMembership.objects.create(
            user=user, workspace=inbox_workspace, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
        )
        client.force_login(user)
        mine, _last = self._conversation(inbox_workspace, inbox_account)

        assert self._delete(client, inbox_workspace, mine).status_code == 403
        assert InboxMessage.objects.filter(pk=mine.pk).exists()

    def test_deleting_from_the_open_conversation_goes_back_to_the_list(
        self, member_client, inbox_workspace, inbox_account
    ):
        feed = _feed(inbox_workspace)
        url = reverse("inbox:bulk_action", kwargs={"workspace_id": inbox_workspace.id})
        _first, last = self._conversation(inbox_workspace, inbox_account)
        _other_first, other = self._conversation(inbox_workspace, inbox_account, sender="someone-else")
        data = {"action": "delete", "then": "list"}

        kept = member_client.post(
            url, {**data, "message_ids": str(last.id)}, headers={"HX-Current-URL": f"https://app.test{feed}?type=dm"}
        )
        plain = member_client.post(
            url, {**data, "message_ids": str(other.id)}, headers={"HX-Current-URL": "https://evil.test/x?next=1"}
        )

        assert kept["HX-Redirect"] == f"{feed}?type=dm"
        assert plain["HX-Redirect"] == feed
        assert not InboxMessage.objects.exists()


@pytest.mark.django_db
class TestSavedRepliesManager:
    HTMX = {"HX-Request": "true"}

    def _url(self, name, workspace, **kwargs):
        return reverse(f"inbox:{name}", kwargs={"workspace_id": workspace.id, **kwargs})

    def test_the_window_creates_edits_and_deletes_in_place(self, member_client, inbox_workspace):
        from apps.inbox.models import SavedReply

        form = member_client.get(self._url("saved_reply_create", inbox_workspace), headers=self.HTMX)
        assert b"<html" not in form.content and b'name="title"' in form.content

        refused = member_client.post(self._url("saved_reply_create", inbox_workspace), {"title": ""}, headers=self.HTMX)
        assert b'name="title"' in refused.content and "HX-Trigger" not in refused

        created = member_client.post(
            self._url("saved_reply_create", inbox_workspace), {"title": "Prazo", "body": "Dois dias"}, headers=self.HTMX
        )
        saved = SavedReply.objects.get()
        assert created["HX-Trigger"] == "savedRepliesChanged"
        assert b"<html" not in created.content and b"Prazo" in created.content

        edit = self._url("saved_reply_edit", inbox_workspace, reply_id=saved.id)
        member_client.post(edit, {"title": "Prazo de entrega", "body": "Dois dias"}, headers=self.HTMX)
        saved.refresh_from_db()
        assert saved.title == "Prazo de entrega"

        deleted = member_client.post(
            self._url("saved_reply_delete", inbox_workspace, reply_id=saved.id), headers=self.HTMX
        )
        assert deleted["HX-Trigger"] == "savedRepliesChanged"
        assert not SavedReply.objects.exists()

    def test_the_page_of_its_own_shows_the_list_and_the_form(self, member_client, inbox_workspace):
        listing = member_client.get(self._url("saved_replies", inbox_workspace))
        form = member_client.get(self._url("saved_reply_create", inbox_workspace))

        assert b"<html" in listing.content and b'id="saved-replies-body"' in listing.content
        assert b"<html" in form.content and b'name="title"' in form.content

    def test_a_saved_reply_of_another_workspace_is_not_found(self, member_client, inbox_workspace, organization):
        from apps.inbox.models import SavedReply

        other = Workspace.objects.create(organization=organization, name="Other")
        foreign = SavedReply.objects.create(workspace=other, title="Theirs", body="x")

        for name in ("saved_reply_edit", "saved_reply_delete"):
            response = member_client.post(
                self._url(name, inbox_workspace, reply_id=foreign.id), {"title": "Mine", "body": "y"}, headers=self.HTMX
            )
            assert response.status_code == 404
        foreign.refresh_from_db()
        assert foreign.title == "Theirs"


@pytest.mark.django_db(transaction=True)
def test_the_poll_files_a_message_outside_any_transaction(inbox_workspace, inbox_account):
    """The worker calls the engine with no transaction open; the upsert opens its own for the row lock."""
    from types import SimpleNamespace
    from unittest.mock import patch

    from apps.inbox.tasks import InboxSyncEngine

    poll = SimpleNamespace(
        platform_message_id="dm-1",
        sender_name="Cust",
        sender_id="cust",
        text="hello",
        message_type="dm",
        timestamp=timezone.now(),
        extra={"sender_id": "cust"},
    )

    with patch.object(InboxSyncEngine, "_notify_new_message"):
        InboxSyncEngine()._upsert_message(inbox_account, poll)

    assert InboxMessage.objects.get().body == "hello"


@pytest.mark.django_db
class TestNewEntryAlerts:
    def _version(self, client, workspace, since=None):
        url = reverse("inbox:version", kwargs={"workspace_id": workspace.id})
        return client.get(url, {"since": since} if since else {}).json()

    def test_what_arrived_since_the_last_answer_alerts_by_each_accounts_settings(
        self, member_client, inbox_workspace, inbox_account
    ):
        quiet = SocialAccount.objects.create(
            workspace=inbox_workspace,
            platform="instagram",
            account_platform_id="ig-1",
            account_name="IG",
            inbox_alerts={"dm": {"notify": False, "sound": True}, "comment": {"notify": True, "sound": True}},
        )
        _message(inbox_workspace, inbox_account, "old", hours_ago=1, message_type="dm")
        first = self._version(member_client, inbox_workspace)
        assert first["alerts"] == {"count": 0, "sound": False}

        assert self._version(member_client, inbox_workspace, first["now"])["alerts"] == {"count": 0, "sound": False}

        _message(inbox_workspace, inbox_account, "c-1", hours_ago=0, message_type="comment")
        _message(inbox_workspace, quiet, "dm-quiet", hours_ago=0, message_type="dm")
        _message(inbox_workspace, inbox_account, "dm-imported", hours_ago=30, message_type="dm")
        assert self._version(member_client, inbox_workspace, first["now"])["alerts"] == {"count": 1, "sound": False}

        _message(inbox_workspace, inbox_account, "dm-1", hours_ago=0, message_type="dm")
        _message(inbox_workspace, quiet, "c-quiet", hours_ago=0, message_type="comment")
        answer = self._version(member_client, inbox_workspace, first["now"])
        assert answer["alerts"] == {"count": 3, "sound": True}
        assert self._version(member_client, inbox_workspace, answer["now"])["alerts"]["count"] == 0

    def test_a_bad_or_future_since_and_another_workspace_alert_nothing(
        self, member_client, inbox_workspace, inbox_account, organization
    ):
        other = Workspace.objects.create(organization=organization, name="Other")
        account = SocialAccount.objects.create(
            workspace=other, platform="instagram", account_platform_id="ig-x", account_name="X"
        )
        start = self._version(member_client, inbox_workspace)["now"]
        _message(other, account, "dm-x", hours_ago=0, message_type="dm")
        _message(inbox_workspace, inbox_account, "dm-1", hours_ago=0, message_type="dm")

        assert self._version(member_client, inbox_workspace, start)["alerts"]["count"] == 1
        for since in ("not a date", "2999-01-01T00:00:00+00:00", "2026-01-01T00:00:00"):
            assert self._version(member_client, inbox_workspace, since)["alerts"]["count"] == 0

    def test_the_account_menu_saves_the_choices(self, member_client, inbox_workspace, inbox_account):
        url = reverse(
            "social_accounts:inbox_alerts", kwargs={"workspace_id": inbox_workspace.id, "account_id": inbox_account.id}
        )
        assert inbox_account.inbox_alert_settings["dm"] == {"notify": True, "sound": True}

        response = member_client.post(url, {"notify_comment": "1", "sound_comment": "1", "sound_dm": "1"})

        assert response.status_code == 204
        inbox_account.refresh_from_db()
        assert inbox_account.inbox_alert_settings == {
            "dm": {"notify": False, "sound": True},
            "comment": {"notify": True, "sound": True},
            "mention": {"notify": False, "sound": False},
        }
        other = Workspace.objects.create(organization=inbox_workspace.organization, name="Other")
        foreign = reverse(
            "social_accounts:inbox_alerts", kwargs={"workspace_id": other.id, "account_id": inbox_account.id}
        )
        assert member_client.post(foreign, {"notify_dm": "1"}).status_code in (403, 404)


@pytest.mark.django_db
def test_the_list_token_moves_when_a_senders_name_is_filled_in(member_client, inbox_workspace, inbox_account):
    url = reverse("inbox:version", kwargs={"workspace_id": inbox_workspace.id})
    message = _message(
        inbox_workspace, inbox_account, "dm-1", hours_ago=0, message_type="dm", sender_handle="5407786209307741"
    )
    InboxMessage.objects.filter(pk=message.pk).update(sender_name="5407786209307741")
    unnamed = member_client.get(url).json()["v"]

    InboxMessage.objects.filter(pk=message.pk).update(sender_name="Robison F. Borges")

    assert member_client.get(url).json()["v"] != unnamed


@pytest.mark.django_db
def test_a_conversation_that_grew_says_so_for_a_locked_reply_box(member_client, inbox_workspace, inbox_account):
    opened = _message(inbox_workspace, inbox_account, "dm-1", hours_ago=1, message_type="dm", sender_handle="cust")
    url = reverse("inbox:message_thread", kwargs={"workspace_id": inbox_workspace.id, "message_id": opened.id})
    from apps.inbox import services

    current = services.thread_version(opened)
    assert member_client.get(url, {"v": current}).status_code == 204

    _message(inbox_workspace, inbox_account, "dm-2", hours_ago=0, message_type="dm", sender_handle="cust")
    grown = member_client.get(url, {"v": current})

    assert grown.status_code == 200
    assert grown["HX-Trigger"] == "inboxThreadChanged"
