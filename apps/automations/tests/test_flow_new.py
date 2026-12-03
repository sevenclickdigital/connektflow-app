"""The new-rule chooser: channel, then what the rule does, then which posts.

"New rule" used to open a form. It now opens an empty canvas behind a chooser,
because a flow is drawn on a canvas and the canvas cannot be drawn until it
knows which account it listens to. These pin what the chooser offers, what it
refuses, and what the canvas is seeded with.

Asserts on HTTP status, context and the compiled graph only. No assertion on
any rendered sentence: the project defaults to pt-BR and copy is not a
contract.
"""

from __future__ import annotations

from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.automations import flow
from apps.automations.models import AutomationRule
from apps.composer.models import PlatformPost, Post
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.social_accounts.models import PlatformVisibility, SocialAccount
from apps.workspaces.models import Workspace
from providers.types import ExistingPost


class ChooserTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="owner@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org = Organization.objects.create(name="Org")
        self.workspace = Workspace.objects.create(organization=self.org, name="WS")
        OrgMembership.objects.create(
            user=self.user,
            organization=self.org,
            org_role=OrgMembership.OrgRole.OWNER,
        )
        WorkspaceMembership.objects.create(
            user=self.user,
            workspace=self.workspace,
            workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
        )
        self.client.force_login(self.user)

    def _account(self, platform="facebook", name="Page"):
        return SocialAccount.objects.create(
            workspace=self.workspace,
            platform=platform,
            account_platform_id=f"{platform}-1",
            account_name=name,
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )

    def _published_post(self, account, caption="hello"):
        post = Post.objects.create(workspace=self.workspace, caption=caption)
        return PlatformPost.objects.create(
            post=post,
            social_account=account,
            status=PlatformPost.Status.PUBLISHED,
            platform_post_id="pp-1",
            published_at=timezone.now(),
        )

    def _new_url(self):
        return reverse("automations:flow_new", kwargs={"workspace_id": self.workspace.id})

    def _posts_url(self, account, **params):
        url = reverse(
            "automations:flow_choose_posts",
            kwargs={"workspace_id": self.workspace.id, "account_id": account.id},
        )
        if params:
            from urllib.parse import urlencode

            url = f"{url}?{urlencode(params)}"
        return url


class ChannelStepTests(ChooserTestCase):
    def test_a_supported_account_is_offered(self):
        self._account("facebook")
        response = self.client.get(self._new_url())

        self.assertEqual(response.status_code, 200)
        entries = response.context["channels"]
        self.assertEqual(len(entries), 1)

    def test_a_threads_profile_is_offered_as_public_only(self):
        self._account("threads")
        response = self.client.get(self._new_url())

        entry = response.context["channels"][0]
        self.assertFalse(entry["private_replies"])

    def test_an_unsupported_account_is_left_out(self):
        self._account("tiktok", "TikTok")
        facebook = self._account("facebook", "FB")

        entries = self.client.get(self._new_url()).context["channels"]

        self.assertEqual([entry["account"] for entry in entries], [facebook])

    def test_the_rest_is_shown_as_missing_a_connection_or_as_coming_soon(self):
        self._account("instagram_login", "IG")
        self._account("tiktok", "TikTok")
        PlatformVisibility.set_visible("youtube", False)

        response = self.client.get(self._new_url())

        status = {channel["platform"]: channel["status"] for channel in response.context["other_channels"]}
        self.assertEqual(status["facebook"], "connect")
        self.assertEqual(status["google_business"], "connect")
        self.assertEqual(status["tiktok"], "soon")
        self.assertEqual(status["pinterest"], "soon")
        self.assertNotIn("instagram", status)
        self.assertNotIn("instagram_login", status)
        self.assertNotIn("youtube", status)
        self.assertContains(response, 'class="pill pill-warning')

    def test_a_google_business_profile_is_offered_for_its_reviews(self):
        self._account("google_business")
        response = self.client.get(self._new_url())

        entry = response.context["channels"][0]
        self.assertTrue(entry["reviews"])
        self.assertFalse(entry["private_replies"])

    def test_a_disconnected_account_is_not_offered(self):
        account = self._account("facebook")
        account.connection_status = SocialAccount.ConnectionStatus.DISCONNECTED
        account.save(update_fields=["connection_status"])

        self.assertEqual(self.client.get(self._new_url()).context["channels"], [])


class PostStepTests(ChooserTestCase):
    def test_published_posts_on_the_account_are_listed(self):
        account = self._account("facebook")
        self._published_post(account)

        response = self.client.get(self._posts_url(account))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["posts"]), 1)

    def test_a_scheduled_post_is_offered(self):
        """The case the feature was built for: write the reply while planning.

        The flow saves unarmed and ``services.arm_for_platform_post`` switches
        it on when the publisher confirms the post.
        """
        account = self._account("facebook")
        post = Post.objects.create(workspace=self.workspace, caption="queued")
        PlatformPost.objects.create(
            post=post,
            social_account=account,
            status=PlatformPost.Status.SCHEDULED,
            scheduled_at=timezone.now(),
        )

        entries = self.client.get(self._posts_url(account)).context["posts"]

        self.assertEqual(len(entries), 1)
        self.assertFalse(entries[0]["is_live"])

    def test_a_draft_is_offered(self):
        account = self._account("facebook")
        post = Post.objects.create(workspace=self.workspace, caption="draft")
        PlatformPost.objects.create(
            post=post,
            social_account=account,
            status=PlatformPost.Status.DRAFT,
        )

        self.assertEqual(len(self.client.get(self._posts_url(account)).context["posts"]), 1)

    def test_a_failed_post_is_not_offered(self):
        """It is not on its way anywhere without the author going back to it."""
        account = self._account("facebook")
        post = Post.objects.create(workspace=self.workspace, caption="broken")
        PlatformPost.objects.create(
            post=post,
            social_account=account,
            status=PlatformPost.Status.FAILED,
        )

        self.assertEqual(self.client.get(self._posts_url(account)).context["posts"], [])

    def test_a_live_post_is_marked_as_live(self):
        account = self._account("facebook")
        self._published_post(account)

        entries = self.client.get(self._posts_url(account)).context["posts"]

        self.assertTrue(entries[0]["is_live"])

    def test_published_posts_sort_ahead_of_queued_ones(self):
        account = self._account("facebook")
        draft = Post.objects.create(workspace=self.workspace, caption="draft")
        PlatformPost.objects.create(
            post=draft,
            social_account=account,
            status=PlatformPost.Status.DRAFT,
        )
        self._published_post(account, caption="live")

        entries = self.client.get(self._posts_url(account)).context["posts"]

        self.assertTrue(entries[0]["is_live"])
        self.assertFalse(entries[-1]["is_live"])

    def test_an_unsupported_channel_is_refused_even_by_direct_id(self):
        """The disabled button is not the control — the view re-asks."""
        account = self._account("tiktok")

        response = self.client.get(self._posts_url(account))

        self.assertEqual(response.status_code, 400)

    def test_another_workspace_account_is_a_404(self):
        other_ws = Workspace.objects.create(organization=self.org, name="Other")
        theirs = SocialAccount.objects.create(
            workspace=other_ws,
            platform="facebook",
            account_platform_id="fb-9",
            account_name="Theirs",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )

        self.assertEqual(self.client.get(self._posts_url(theirs)).status_code, 404)

    def test_another_accounts_post_is_not_listed(self):
        mine = self._account("facebook", "Mine")
        theirs = self._account("instagram", "Theirs")
        self._published_post(theirs)

        self.assertEqual(self.client.get(self._posts_url(mine)).context["posts"], [])


class PostSearchTests(ChooserTestCase):
    def _listed(self, account, query):
        response = self.client.get(self._posts_url(account, q=query))
        self.assertEqual(response.status_code, 200)
        return [entry["platform_post"] for entry in response.context["posts"]]

    def test_the_caption_is_searched(self):
        account = self._account("facebook")
        wanted = self._published_post(account, caption="Guia de preços de verão")
        self._published_post(account, caption="Outro assunto")

        self.assertEqual(self._listed(account, "PREÇOS"), [wanted])

    def test_a_pasted_link_finds_the_post_by_its_id(self):
        account = self._account("facebook")
        wanted = self._published_post(account)
        PlatformPost.objects.filter(id=wanted.id).update(platform_post_id="1234567890")
        self._published_post(account, caption="other")

        listed = self._listed(account, "https://www.facebook.com/page/posts/1234567890/?ref=share")

        self.assertEqual(listed, [wanted])

    def test_a_pasted_link_finds_an_imported_post_by_its_permalink(self):
        account = self._account("instagram")
        wanted = self._published_post(account)
        PlatformPost.objects.filter(id=wanted.id).update(
            platform_extra={"permalink": "https://www.instagram.com/p/DAbCdEfGh12/"}
        )
        self._published_post(account, caption="other")

        listed = self._listed(account, "instagram.com/p/DAbCdEfGh12?igsh=abc")

        self.assertEqual(listed, [wanted])

    def test_the_search_answers_with_the_list_alone(self):
        account = self._account("facebook")
        self._published_post(account)

        self.assertFalse(self.client.get(self._posts_url(account)).context["list_only"])
        self.assertTrue(self.client.get(self._posts_url(account, q="")).context["list_only"])

    def test_the_search_stays_inside_the_account(self):
        account = self._account("facebook")
        other = SocialAccount.objects.create(
            workspace=self.workspace,
            platform="instagram",
            account_platform_id="instagram-9",
            account_name="Other",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        self._published_post(other, caption="segredo")

        self.assertEqual(self._listed(account, "segredo"), [])


class LinkLookupTests(ChooserTestCase):
    """A pasted link to a post this product never saw is asked of the network."""

    LINK = "https://www.instagram.com/p/DAbCdEfGh12/?igsh=abc"

    def setUp(self):
        super().setUp()
        cache.clear()
        self.account = self._account("instagram")
        self.entry = ExistingPost(
            platform_post_id="17900000000000001",
            caption="Antiga",
            permalink="https://www.instagram.com/p/DAbCdEfGh12/",
            thumbnail_url="https://cdn.example.com/a.jpg",
        )

    def _search(self, query, history=None, error=None):
        provider = mock.Mock()
        provider.list_existing_posts.return_value = history if history is not None else [self.entry]
        provider.list_existing_posts.side_effect = error
        with mock.patch(
            "apps.analytics.tasks._analytics_provider_and_token", return_value=(provider, "token")
        ) as resolve:
            response = self.client.get(self._posts_url(self.account, q=query))
        self.assertEqual(response.status_code, 200)
        return response, resolve

    def test_an_unknown_post_is_brought_in_from_the_timeline(self):
        response, _ = self._search(self.LINK)

        listed = [entry["platform_post"] for entry in response.context["posts"]]
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0].platform_post_id, "17900000000000001")
        self.assertEqual(listed[0].social_account, self.account)
        self.assertEqual(listed[0].post.workspace, self.workspace)
        self.assertEqual(response.context["posts"][0]["preview"]["thumbnail"], "https://cdn.example.com/a.jpg")

    def test_a_post_published_from_here_is_found_without_a_copy(self):
        own = self._published_post(self.account)
        PlatformPost.objects.filter(id=own.id).update(platform_post_id="17900000000000001")

        response, _ = self._search(self.LINK)

        self.assertEqual([entry["platform_post"] for entry in response.context["posts"]], [own])
        self.assertEqual(PlatformPost.objects.count(), 1)

    def test_a_link_to_a_post_outside_the_timeline_finds_nothing(self):
        response, _ = self._search("https://www.instagram.com/p/SomebodyElse99/")

        self.assertEqual(response.context["posts"], [])
        self.assertFalse(response.context["lookup_failed"])
        self.assertEqual(PlatformPost.objects.count(), 0)

    def test_a_refused_read_is_told_apart_from_no_match(self):
        response, _ = self._search(self.LINK, error=RuntimeError("token expired"))

        self.assertEqual(response.context["posts"], [])
        self.assertTrue(response.context["lookup_failed"])

    def test_plain_text_never_asks_the_network(self):
        _, resolve = self._search("guia de preços")

        resolve.assert_not_called()

    def test_a_link_already_known_never_asks_the_network(self):
        self._search(self.LINK)

        _, resolve = self._search(self.LINK)

        resolve.assert_not_called()
        self.assertEqual(PlatformPost.objects.count(), 1)


class AccountWideRuleTests(ChooserTestCase):
    def _rule(self, account, **fields):
        return AutomationRule.objects.create(workspace=self.workspace, social_account=account, name="Wide", **fields)

    def _form_data(self, account, **fields):
        return {
            "name": "Second",
            "social_account": str(account.id),
            "priority": "0",
            "post_scope": "all",
            "post_ids": "[]",
            "include_keywords": "[]",
            "exclude_keywords": "[]",
            "public_reply_enabled": "on",
            "public_reply_mode": "static",
            "public_reply_texts": '["Thanks"]',
            "private_reply_mode": "static",
            "private_reply_texts": "[]",
            "max_per_hour": "30",
            **fields,
        }

    def test_the_option_is_free_without_such_a_rule(self):
        account = self._account("facebook")
        self._rule(account, post_scope="specific", post_ids=["pp-1"])

        self.assertIsNone(self.client.get(self._posts_url(account)).context["account_wide_rule"])

    def test_the_option_is_taken_by_the_accounts_rule(self):
        account = self._account("facebook")
        rule = self._rule(account)

        self.assertEqual(self.client.get(self._posts_url(account)).context["account_wide_rule"], rule)

    def test_a_rule_for_every_account_takes_it_too(self):
        account = self._account("facebook")
        rule = self._rule(None)

        self.assertEqual(self.client.get(self._posts_url(account)).context["account_wide_rule"], rule)

    def test_another_workspaces_rule_does_not_take_it(self):
        account = self._account("facebook")
        elsewhere = Workspace.objects.create(organization=self.org, name="Elsewhere")
        AutomationRule.objects.create(workspace=elsewhere, name="Theirs")

        self.assertIsNone(self.client.get(self._posts_url(account)).context["account_wide_rule"])

    def test_a_second_rule_for_every_post_is_refused(self):
        account = self._account("facebook")
        self._rule(account)

        response = self.client.post(
            reverse("automations:create", kwargs={"workspace_id": self.workspace.id}),
            self._form_data(account),
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("post_scope", response.context["form"].errors)
        self.assertEqual(AutomationRule.objects.count(), 1)

    def test_the_rule_that_holds_it_can_still_be_saved(self):
        account = self._account("facebook")
        rule = self._rule(account)

        response = self.client.post(
            reverse("automations:edit", kwargs={"workspace_id": self.workspace.id, "rule_id": rule.id}),
            self._form_data(account, name="Renamed"),
        )

        self.assertEqual(response.status_code, 302)
        rule.refresh_from_db()
        self.assertEqual(rule.name, "Renamed")


class EditRoutingTests(ChooserTestCase):
    """Where editing a rule lands, now that the canvas is the editor."""

    def _rule(self, **kwargs):
        from apps.automations.models import AutomationRule

        return AutomationRule.objects.create(
            workspace=self.workspace,
            name="Rule",
            created_by=self.user,
            **kwargs,
        )

    def _edit_url(self, rule):
        return reverse(
            "automations:edit",
            kwargs={"workspace_id": self.workspace.id, "rule_id": rule.id},
        )

    def test_a_rule_with_a_canvas_opens_in_the_builder(self):
        from apps.automations.models import PostAutomation

        account = self._account("facebook")
        platform_post = self._published_post(account)
        rule = self._rule(social_account=account)
        PostAutomation.objects.create(
            workspace=self.workspace,
            rule=rule,
            platform_post=platform_post,
            graph={},
        )

        response = self.client.get(self._edit_url(rule))

        self.assertEqual(response.status_code, 302)
        self.assertIn(str(platform_post.id), response["Location"])

    def test_a_rule_without_a_canvas_keeps_the_form(self):
        """Its graph can't be rebuilt from the rule — see PostAutomation."""
        rule = self._rule(social_account=self._account("facebook"), post_scope="all")

        response = self.client.get(self._edit_url(rule))

        self.assertEqual(response.status_code, 200)
        self.assertIn("automations/form.html", [t.name for t in response.templates])

    def test_creating_without_a_channel_goes_to_the_chooser(self):
        response = self.client.get(reverse("automations:create", kwargs={"workspace_id": self.workspace.id}))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/automations/new/", response["Location"])

    def test_the_account_wide_path_still_reaches_the_form(self):
        account = self._account("facebook")

        response = self.client.get(
            reverse("automations:create", kwargs={"workspace_id": self.workspace.id}),
            {"account": str(account.id), "kind": "both"},
        )

        self.assertEqual(response.status_code, 200)


class SeededCanvasTests(ChooserTestCase):
    """Which nodes are already drawn when a new flow opens."""

    def test_dm_seeds_a_trigger_and_a_dm(self):
        graph = flow.default_graph("dm")
        self.assertEqual([n["type"] for n in graph["nodes"]], ["trigger_comment", "send_dm"])

    def test_comment_seeds_a_public_reply_instead(self):
        graph = flow.default_graph("comment")
        self.assertEqual([n["type"] for n in graph["nodes"]], ["trigger_comment", "reply_comment"])

    def test_both_seeds_the_two_replies_off_one_trigger(self):
        graph = flow.default_graph("both")
        self.assertEqual(
            [n["type"] for n in graph["nodes"]],
            ["trigger_comment", "reply_comment", "send_dm"],
        )
        self.assertEqual(len(graph["edges"]), 2)

    def test_the_default_is_unchanged_for_callers_passing_nothing(self):
        """default_graph() is called from the builder for every new canvas."""
        self.assertEqual(flow.default_graph(), flow.default_graph("dm"))

    def test_the_builder_seeds_the_canvas_the_chooser_asked_for(self):
        account = self._account("facebook")
        platform_post = self._published_post(account)

        url = reverse(
            "automations:flow_builder",
            kwargs={"workspace_id": self.workspace.id, "platform_post_id": platform_post.id},
        )
        response = self.client.get(f"{url}?kind=both")

        types = [n["type"] for n in response.context["graph"]["nodes"]]
        self.assertEqual(types, ["trigger_comment", "reply_comment", "send_dm"])

    def test_back_leads_to_the_automations_unless_another_page_opened_the_builder(self):
        account = self._account("facebook")
        platform_post = self._published_post(account)
        url = reverse(
            "automations:flow_builder",
            kwargs={"workspace_id": self.workspace.id, "platform_post_id": platform_post.id},
        )
        automations = reverse("automations:list", kwargs={"workspace_id": self.workspace.id})
        composer = reverse(
            "composer:compose_edit", kwargs={"workspace_id": self.workspace.id, "post_id": platform_post.post_id}
        )

        def back(query):
            """The first link of the builder: its back arrow."""
            body = self.client.get(url + query).content.decode()
            return body.split('class="flow-shell"', 1)[1].split('<a href="', 1)[1].split('"', 1)[0]

        self.assertEqual(back("?kind=blank"), automations)
        self.assertEqual(back("?from=somewhere"), automations)
        self.assertTrue(back("?from=composer").startswith(composer))
        self.assertEqual(
            back("?from=calendar"), reverse("calendar:calendar", kwargs={"workspace_id": self.workspace.id})
        )

    def test_a_flow_from_the_chooser_opens_blank_on_the_templates(self):
        account = self._account("facebook")
        platform_post = self._published_post(account)

        posts = self.client.get(
            reverse(
                "automations:flow_choose_posts",
                kwargs={"workspace_id": self.workspace.id, "account_id": account.id},
            )
        )
        url = reverse(
            "automations:flow_builder",
            kwargs={"workspace_id": self.workspace.id, "platform_post_id": platform_post.id},
        )
        self.assertContains(posts, f"{url}?kind=blank")

        response = self.client.get(f"{url}?kind=blank")

        self.assertEqual([n["type"] for n in response.context["graph"]["nodes"]], ["trigger_comment"])
        self.assertTrue(response.context["offer_templates"])
        self.assertFalse(self.client.get(url).context["offer_templates"])

    def test_an_unknown_kind_falls_back_rather_than_erroring(self):
        account = self._account("facebook")
        platform_post = self._published_post(account)

        url = reverse(
            "automations:flow_builder",
            kwargs={"workspace_id": self.workspace.id, "platform_post_id": platform_post.id},
        )
        response = self.client.get(f"{url}?kind=nonsense")

        self.assertEqual(response.status_code, 200)
        types = [n["type"] for n in response.context["graph"]["nodes"]]
        self.assertEqual(types, ["trigger_comment", "send_dm"])
