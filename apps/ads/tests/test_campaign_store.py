"""The stored copy of campaigns: what a sync keeps, what the pages read from it,
and who may ask for a sync."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.ads import campaign_store, pinterest, services
from apps.ads.models import AdsCampaign, AdsConnection
from apps.ads.services import AdsError, Snapshot
from apps.ads.tasks import sync_ads_campaigns, sync_all_ads_campaigns
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.workspaces.models import Workspace
from providers.meta_ads import Insights


@pytest.fixture(autouse=True)
def _empty_cache():
    from django.core.cache import cache

    cache.clear()


def _queued_syncs(connection):
    from background_task.models import Task

    return Task.objects.filter(
        task_name="apps.ads.tasks.sync_ads_campaigns", task_params__contains=str(connection.pk)
    ).count()


def _workspace(organization, name="Loja"):
    return Workspace.objects.create(organization=organization, name=name)


def _connection(workspace, platform=AdsConnection.Platform.PINTEREST, **changes):
    values = dict(
        workspace=workspace,
        platform=platform,
        access_token="token",
        token_expires_at=timezone.now() + timedelta(days=20),
        ad_account_id="549755885175",
        ad_account_name="Loja",
        currency="BRL",
        status=AdsConnection.Status.CONNECTED,
    )
    return AdsConnection.objects.create(**{**values, **changes})


def _snapshot(*rows, spend="12.50"):
    numbers = Insights(spend=Decimal(spend), impressions=800, cpc=Decimal("0.25"), campaign_id="1")
    before = Insights(spend=Decimal("5"), impressions=400, campaign_id="1")
    return Snapshot(
        rows=list(rows),
        campaigns={
            days: {"current": {"1": numbers}, "previous": None if days == 90 else {"1": before}}
            for days in services.RANGE_CHOICES
        },
        account={
            days: {
                "totals": numbers,
                "previous": None if days == 90 else before,
                "daily": [Insights(spend=Decimal("2"), impressions=10, date_start=timezone.localdate().isoformat())],
            }
            for days in services.RANGE_CHOICES
        },
        campaign_daily={
            "1": [
                Insights(
                    spend=Decimal("1.5"), impressions=7, link_clicks=3, date_start=timezone.localdate().isoformat()
                )
            ]
        },
    )


ROW = {"id": "1", "name": "Natal", "objective_type": "CONSIDERATION", "status": "ACTIVE", "daily_spend_cap": 30000000}
OTHER = {"id": "2", "name": "Antiga", "objective_type": "AWARENESS", "status": "ARCHIVED"}


def _sync(connection, *rows, **kwargs):
    with mock.patch.object(pinterest, "read_snapshot", return_value=_snapshot(*rows, **kwargs)):
        campaign_store.sync(connection)
    connection.refresh_from_db()


@pytest.mark.django_db
class TestStore:
    def test_a_sync_keeps_the_campaigns_and_their_numbers_for_every_period(self, organization):
        connection = _connection(_workspace(organization))
        _sync(connection, ROW, OTHER)

        campaigns = campaign_store.campaigns(connection, 30)
        assert [c.name for c in campaigns] == ["Natal", "Antiga"]
        natal = campaigns[0]
        assert natal.daily_budget == Decimal("30")
        assert natal.insights.spend == Decimal("12.50")
        assert natal.insights.cpc == Decimal("0.25")
        assert natal.previous.spend == Decimal("5")
        assert natal.compared
        # Pinterest has nothing before the 90 days: nothing is compared there.
        assert not campaign_store.campaigns(connection, 90)[0].compared
        # A campaign without numbers reads as zeros, not as missing.
        assert campaigns[1].insights.impressions == 0

        overview = campaign_store.overview(connection, 30)
        assert overview["totals"].impressions == 800
        assert overview["changes"]["spend"] is not None
        assert len(overview["series"]["days"]) == 30
        assert overview["series"]["spend"][-1] == 2.0
        assert campaign_store.overview(connection, 90)["changes"] == {}

        series = campaign_store.campaign_series(connection, "1", 7)
        assert len(series["days"]) == 7
        assert (series["spend"][-1], series["impressions"][-1], series["clicks"][-1]) == (1.5, 7, 3)
        assert sum(campaign_store.campaign_series(connection, "2", 7)["impressions"]) == 0

    def test_a_second_sync_replaces_the_copy_and_drops_what_is_gone(self, organization):
        connection = _connection(_workspace(organization))
        _sync(connection, ROW, OTHER)
        _sync(connection, {**ROW, "name": "Natal 2"}, spend="20")
        stored = AdsCampaign.objects.get(connection=connection)
        assert stored.name == "Natal 2"
        assert stored.workspace_id == connection.workspace_id
        assert campaign_store.campaigns(connection, 7)[0].insights.spend == Decimal("20")

    def test_a_refused_sync_leaves_the_copy_as_it_was(self, organization):
        connection = _connection(_workspace(organization))
        _sync(connection, ROW)
        with mock.patch.object(pinterest, "read_snapshot", side_effect=AdsError("no")), pytest.raises(AdsError):
            campaign_store.sync(connection)
        assert AdsCampaign.objects.filter(connection=connection).count() == 1

    def test_a_copy_of_another_ad_account_does_not_count(self, organization):
        connection = _connection(_workspace(organization))
        assert not campaign_store.is_synced(connection)
        _sync(connection, ROW)
        assert campaign_store.is_synced(connection)
        connection.ad_account_id = "999"
        assert not campaign_store.is_synced(connection)

    def test_a_changed_campaign_is_stored_again_keeping_its_numbers(self, organization):
        connection = _connection(_workspace(organization))
        _sync(connection, ROW)
        with mock.patch.object(pinterest, "_call", return_value={**ROW, "status": "PAUSED"}):
            campaign_store.refresh_campaign(connection, "1")
            campaign_store.refresh_campaign(connection, "3")
        paused = next(c for c in campaign_store.campaigns(connection, 30) if c.id == "1")
        assert paused.status == "PAUSED"
        assert paused.insights.spend == Decimal("12.50")
        assert AdsCampaign.objects.filter(connection=connection, campaign_id="3").exists()

    def test_meta_campaigns_are_read_back_by_metas_own_reader(self, organization):
        connection = _connection(_workspace(organization), AdsConnection.Platform.META, ad_account_id="act_77")
        row = {"id": "1", "name": "Vendas", "objective": "OUTCOME_SALES", "status": "ACTIVE", "daily_budget": "2500"}
        with mock.patch.object(services, "read_snapshot", return_value=_snapshot(row)):
            campaign_store.sync(connection)
        connection.refresh_from_db()
        campaign = campaign_store.campaigns(connection, 14)[0]
        assert campaign.daily_budget == Decimal("25")
        assert "act=77" in campaign.manager_url


def test_pinterests_daily_read_is_cut_into_pieces_it_can_answer():
    pieces = pinterest._chunks(("2026-09-02", "2026-11-30"), 30)
    assert pieces == [("2026-09-02", "2026-10-01"), ("2026-10-02", "2026-10-31"), ("2026-11-01", "2026-11-30")]
    assert pinterest._chunks(("2026-11-30", "2026-11-30"), 30) == [("2026-11-30", "2026-11-30")]


@pytest.mark.django_db
class TestPagesAndSync:
    def _member(self, workspace, email, role):
        from apps.accounts.models import User

        user = User.objects.create_user(email=email, password="x", tos_accepted_at=timezone.now())
        OrgMembership.objects.create(user=user, organization=workspace.organization, org_role="member")
        WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=role)
        client = Client()
        client.force_login(user)
        return client

    def test_a_preset_period_is_read_from_the_copy_without_calling_the_platform(self, organization):
        workspace = _workspace(organization)
        connection = _connection(workspace)
        _sync(connection, ROW)
        client = self._member(workspace, "v@example.com", "viewer")
        url = reverse("ads:pinterest_overview", kwargs={"workspace_id": workspace.id})
        with mock.patch.object(pinterest, "_call", side_effect=AssertionError("called Pinterest")):
            body = client.get(url, {"range": 30}).content.decode()
        assert "Natal" in body
        assert "adsSynced" in body

    def test_picking_a_campaign_shows_its_numbers_and_ignores_an_id_outside_the_account(self, organization):
        workspace = _workspace(organization)
        connection = _connection(workspace)
        _sync(connection, ROW, OTHER)
        client = self._member(workspace, "v@example.com", "viewer")
        url = reverse("ads:pinterest_overview", kwargs={"workspace_id": workspace.id})
        with mock.patch.object(pinterest, "_call", side_effect=AssertionError("called Pinterest")):
            picked = client.get(url, {"range": 30, "campaign": "1"})
            unknown = client.get(url, {"range": 30, "campaign": "999"})
        assert picked.context["selected"].name == "Natal"
        assert picked.context["overview"]["totals"].spend == Decimal("12.50")
        assert picked.context["overview"]["series"]["impressions"][-1] == 7
        assert 'data-selected="1"' in picked.content.decode()
        assert "selected" not in unknown.context
        assert unknown.context["overview"]["totals"].impressions == 800

    def test_a_custom_period_and_a_connection_without_a_copy_read_the_platform(self, organization):
        workspace = _workspace(organization)
        connection = _connection(workspace)
        client = self._member(workspace, "v@example.com", "viewer")
        url = reverse("ads:pinterest_overview", kwargs={"workspace_id": workspace.id})
        empty = {
            "totals": Insights(),
            "changes": {},
            "series": {"days": [], "spend": [], "impressions": [], "clicks": []},
        }
        with (
            mock.patch.object(pinterest, "account_overview", return_value=empty) as live,
            mock.patch.object(pinterest, "list_campaigns", return_value=[]),
        ):
            client.get(url, {"range": 30})
            assert live.call_count == 1
            _sync(connection, ROW)
            day = timezone.localdate() - timedelta(days=3)
            client.get(url, {"start": (day - timedelta(days=4)).isoformat(), "end": day.isoformat()})
            assert live.call_count == 2

    def test_the_button_syncs_now_and_tells_the_page_to_reload(self, organization):
        workspace = _workspace(organization)
        connection = _connection(workspace)
        client = self._member(workspace, "v@example.com", "viewer")
        url = reverse("ads:pinterest_sync", kwargs={"workspace_id": workspace.id})
        with mock.patch.object(pinterest, "read_snapshot", return_value=_snapshot(ROW)):
            response = client.post(url)
        assert response.status_code == 204
        triggers = json.loads(response["HX-Trigger"])
        assert triggers["adsSynced"] is True
        assert triggers["showToast"]["tone"] == "success"
        assert AdsCampaign.objects.filter(connection=connection).count() == 1

        with mock.patch.object(pinterest, "read_snapshot", side_effect=AdsError("Pinterest recusou")):
            refused = json.loads(client.post(url)["HX-Trigger"])
        assert refused["showToast"] == {"tone": "error", "title": "Pinterest recusou", "body": ""}
        assert "adsSynced" not in refused

    def test_one_brand_cannot_sync_or_read_another_brands_ad_account(self, organization):
        mine, theirs = _workspace(organization), _workspace(organization, "Outra")
        connection = _connection(theirs)
        _sync(connection, ROW)
        client = self._member(mine, "v@example.com", "viewer")
        for name in ("ads:pinterest_sync", "ads:sync"):
            with mock.patch.object(campaign_store, "sync") as sync:
                response = client.post(reverse(name, kwargs={"workspace_id": theirs.id}))
            assert response.status_code in (403, 404)
            sync.assert_not_called()
        assert not AdsCampaign.objects.for_workspace(mine.id).exists()


@pytest.mark.django_db
class TestHourlyTask:
    def test_only_connections_that_can_be_read_are_queued(self, organization):
        ready = _connection(_workspace(organization))
        _connection(_workspace(organization, "B"), status=AdsConnection.Status.ERROR)
        _connection(_workspace(organization, "C"), ad_account_id="")
        with mock.patch("apps.ads.tasks.sync_ads_campaigns") as queued:
            sync_all_ads_campaigns.task_function()
        queued.assert_called_once_with(str(ready.id))

    def test_a_refusal_does_not_fail_the_task_and_keeps_the_copy(self, organization):
        connection = _connection(_workspace(organization))
        _sync(connection, ROW)
        with mock.patch.object(pinterest, "read_snapshot", side_effect=AdsError("no")):
            sync_ads_campaigns.task_function(str(connection.id))
        sync_ads_campaigns.task_function("00000000-0000-0000-0000-000000000000")
        assert AdsCampaign.objects.filter(connection=connection).count() == 1

    def test_the_tasks_run_in_the_sync_lane(self):
        from apps.common.worker import SYNC_TASK_NAMES

        assert {"apps.ads.tasks.sync_all_ads_campaigns", "apps.ads.tasks.sync_ads_campaigns"} <= SYNC_TASK_NAMES


@pytest.mark.django_db
class TestFirstSync:
    """An ad account just chosen has no copy: without a sync of its own the pages
    read the platform on every load until the hourly task comes round."""

    def test_choosing_an_ad_account_queues_its_sync(self, organization):
        from providers.pinterest_ads import AdAccount

        connection = _connection(_workspace(organization), ad_account_id="", status=AdsConnection.Status.PENDING)
        pinterest._keep_account(connection, AdAccount(id="549755885175", name="Loja", currency="BRL", country="BR"))
        assert _queued_syncs(connection) == 1

    def test_an_account_that_already_has_its_copy_queues_nothing(self, organization):
        from providers.pinterest_ads import AdAccount

        connection = _connection(_workspace(organization))
        _sync(connection, ROW)
        pinterest._keep_account(connection, AdAccount(id="549755885175", name="Loja", currency="BRL", country="BR"))
        assert _queued_syncs(connection) == 0
        # Another account of the same sign-in has no copy: it is read.
        pinterest._keep_account(connection, AdAccount(id="777", name="Outra", currency="BRL", country="BR"))
        assert _queued_syncs(connection) == 1


@pytest.mark.django_db
class TestPageDrawsFromTheCopy:
    def _client(self, workspace):
        return TestPagesAndSync()._member(workspace, "v@example.com", "viewer")

    def test_a_preset_period_comes_with_the_page_and_calls_no_platform(self, organization):
        workspace = _workspace(organization)
        _sync(_connection(workspace), ROW)
        url = reverse("ads:pinterest_index", kwargs={"workspace_id": workspace.id})
        with mock.patch.object(pinterest, "_call", side_effect=AssertionError("called Pinterest")):
            body = self._client(workspace).get(url, {"range": 30}).content.decode()
        assert "Natal" in body
        assert 'hx-trigger="load"' not in body
        # It still reloads itself after "Sync".
        assert 'hx-trigger="adsSynced from:body"' in body

    def test_without_a_copy_the_page_shows_at_once_and_loads_its_numbers_after(self, organization):
        workspace = _workspace(organization)
        _connection(workspace)
        url = reverse("ads:pinterest_index", kwargs={"workspace_id": workspace.id})
        with mock.patch.object(pinterest, "_call", side_effect=AssertionError("called Pinterest")):
            body = self._client(workspace).get(url, {"range": 30}).content.decode()
        assert 'hx-trigger="load"' in body
        assert "Natal" not in body

    def test_a_custom_period_is_still_loaded_after_the_page(self, organization):
        workspace = _workspace(organization)
        _sync(_connection(workspace), ROW)
        url = reverse("ads:pinterest_index", kwargs={"workspace_id": workspace.id})
        day = timezone.localdate()
        query = {"start": (day - timedelta(days=3)).isoformat(), "end": day.isoformat()}
        with mock.patch.object(pinterest, "_call", side_effect=AssertionError("called Pinterest")):
            response = self._client(workspace).get(url, query)
        assert response.context["period"].custom
        assert 'hx-trigger="load"' in response.content.decode()


@pytest.mark.django_db
class TestKeptCampaignPage:
    def _body(self, client, workspace, **query):
        url = reverse("ads:pinterest_campaign_body", kwargs={"workspace_id": workspace.id, "campaign_id": "1"})
        return client.get(url, {"range": 30, **query})

    def test_reloading_a_campaign_reads_the_platform_once(self, organization):
        workspace = _workspace(organization)
        connection = _connection(workspace)
        client = TestPagesAndSync()._member(workspace, "v@example.com", "viewer")
        with mock.patch.object(pinterest, "campaign_detail", return_value={"totals": Insights(impressions=5)}) as read:
            first = self._body(client, workspace)
            again = self._body(client, workspace)
            other_period = self._body(client, workspace, range=7)
            assert read.call_count == 2
            # A change made here, or "Sync", reads it again.
            campaign_store.forget_details(connection)
            self._body(client, workspace)
            assert read.call_count == 3
        assert first.context["totals"].impressions == again.context["totals"].impressions == 5
        assert other_period.status_code == 200

    def test_a_refusal_is_never_kept(self, organization):
        workspace = _workspace(organization)
        _connection(workspace)
        client = TestPagesAndSync()._member(workspace, "v@example.com", "viewer")
        with mock.patch.object(pinterest, "campaign_detail", side_effect=AdsError("fora do ar")) as read:
            assert "fora do ar" in self._body(client, workspace).content.decode()
            assert "fora do ar" in self._body(client, workspace).content.decode()
        assert read.call_count == 2

    def test_what_one_connection_read_is_not_found_by_another(self, organization):
        ours = _connection(_workspace(organization))
        theirs = _connection(_workspace(organization, "Outra"), ad_account_id="999")
        assert campaign_store.kept_detail(ours, "1", "header", lambda: "ours") == "ours"
        # Their read runs, and decides on its own whether the campaign is theirs.
        with pytest.raises(AdsError):
            campaign_store.kept_detail(theirs, "1", "header", mock.Mock(side_effect=AdsError("not yours")))
        assert campaign_store.kept_detail(ours, "1", "header", mock.Mock(side_effect=AssertionError)) == "ours"
        # Changing the ad account leaves what was read for the old one behind.
        ours.ad_account_id = "888"
        assert campaign_store.kept_detail(ours, "1", "header", lambda: "new account") == "new account"

    def test_an_id_that_is_not_a_number_is_not_looked_up(self, organization):
        connection = _connection(_workspace(organization))
        read = mock.Mock(return_value="x")
        campaign_store.kept_detail(connection, "1:x", "header", read)
        campaign_store.kept_detail(connection, "1:x", "header", read)
        assert read.call_count == 2

    def test_a_sync_and_a_change_drop_what_was_kept(self, organization):
        connection = _connection(_workspace(organization))
        read = mock.Mock(return_value="x")
        campaign_store.kept_detail(connection, "1", "header", read)
        _sync(connection, ROW)
        campaign_store.kept_detail(connection, "1", "header", read)
        with mock.patch.object(pinterest, "_call", return_value=ROW):
            campaign_store.refresh_campaign(connection, "1")
        campaign_store.kept_detail(connection, "1", "header", read)
        assert read.call_count == 3


class TestPinterestAnalyticsRetry:
    """Pinterest answers 503 when an analytics request does not finish in its 7 seconds."""

    def _client(self, *answers):
        from providers.pinterest_ads import PinterestAdsClient

        client = PinterestAdsClient({"app_id": "a", "app_secret": "b"})
        return client, mock.patch.object(PinterestAdsClient, "_get", side_effect=list(answers))

    def _ask(self, client):
        return client._analytics(
            "token", "ad_accounts/1/analytics", {}, since="2026-11-01", until="2026-11-30", daily=False
        )

    def test_a_503_is_asked_again_and_answers(self):
        from providers.exceptions import APIError

        client, patch = self._client(APIError("didn't finish after 7 seconds", status_code=503), [])
        with patch as get:
            assert self._ask(client) == []
        assert get.call_count == 2

    def test_a_second_503_is_raised(self):
        from providers.exceptions import APIError

        slow = APIError("didn't finish after 7 seconds", status_code=503)
        client, patch = self._client(slow, slow)
        with patch as get, pytest.raises(APIError):
            self._ask(client)
        assert get.call_count == 2

    def test_another_refusal_is_not_asked_again(self):
        from providers.exceptions import APIError

        client, patch = self._client(APIError("bad request", status_code=400), [])
        with patch as get, pytest.raises(APIError):
            self._ask(client)
        assert get.call_count == 1
