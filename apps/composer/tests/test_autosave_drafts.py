"""When the composer's autosave makes a new draft, and when it does not."""

from apps.composer.models import Post
from apps.composer.tests.test_authorization import ComposerAuthorizationBase


class AutosaveNewDraftTests(ComposerAuthorizationBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager)

    def _autosave(self, **fields):
        return self.client.post(self._url("autosave"), {"title": "", "caption": "", **fields})

    def test_ticking_channels_alone_leaves_no_draft(self):
        self._autosave(selected_accounts=str(self.account.id))

        assert not Post.objects.filter(workspace=self.ws).exists()

    def test_text_makes_the_draft_with_its_channels(self):
        self._autosave(caption="Launch day", selected_accounts=str(self.account.id))

        post = Post.objects.get(workspace=self.ws)
        assert list(post.platform_posts.values_list("social_account_id", flat=True)) == [self.account.id]


class OnePostPerComposerPageTests(ComposerAuthorizationBase):
    """A new post has no id in the URL: the page names the one it creates, so its requests share it."""

    RESERVED = "0b0f6a52-6a0e-4c58-9a57-3f3a4d1d2c11"

    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager)

    def _fields(self, **fields):
        return {"caption": "Launch day", "selected_accounts": str(self.account.id), **fields}

    def _publish_now(self, **fields):
        return self.client.post(self._url("save_post"), self._fields(action="publish_now", **fields))

    def test_publish_now_sent_twice_makes_one_post(self):
        first = self._publish_now(_new_post_id=self.RESERVED)
        second = self._publish_now(_new_post_id=self.RESERVED)

        assert first.status_code == 302
        assert second.status_code == 302
        post = Post.objects.get(workspace=self.ws)
        assert str(post.id) == self.RESERVED
        assert post.platform_posts.count() == 1

    def test_a_save_after_the_autosave_of_the_same_page_keeps_one_post(self):
        self.client.post(self._url("autosave"), self._fields(title="", _new_post_id=self.RESERVED))
        self._publish_now(_new_post_id=self.RESERVED)

        post = Post.objects.get(workspace=self.ws)
        assert post.platform_posts.get().status == "scheduled"

    def test_the_request_that_loses_the_race_is_answered_without_a_second_post(self):
        from unittest.mock import patch

        from django.db import IntegrityError

        Post.objects.create(id=self.RESERVED, workspace=self.ws, author=self.manager, caption="Launch day")

        # The winner's row is not visible yet when the loser looks for it.
        with (
            patch("apps.composer.views.Post.objects.filter") as lookup,
            patch("apps.composer.views.Post.save", side_effect=IntegrityError("duplicate key")),
        ):
            lookup.return_value.exists.side_effect = [False, True]
            response = self._publish_now(_new_post_id=self.RESERVED)

        assert response.status_code == 409
        assert Post.objects.filter(workspace=self.ws).count() == 1

    def test_a_reserved_id_does_not_reach_another_workspaces_post(self):
        from django.db import IntegrityError, transaction
        from django.db.transaction import TransactionManagementError

        from apps.organizations.models import Organization
        from apps.workspaces.models import Workspace

        other_ws = Workspace.objects.create(organization=Organization.objects.create(name="Other"), name="Other WS")
        foreign = Post.objects.create(workspace=other_ws, author=self.manager, caption="theirs")

        # The taken id fails the insert; the savepoint stands in for the request's own connection.
        with self.assertRaises((IntegrityError, TransactionManagementError)), transaction.atomic():
            self._publish_now(_new_post_id=str(foreign.id))

        foreign.refresh_from_db()
        assert foreign.caption == "theirs"
        assert foreign.workspace_id == other_ws.id

    def test_without_a_reserved_id_each_save_still_makes_its_post(self):
        self._publish_now()
        self._publish_now()

        assert Post.objects.filter(workspace=self.ws).count() == 2
