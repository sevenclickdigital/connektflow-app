"""Proposed publishing datetime — service + composer-view behaviour.

A draft can carry an optional ``proposed_publish_at`` suggestion, entered via
the Schedule Post panel. Saving a draft captures it; scheduling clears it; and
a post that is already scheduled must never have the panel reinterpreted as a
proposal.
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.composer.models import PlatformPost, Post
from apps.composer.services import create_post
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace

BERLIN = ZoneInfo("Europe/Berlin")
# 2027-09-01 is CEST (UTC+2), so 09:00 local == 07:00 UTC — an unambiguous instant.
PROPOSED_LOCAL = datetime(2027, 9, 1, 9, 0, tzinfo=BERLIN)


def _make_workspace():
    org = Organization.objects.create(name="Org")
    ws = Workspace.objects.create(organization=org, name="WS", timezone="Europe/Berlin")
    sa = SocialAccount.objects.create(
        workspace=ws,
        platform="linkedin_personal",
        account_platform_id="li-1",
        account_name="Acct",
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )
    return org, ws, sa


class ProposedPublishAtServiceTests(TestCase):
    """create_post stores the optional proposal independent of status."""

    def setUp(self):
        self.org, self.ws, self.sa = _make_workspace()

    def test_create_post_stores_proposed(self):
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="hi",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
        )
        # Re-fetch so this proves persistence, not just the in-memory attribute
        # (a missing migration/column would otherwise pass silently).
        post = Post.objects.get(pk=post.pk)
        self.assertEqual(post.proposed_publish_at, PROPOSED_LOCAL)

    def test_create_post_defaults_to_none(self):
        post = create_post(workspace=self.ws, social_account=self.sa, caption="hi", status="draft")
        self.assertIsNone(post.proposed_publish_at)

    def test_scheduling_clears_proposed(self):
        # create_post(status='scheduled') routes through sync_post_scheduled_at,
        # which now drops any proposal centrally — the two never coexist.
        when = timezone.now() + timedelta(days=10)
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="hi",
            status="scheduled",
            scheduled_at=when,
            proposed_publish_at=PROPOSED_LOCAL,
        )
        post = Post.objects.get(pk=post.pk)
        self.assertIsNotNone(post.scheduled_at)
        self.assertIsNone(post.proposed_publish_at)


class ProposedPublishAtSaveTests(TestCase):
    """POST /workspace/<id>/composer/compose/save/ proposed-time handling."""

    def setUp(self):
        self.user = User.objects.create_user(
            email="owner@example.com",
            password="testpass123",
            tos_accepted_at=timezone.now(),
        )
        self.org, self.ws, self.sa = _make_workspace()
        OrgMembership.objects.create(user=self.user, organization=self.org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=self.user, workspace=self.ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        self.client.force_login(self.user)
        self.save_url = reverse("composer:save_post", kwargs={"workspace_id": self.ws.id})

    def _edit_save_url(self, post_id):
        return reverse("composer:save_post_edit", kwargs={"workspace_id": self.ws.id, "post_id": post_id})

    def _latest(self):
        return Post.objects.filter(workspace=self.ws).order_by("-created_at").first()

    def test_save_draft_captures_proposed_in_workspace_tz(self):
        resp = self.client.post(
            self.save_url,
            data={
                "action": "save_draft",
                "title": "t",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": "2027-09-01",
                "scheduled_time": "09:00",
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        post = self._latest()
        self.assertEqual(post.proposed_publish_at, PROPOSED_LOCAL)
        # A proposal is NOT a schedule — the publisher column stays empty.
        self.assertIsNone(post.scheduled_at)

    def test_a_post_started_on_a_calendar_day_defaults_to_noon(self):
        resp = self.client.get(
            reverse("composer:compose", kwargs={"workspace_id": self.ws.id}), {"scheduled_date": "2027-09-01"}
        )
        self.assertEqual(resp.context["form"].initial["scheduled_time"], "12:00")

    def test_a_new_post_without_a_day_starts_today_at_noon(self):
        resp = self.client.get(reverse("composer:compose", kwargs={"workspace_id": self.ws.id}))

        initial = resp.context["form"].initial
        self.assertEqual(initial["scheduled_date"], timezone.now().astimezone(BERLIN).date().isoformat())
        self.assertEqual(initial["scheduled_time"], "12:00")

    def test_a_draft_made_without_a_day_opens_today_at_noon(self):
        # As the Radar's "Schedule post" leaves it: a draft with no time at all.
        post = Post.objects.create(workspace=self.ws, author=self.user, caption="offer")
        PlatformPost.objects.create(post=post, social_account=self.sa, status="draft")

        resp = self.client.get(
            reverse("composer:compose_edit", kwargs={"workspace_id": self.ws.id, "post_id": post.id})
        )

        initial = resp.context["form"].initial
        self.assertEqual(initial["scheduled_date"], timezone.now().astimezone(BERLIN).date().isoformat())
        self.assertEqual(initial["scheduled_time"], "12:00")

    def test_save_draft_with_a_day_but_no_time_proposes_noon(self):
        self.client.post(
            self.save_url,
            data={
                "action": "save_draft",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": "2027-09-01",
                "scheduled_time": "",
            },
        )
        self.assertEqual(self._latest().proposed_publish_at, datetime(2027, 9, 1, 12, 0, tzinfo=BERLIN))

    def test_autosave_puts_the_new_draft_on_its_calendar_day(self):
        self.client.post(
            reverse("composer:autosave", kwargs={"workspace_id": self.ws.id}),
            data={"caption": "body", "selected_accounts": str(self.sa.id), "scheduled_date": "2027-09-01"},
        )
        post = self._latest()
        self.assertEqual(post.proposed_publish_at, datetime(2027, 9, 1, 12, 0, tzinfo=BERLIN))
        self.assertIsNone(post.scheduled_at)

    def test_save_draft_blank_clears_proposed(self):
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="body",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
            author=self.user,
        )
        resp = self.client.post(
            self._edit_save_url(post.id),
            data={
                "action": "save_draft",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": "",
                "scheduled_time": "",
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        post.refresh_from_db()
        self.assertIsNone(post.proposed_publish_at)

    def test_schedule_clears_proposed_and_sets_scheduled(self):
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="body",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
            author=self.user,
        )
        resp = self.client.post(
            self._edit_save_url(post.id),
            data={
                "action": "schedule",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": "2027-09-01",
                "scheduled_time": "09:00",
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        post.refresh_from_db()
        self.assertIsNone(post.proposed_publish_at)
        self.assertIsNotNone(post.scheduled_at)
        self.assertTrue(post.platform_posts.filter(status="scheduled").exists())

    def test_save_draft_on_scheduled_post_leaves_schedule_untouched(self):
        when = timezone.now().astimezone(BERLIN).replace(microsecond=0) + timedelta(days=30)
        post = Post.objects.create(workspace=self.ws, author=self.user, caption="x", scheduled_at=when)
        PlatformPost.objects.create(post=post, social_account=self.sa, status="scheduled", scheduled_at=when)
        resp = self.client.post(
            self._edit_save_url(post.id),
            data={
                "action": "save_draft",
                "caption": "x",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": "2027-09-01",
                "scheduled_time": "09:00",
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        post.refresh_from_db()
        # Already-scheduled → the panel is the live schedule, not a proposal.
        self.assertIsNone(post.proposed_publish_at)
        self.assertEqual(post.scheduled_at, when)
        self.assertTrue(post.platform_posts.filter(status="scheduled").exists())

    def _scheduled_post(self, when):
        post = Post.objects.create(workspace=self.ws, author=self.user, caption="x", scheduled_at=when)
        row = PlatformPost.objects.create(post=post, social_account=self.sa, status="scheduled", scheduled_at=when)
        return post, row

    def _back_to_draft(self, post, **extra):
        data = {
            "action": "back_to_draft",
            "caption": "x",
            "tags": "",
            "selected_accounts": str(self.sa.id),
            "scheduled_date": "2027-09-01",
            "scheduled_time": "09:00",
        }
        data.update(extra)
        return self.client.post(self._edit_save_url(post.id), data=data)

    def test_back_to_draft_takes_the_post_out_of_the_schedule_and_keeps_its_day(self):
        post, row = self._scheduled_post(PROPOSED_LOCAL)

        resp = self._back_to_draft(post, caption="edited on the way out")

        self.assertIn(resp.status_code, (200, 204, 302))
        row.refresh_from_db()
        self.assertEqual(row.status, "draft")
        self.assertIsNone(row.scheduled_at)
        post = Post.objects.get(pk=post.pk)
        self.assertEqual(post.caption, "edited on the way out")
        # Nothing left for the publisher's fallback to the post's own time.
        self.assertIsNone(post.scheduled_at)
        self.assertEqual(post.proposed_publish_at, PROPOSED_LOCAL)

    def test_back_to_draft_leaves_a_published_sibling_alone(self):
        post, row = self._scheduled_post(PROPOSED_LOCAL)
        other = SocialAccount.objects.create(
            workspace=self.ws,
            platform="bluesky",
            account_platform_id="bs-1",
            account_name="Bluesky",
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        live = PlatformPost.objects.create(
            post=post, social_account=other, status="published", published_at=timezone.now()
        )

        resp = self._back_to_draft(post, selected_accounts=f"{self.sa.id},{other.id}")

        self.assertIn(resp.status_code, (200, 204, 302))
        row.refresh_from_db()
        live.refresh_from_db()
        self.assertEqual((row.status, live.status), ("draft", "published"))

    def test_back_to_draft_on_a_post_no_longer_scheduled_is_refused(self):
        post = create_post(workspace=self.ws, social_account=self.sa, caption="x", status="draft", author=self.user)

        resp = self._back_to_draft(post, caption="typed on a stale page")

        self.assertEqual(resp.status_code, 409)
        self.assertIn("schedule", resp.json()["errors"])
        post.refresh_from_db()
        self.assertEqual(post.caption, "x")

    def test_only_a_scheduled_post_offers_back_to_draft(self):
        scheduled, _row = self._scheduled_post(timezone.now() + timedelta(days=30))
        draft = create_post(workspace=self.ws, social_account=self.sa, caption="x", status="draft", author=self.user)

        def offered(post):
            resp = self.client.get(
                reverse("composer:compose_edit", kwargs={"workspace_id": self.ws.id, "post_id": post.id})
            )
            return resp.context["show_back_to_draft_button"], 'value="back_to_draft"' in resp.content.decode()

        self.assertEqual(offered(scheduled), (True, True))
        self.assertEqual(offered(draft), (False, False))

    def test_edit_prefills_the_proposed_time(self):
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="x",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
            author=self.user,
        )
        resp = self.client.get(
            reverse("composer:compose_edit", kwargs={"workspace_id": self.ws.id, "post_id": post.id})
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context["post_is_scheduled"])
        body = resp.content.decode("utf-8")
        self.assertIn('value="2027-09-01"', body)

    # The assertions read the English month and copy.
    @override_settings(LANGUAGE_CODE="en-us")
    def test_drafts_list_renders_proposed_badge(self):
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="x",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
            author=self.user,
        )
        self.assertEqual(post.platform_posts.get().status, "draft")
        resp = self.client.get(reverse("composer:drafts_list", kwargs={"workspace_id": self.ws.id}))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        # The proposed-time badge renders with its distinguishing title + accent
        # and the "Proposed Publishing <datetime>" copy.
        self.assertIn('title="Proposed publishing time"', body)
        self.assertIn("Proposed Publishing", body)
        # Rendered in the workspace timezone (Europe/Berlin, UTC+2 on this date),
        # not server/UTC time.
        self.assertIn("Sep 1, 9:00", body)
        self.assertNotIn("Sep 1, 7:00", body)

    def test_submit_for_approval_with_blank_panel_preserves_proposed(self):
        # A proposal set via the API must survive being routed through approval
        # even when the submit POST carries no schedule-panel values.
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="body",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
            author=self.user,
        )
        resp = self.client.post(
            self._edit_save_url(post.id),
            data={
                "action": "submit_for_approval",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": "",
                "scheduled_time": "",
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        post.refresh_from_db()
        self.assertEqual(post.proposed_publish_at, PROPOSED_LOCAL)
        self.assertTrue(post.platform_posts.filter(status="pending_review").exists())

    def test_chip_transition_to_scheduled_clears_proposed(self):
        # The per-account chip endpoint bypasses the service layer; it must
        # still drop the proposal when it commits a child to publishing.
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="body",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
            author=self.user,
        )
        pp = post.platform_posts.get()
        url = reverse(
            "composer:transition_platform_post",
            kwargs={"workspace_id": self.ws.id, "post_id": post.id, "platform_post_id": pp.id},
        )
        resp = self.client.post(url, data={"target_status": "scheduled"})
        self.assertEqual(resp.status_code, 200)
        post.refresh_from_db()
        self.assertIsNone(post.proposed_publish_at)
        # The clear must not disturb the scheduling aggregate the publisher reads.
        self.assertIsNone(post.scheduled_at)
        pp.refresh_from_db()
        self.assertEqual(pp.status, "scheduled")

    def test_publisher_fallback_still_picks_up_scheduled_post(self):
        # Regression guard for the publish path: a scheduled child with NULL
        # scheduled_at must stay "due" via the Post.scheduled_at Coalesce
        # fallback. The proposal handling must never disturb that aggregate,
        # else such a post would silently never publish.
        from apps.publisher.engine import PublishEngine

        past = timezone.now() - timedelta(minutes=5)
        post = Post.objects.create(workspace=self.ws, author=self.user, caption="x", scheduled_at=past)
        pp = PlatformPost.objects.create(post=post, social_account=self.sa, status="scheduled", scheduled_at=None)
        due_ids = {d.id for d in PublishEngine()._get_due_platform_posts()}
        self.assertIn(pp.id, due_ids)

    # --- Queue actions must ignore the prefilled Schedule-panel date ----------
    # Editing a draft prefills scheduled_date/time from its proposed/scheduled
    # time. The queue actions must NOT treat that date as a slot floor (which
    # bumped posts to next week); "Next Available" and "Prioritise" both use the
    # soonest open slot.

    def _setup_daily_slots_and_queue(self):
        """Give the account a 09:00 slot every day + a queue, so the soonest
        open slot is always within ~1 day — well before any far-future floor."""
        from apps.calendar.models import PostingSlot, Queue

        for day in range(7):
            PostingSlot.objects.create(social_account=self.sa, day_of_week=day, time=time(9, 0))
        return Queue.objects.create(workspace=self.ws, name="Q", social_account=self.sa)

    def test_add_to_queue_ignores_prefilled_schedule_date_as_floor(self):
        self._setup_daily_slots_and_queue()
        floor = timezone.now() + timedelta(days=14)
        local = floor.astimezone(BERLIN)
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="body",
            status="draft",
            proposed_publish_at=floor,
            author=self.user,
        )
        resp = self.client.post(
            self._edit_save_url(post.id),
            data={
                "action": "add_to_queue",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                # The real prefilled form submits these (from the proposed time).
                "scheduled_date": local.strftime("%Y-%m-%d"),
                "scheduled_time": local.strftime("%H:%M"),
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        pp = post.platform_posts.get(social_account=self.sa)
        pp.refresh_from_db()
        self.assertIsNotNone(pp.scheduled_at)
        # Soonest 09:00 slot is within ~1 day — NOT floored to +14d.
        self.assertLess(pp.scheduled_at, timezone.now() + timedelta(days=3))

    def test_add_to_queue_priority_ignores_prefilled_schedule_date_as_floor(self):
        self._setup_daily_slots_and_queue()
        floor = timezone.now() + timedelta(days=14)
        local = floor.astimezone(BERLIN)
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="body",
            status="draft",
            proposed_publish_at=floor,
            author=self.user,
        )
        resp = self.client.post(
            self._edit_save_url(post.id),
            data={
                "action": "add_to_queue_priority",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": local.strftime("%Y-%m-%d"),
                "scheduled_time": local.strftime("%H:%M"),
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        pp = post.platform_posts.get(social_account=self.sa)
        pp.refresh_from_db()
        self.assertIsNotNone(pp.scheduled_at)
        # Prioritise lands on the earliest slot, ignoring the prefilled date.
        self.assertLess(pp.scheduled_at, timezone.now() + timedelta(days=3))

    def test_add_to_queue_new_post_uses_global_next_slot(self):
        # The calendar "+" CTA opens a NEW post with scheduled_date prefilled to
        # the clicked day. After dropping the floor, queueing uses the global
        # next slot and no longer biases toward that day.
        self._setup_daily_slots_and_queue()
        clicked_day = timezone.now() + timedelta(days=10)
        local = clicked_day.astimezone(BERLIN)
        resp = self.client.post(
            self.save_url,
            data={
                "action": "add_to_queue",
                "caption": "body",
                "tags": "",
                "selected_accounts": str(self.sa.id),
                "scheduled_date": local.strftime("%Y-%m-%d"),
                "scheduled_time": local.strftime("%H:%M"),
            },
        )
        self.assertIn(resp.status_code, (200, 204, 302))
        post = self._latest()
        pp = post.platform_posts.get(social_account=self.sa)
        self.assertIsNotNone(pp.scheduled_at)
        self.assertLess(pp.scheduled_at, timezone.now() + timedelta(days=3))


class ProposedDraftOnCalendarTests(TestCase):
    """A draft with a proposed time sits on that day; one with no date is listed above the month."""

    setUp = ProposedPublishAtSaveTests.setUp

    def _month(self):
        return self.client.get(
            reverse("calendar:calendar", kwargs={"workspace_id": self.ws.id}),
            {"view": "month", "date": "2027-09-01", "mode": "calendar"},
        )

    def test_a_proposed_draft_is_placed_on_its_day(self):
        post = create_post(
            workspace=self.ws,
            social_account=self.sa,
            caption="proposed",
            status="draft",
            proposed_publish_at=PROPOSED_LOCAL,
            author=self.user,
        )

        weeks = self._month().context["calendar_weeks"]

        day = next(d for week in weeks for d in week if d["date"] == PROPOSED_LOCAL.date())
        self.assertIn(post.id, [pp.post_id for pp in day["posts"]])


class BackToDraftCommitsTests(TransactionTestCase):
    """Back to draft locks the rows it moves, so it has to work where a request
    runs: outside any transaction of the caller's."""

    def test_back_to_draft_runs_without_a_surrounding_transaction(self):
        user = User.objects.create_user(
            email="owner@example.com", password="testpass123", tos_accepted_at=timezone.now()
        )
        org, ws, sa = _make_workspace()
        OrgMembership.objects.create(user=user, organization=org, org_role=OrgMembership.OrgRole.OWNER)
        WorkspaceMembership.objects.create(
            user=user, workspace=ws, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
        )
        when = timezone.now() + timedelta(days=30)
        post = Post.objects.create(workspace=ws, author=user, caption="x", scheduled_at=when)
        row = PlatformPost.objects.create(post=post, social_account=sa, status="scheduled", scheduled_at=when)
        self.client.force_login(user)

        resp = self.client.post(
            reverse("composer:save_post_edit", kwargs={"workspace_id": ws.id, "post_id": post.id}),
            data={"action": "back_to_draft", "caption": "x", "tags": "", "selected_accounts": str(sa.id)},
        )

        self.assertIn(resp.status_code, (200, 204, 302))
        row.refresh_from_db()
        post.refresh_from_db()
        self.assertEqual(row.status, "draft")
        self.assertIsNone(post.scheduled_at)
