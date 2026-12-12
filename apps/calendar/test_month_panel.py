"""The month the Publish page shows: the side panel and the list tabs."""

from datetime import timedelta

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.composer.models import PlatformPost, Post
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace

pytestmark = pytest.mark.django_db


def _account(workspace, platform):
    return SocialAccount.objects.create(
        workspace=workspace,
        platform=platform,
        account_platform_id=f"{platform}-{workspace.id}",
        account_name=platform,
        connection_status=SocialAccount.ConnectionStatus.CONNECTED,
    )


def _post(account, when, status="scheduled", caption="post"):
    post = Post.objects.create(workspace=account.workspace, caption=caption)
    return PlatformPost.objects.create(post=post, social_account=account, scheduled_at=when, status=status)


@pytest.fixture
def workspace(organization):
    return Workspace.objects.create(organization=organization, name="Acme Social")


@pytest.fixture
def client_in(workspace, org_owner):
    WorkspaceMembership.objects.create(
        user=org_owner, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    client = Client()
    client.force_login(org_owner)
    return client


def _month(client, workspace, **params):
    url = reverse("calendar:calendar", kwargs={"workspace_id": workspace.id})
    return client.get(url, {"mode": "calendar", "view": "month"} | params)


def test_summary_counts_this_workspaces_posts_per_platform(workspace, client_in, organization):
    soon = timezone.now() + timedelta(hours=1)
    instagram = _account(workspace, "instagram")
    facebook = _account(workspace, "facebook")
    _post(instagram, soon)
    _post(instagram, soon)
    _post(facebook, soon)
    other = Workspace.objects.create(organization=organization, name="Other")
    _post(_account(other, "instagram"), soon)

    summary = _month(client_in, workspace, date=soon.date().isoformat()).context["month_summary"]

    assert summary["total"] == 3
    assert [(p["platform"], p["count"]) for p in summary["platforms"]] == [("instagram", 2), ("facebook", 1)]


def test_upcoming_posts_are_future_still_due_and_of_this_workspace_only(workspace, client_in, organization):
    now = timezone.now()
    account = _account(workspace, "instagram")
    due = _post(account, now + timedelta(hours=2), caption="due")
    _post(account, now + timedelta(hours=1), status="published", caption="already out")
    _post(account, now + timedelta(hours=1), status="failed", caption="failed")
    _post(account, now - timedelta(hours=1), caption="past")
    other = Workspace.objects.create(organization=organization, name="Other")
    _post(_account(other, "instagram"), now + timedelta(minutes=5), caption="other workspace")

    upcoming = _month(client_in, workspace).context["upcoming_posts"]

    assert [item["pp"].id for item in upcoming] == [due.id]


def test_upcoming_posts_follow_the_platform_filter(workspace, client_in):
    soon = timezone.now() + timedelta(hours=1)
    _post(_account(workspace, "instagram"), soon)
    facebook_post = _post(_account(workspace, "facebook"), soon + timedelta(minutes=5))

    upcoming = _month(client_in, workspace, platform="facebook").context["upcoming_posts"]

    assert [item["pp"].id for item in upcoming] == [facebook_post.id]


@pytest.mark.parametrize("view", ["week", "day"])
def test_week_and_day_views_have_the_side_panel_too(workspace, client_in, view):
    soon = timezone.now() + timedelta(hours=1)
    due = _post(_account(workspace, "instagram"), soon)

    context = _month(client_in, workspace, view=view, date=soon.date().isoformat()).context

    assert context["month_summary"]["total"] == 1
    assert [item["pp"].id for item in context["upcoming_posts"]] == [due.id]


def test_a_week_inside_one_month_names_the_month_once():
    from datetime import date

    from django.utils import translation

    from apps.calendar.services import week_label

    # Month names come from Django's own catalogue; the range's wording from
    # ours, which CI runs without compiling, so only the parts are checked.
    with translation.override("pt-br"):
        label = week_label(date(2026, 11, 9), date(2026, 11, 15))
        assert label.count("Novembro") == 1
        assert "9–15" in label
        assert "2026" in label
        assert "Dezembro" in week_label(date(2026, 11, 30), date(2026, 12, 6))


def _tab(client, workspace, tab, **params):
    url = reverse(f"calendar:publish_tab_{tab}", kwargs={"workspace_id": workspace.id})
    return client.get(url, params, HTTP_HX_REQUEST="true")


def test_list_tabs_show_only_the_month_chosen_and_count_the_same(workspace, client_in):
    from datetime import UTC, datetime

    account = _account(workspace, "instagram")
    in_november = _post(account, datetime(2026, 11, 20, 12, tzinfo=UTC))
    _post(account, datetime(2026, 12, 2, 12, tzinfo=UTC))

    response = _tab(client_in, workspace, "queue", date="2026-11-01")

    assert [pp.id for pp in response.context["platform_posts"]] == [in_november.id]
    assert response.context["queue_count"] == 1
    assert response.context["month_summary"]["total"] == 1
    assert b'id="cal-side-panel" class="cal-side" hx-swap-oob="true"' in response.content


def test_an_undated_draft_is_listed_in_every_month(workspace, client_in):
    undated = _post(_account(workspace, "instagram"), None, status="draft")

    for month in ("2026-01-01", "2026-11-01"):
        response = _tab(client_in, workspace, "drafts", date=month)
        assert [pp.id for pp in response.context["platform_posts"]] == [undated.id]


def _board(client, workspace, **params):
    url = reverse("calendar:calendar", kwargs={"workspace_id": workspace.id})
    return client.get(url, {"mode": "board"} | params, HTTP_HX_REQUEST="true")


def _board_ids(response):
    return {pp.id for entry in response.context["status_board"] for pp in entry["cards"]}


def test_board_shows_the_month_chosen_plus_undated_cards(workspace, client_in):
    from datetime import UTC, datetime

    account = _account(workspace, "instagram")
    in_november = _post(account, datetime(2026, 11, 20, 12, tzinfo=UTC))
    _post(account, datetime(2026, 12, 2, 12, tzinfo=UTC))
    undated = _post(account, None, status="draft")

    response = _board(client_in, workspace, date="2026-11-01", _columns="1")

    assert _board_ids(response) == {in_november.id, undated.id}
    assert [t.name for t in response.templates][0] == "calendar/partials/_board_columns.html"


def test_board_follows_the_platform_filter(workspace, client_in):
    soon = timezone.now() + timedelta(hours=1)
    _post(_account(workspace, "instagram"), soon)
    facebook_post = _post(_account(workspace, "facebook"), soon)

    response = _board(client_in, workspace, platform="facebook", _columns="1")

    assert _board_ids(response) == {facebook_post.id}


def _day(client, workspace, **params):
    url = reverse("calendar:day_posts", kwargs={"workspace_id": workspace.id})
    return client.get(url, params, HTTP_HX_REQUEST="true")


def test_day_pop_up_lists_only_that_day_of_this_workspace(workspace, client_in, organization):
    from datetime import UTC, datetime

    account = _account(workspace, "instagram")
    on_the_day = _post(account, datetime(2026, 11, 20, 12, tzinfo=UTC))
    _post(account, datetime(2026, 11, 21, 12, tzinfo=UTC))
    other = Workspace.objects.create(organization=organization, name="Other")
    _post(_account(other, "instagram"), datetime(2026, 11, 20, 13, tzinfo=UTC))

    response = _day(client_in, workspace, date="2026-11-20")

    assert response.status_code == 200
    assert [pp.id for pp in response.context["platform_posts"]] == [on_the_day.id]


def test_day_pop_up_refuses_a_workspace_the_user_is_not_in(client_in, organization):
    other = Workspace.objects.create(organization=organization, name="Other")

    assert _day(client_in, other, date="2026-11-20").status_code == 403


@pytest.mark.parametrize(
    ("platform", "fmt", "ratio"),
    [
        ("instagram", "story", "9:16"),
        ("instagram", "reel", "9:16"),
        ("instagram", "default", "4:5 – 1.91:1"),
        ("facebook", "default", "1:1 / 4:5"),
        ("youtube", "default", "16:9"),
    ],
)
def test_the_post_card_shows_the_format_and_its_proportion(workspace, client_in, platform, fmt, ratio):
    pp = _post(_account(workspace, platform), timezone.now() + timedelta(days=1))
    pp.format = fmt
    pp.save(update_fields=["format"])

    url = reverse("calendar:post_card", kwargs={"workspace_id": workspace.id, "platform_post_id": pp.id})
    body = client_in.get(url).content.decode()

    assert f"{pp.get_format_display()} ({ratio})" in body


def test_without_a_channel_the_calendar_is_still_drawn_under_the_invitation_to_connect(workspace, client_in):
    connect = reverse("social_accounts:connect", kwargs={"workspace_id": workspace.id})
    page = reverse("calendar:calendar", kwargs={"workspace_id": workspace.id})

    for mode, drawn in (("calendar", 'id="calendar-content"'), ("list", 'id="tab-content"'), ("board", "sb-board")):
        body = client_in.get(page, {"mode": mode}).content.decode()
        assert connect in body
        assert 'id="publish-body"' in body and drawn in body

    _account(workspace, "instagram")

    assert connect not in client_in.get(page).content.decode()


def _channelless(workspace, when, caption="art ready, no account yet"):
    return Post.objects.create(workspace=workspace, caption=caption, proposed_publish_at=when)


def test_a_draft_with_no_account_shows_on_its_day_in_every_view_of_its_workspace_only(
    workspace, client_in, organization
):
    from datetime import UTC, datetime

    draft = _channelless(workspace, datetime(2026, 11, 20, 12, tzinfo=UTC))
    other = Workspace.objects.create(organization=organization, name="Other")
    _channelless(other, datetime(2026, 11, 20, 12, tzinfo=UTC))

    month = _month(client_in, workspace, date="2026-11-01")
    on_the_grid = [
        (day["date"].isoformat(), pp.post_id)
        for week in month.context["calendar_weeks"]
        for day in week
        for pp in day["posts"]
    ]
    assert on_the_grid == [("2026-11-20", draft.id)]
    assert month.context["month_summary"]["total"] == 1
    edit_url = reverse("composer:compose_edit", kwargs={"workspace_id": workspace.id, "post_id": draft.id})
    assert edit_url in month.content.decode()

    for view in ("week", "day"):
        body = _month(client_in, workspace, view=view, date="2026-11-20").content.decode()
        assert edit_url in body

    assert [pp.post_id for pp in _day(client_in, workspace, date="2026-11-20").context["platform_posts"]] == [draft.id]

    drafts = _tab(client_in, workspace, "drafts", date="2026-11-01")
    assert [pp.post_id for pp in drafts.context["platform_posts"]] == [draft.id]
    assert drafts.context["drafts_count"] == 1
    assert _tab(client_in, workspace, "drafts", date="2026-12-01").context["drafts_count"] == 0

    board = _board(client_in, workspace, date="2026-11-01")
    cards = {entry["column"].key: [pp.post_id for pp in entry["cards"]] for entry in board.context["status_board"]}
    assert cards["draft"] == [draft.id]
    assert edit_url in board.content.decode()


def test_a_draft_with_no_account_leaves_when_a_filter_asks_for_an_account_or_another_status(workspace, client_in):
    from datetime import UTC, datetime

    _channelless(workspace, datetime(2026, 11, 20, 12, tzinfo=UTC))

    for params in ({"platform": "instagram"}, {"status": "scheduled"}):
        month = _month(client_in, workspace, date="2026-11-01", **params)
        assert month.context["month_summary"]["total"] == 0
    assert _month(client_in, workspace, date="2026-11-01", status="draft").context["month_summary"]["total"] == 1
    assert _tab(client_in, workspace, "drafts", date="2026-11-01", platform="instagram").context["drafts_count"] == 0


def test_once_an_account_is_picked_the_draft_is_listed_by_its_row_alone(workspace, client_in):
    from datetime import UTC, datetime

    draft = _channelless(workspace, datetime(2026, 11, 20, 12, tzinfo=UTC))
    row = PlatformPost.objects.create(post=draft, social_account=_account(workspace, "instagram"))

    listed = _day(client_in, workspace, date="2026-11-20").context["platform_posts"]

    assert [pp.id for pp in listed] == [row.id]


@pytest.mark.django_db
def test_campaigns_running_together_each_keep_a_lane_for_the_week(workspace, client_in):
    from datetime import date

    from apps.calendar.models import CustomCalendarEvent
    from apps.calendar.services import events_by_date
    from apps.calendar.views import _campaign_lanes

    def campaign(title, first, last):
        return CustomCalendarEvent.objects.create(
            workspace=workspace, title=title, start_date=date(2030, 12, first), end_date=date(2030, 12, last)
        )

    long, short, late = campaign("Longa", 2, 6), campaign("Curta", 3, 4), campaign("Tardia", 5, 8)
    week = [date(2030, 12, day) for day in range(2, 9)]
    lanes = _campaign_lanes(week, events_by_date(workspace, week[0], week[-1]))
    titles = [[event and event.title for event in lanes[day]] for day in week]
    assert titles == [
        ["Longa"],
        ["Longa", "Curta"],
        ["Longa", "Curta"],
        # The lane the short one left is taken by the next campaign.
        ["Longa", "Tardia"],
        ["Longa", "Tardia"],
        # A campaign stays in its lane after the one above it ends: the strip is left empty.
        [None, "Tardia"],
        [None, "Tardia"],
    ]
    assert {long.pk, short.pk, late.pk} == {event.pk for row in lanes.values() for event in row if event}

    page = _month(client_in, workspace, date="2030-12-02").content.decode()
    assert page.count("cal-campaign-gap") == 2


def test_the_lists_menu_offers_the_whole_post_when_it_goes_to_several_accounts(workspace, client_in):
    soon = timezone.now() + timedelta(hours=1)
    instagram = _account(workspace, "instagram")
    alone = _post(instagram, soon, status="draft", caption="alone")
    together = _post(instagram, soon, status="draft", caption="together")
    PlatformPost.objects.create(post=together.post, social_account=_account(workspace, "facebook"))

    response = _tab(client_in, workspace, "drafts")

    rows = {pp.id: pp.group_editable for pp in response.context["platform_posts"]}
    assert rows[alone.id] is False
    assert rows[together.id] is True
    body = response.content.decode()
    edit = "composer:compose_edit"
    assert f'href="{reverse(edit, kwargs={"workspace_id": workspace.id, "post_id": together.post_id})}"' in body
    assert f'href="{reverse(edit, kwargs={"workspace_id": workspace.id, "post_id": alone.post_id})}"' not in body
