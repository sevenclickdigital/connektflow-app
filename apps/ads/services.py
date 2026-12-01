"""Meta Ads for one workspace: the connection, its campaigns and their numbers.

Every call goes through the workspace's ``AdsConnection`` token, and every id
that arrives from the browser — ad account, Pixel, Page, campaign, ad set — is
checked against what Meta lists for that token and that ad account before it
is used. A Meta user can reach several ad accounts; the workspace only ever
touches the one it chose.

Campaigns made here are created with the campaign **paused** and its ad set and
ad active, so the campaign's own status is the one switch that starts and stops
spending.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext_lazy

from apps.credentials.models import resolve_platform_credentials
from providers import meta_ads
from providers.exceptions import ProviderError, RateLimitError, TokenExpiredError
from providers.facebook import FacebookProvider

from .models import AdsConnection

logger = logging.getLogger(__name__)

# The Meta app is the one Facebook Pages connect through.
CREDENTIAL_PLATFORM = "facebook"

OBJECTIVES = {
    "OUTCOME_AWARENESS": gettext_lazy("Awareness"),
    "OUTCOME_TRAFFIC": gettext_lazy("Traffic"),
    "OUTCOME_ENGAGEMENT": gettext_lazy("Engagement"),
    "OUTCOME_LEADS": gettext_lazy("Leads"),
    "OUTCOME_SALES": gettext_lazy("Sales"),
    "OUTCOME_APP_PROMOTION": gettext_lazy("App promotion"),
}
# What the simplified creation offers, and how each is delivered.
CREATABLE_OBJECTIVES = ("OUTCOME_AWARENESS", "OUTCOME_TRAFFIC", "OUTCOME_LEADS", "OUTCOME_SALES")
PIXEL_OBJECTIVES = {"OUTCOME_SALES": "PURCHASE", "OUTCOME_LEADS": "LEAD"}
OPTIMIZATION_GOALS = {
    "OUTCOME_AWARENESS": "REACH",
    "OUTCOME_TRAFFIC": "LINK_CLICKS",
    "OUTCOME_LEADS": "OFFSITE_CONVERSIONS",
    "OUTCOME_SALES": "OFFSITE_CONVERSIONS",
}

CALLS_TO_ACTION = {
    "LEARN_MORE": gettext_lazy("Learn more"),
    "SHOP_NOW": gettext_lazy("Shop now"),
    "ORDER_NOW": gettext_lazy("Order now"),
    "BOOK_NOW": gettext_lazy("Book now"),
    "SIGN_UP": gettext_lazy("Sign up"),
    "APPLY_NOW": gettext_lazy("Apply now"),
    "CONTACT_US": gettext_lazy("Contact us"),
    "GET_QUOTE": gettext_lazy("Get quote"),
    "SUBSCRIBE": gettext_lazy("Subscribe"),
    "DOWNLOAD": gettext_lazy("Download"),
    "GET_OFFER": gettext_lazy("Get offer"),
}

# Meta's own numbers for the genders an audience is narrowed to; none means everyone.
TARGET_GENDERS = {"1": gettext_lazy("Men"), "2": gettext_lazy("Women")}
AGE_MIN, AGE_MAX = 18, 65
# With Advantage+ audience the chosen ages are a suggestion: Meta only takes a
# hard minimum up to this age and no hard maximum.
ADVANTAGE_HARD_AGE_MIN = 25
# The countries offered (ISO 3166-1); the page names them in its own language.
AD_COUNTRIES = (
    "BR", "PT", "US", "AR", "AT", "AU", "BE", "BG", "BO", "CA", "CH", "CL", "CO", "CR", "CZ", "DE", "DK",
    "DO", "EC", "EE", "EG", "ES", "FI", "FR", "GB", "GR", "GT", "HK", "HN", "HR", "HU", "ID", "IE", "IL",
    "IN", "IS", "IT", "JP", "KE", "KR", "LT", "LU", "LV", "MA", "MX", "MY", "MZ", "NG", "NI", "NL", "NO",
    "NZ", "PA", "PE", "PH", "PL", "PR", "PY", "RO", "RS", "SA", "SE", "SG", "SI", "SK", "SV", "TH", "TR",
    "TW", "UA", "UY", "VE", "VN", "ZA", "AE", "AO", "CV",
)  # fmt: skip
# The one country whose states the form offers.
REGION_COUNTRY = "BR"

# Where the ad runs when the person chooses instead of Meta. Facebook is always
# one of them: Meta refuses a list of platforms without it.
AD_PLATFORMS = {
    "facebook": "Facebook",
    "instagram": "Instagram",
    "messenger": "Messenger",
    "audience_network": "Audience Network",
}
REQUIRED_PLATFORM = "facebook"
AD_DEVICES = {
    "mobile": gettext_lazy("Phones and tablets"),
    "desktop": pgettext_lazy("ad device", "Computers"),
}

AUTOMATIC_BID = "LOWEST_COST_WITHOUT_CAP"
BID_STRATEGIES = {
    AUTOMATIC_BID: gettext_lazy("Automatic"),
    "LOWEST_COST_WITH_BID_CAP": gettext_lazy("Bid cap"),
    "COST_CAP": gettext_lazy("Cost per result goal"),
}
# Reach has no result to cost: Meta takes a cost goal only for the other objectives.
COST_CAP_OBJECTIVES = frozenset({"OUTCOME_TRAFFIC", "OUTCOME_LEADS", "OUTCOME_SALES"})

# How long what the ad account offers the creation form is kept: the form reads
# it again on every step it checks.
CHOICES_CACHE_SECONDS = 5 * 60
CATALOGUE_CACHE_SECONDS = 24 * 60 * 60

# ``effective_status`` → (label, pill tone).
EFFECTIVE_STATUSES = {
    "ACTIVE": (gettext_lazy("Active"), "success"),
    "PAUSED": (gettext_lazy("Paused"), "neutral"),
    "CAMPAIGN_PAUSED": (gettext_lazy("Campaign paused"), "neutral"),
    "ADSET_PAUSED": (gettext_lazy("Ad set paused"), "neutral"),
    "IN_PROCESS": (gettext_lazy("Processing"), "info"),
    "PENDING_REVIEW": (gettext_lazy("In review"), "info"),
    "PREAPPROVED": (gettext_lazy("Approved"), "info"),
    "WITH_ISSUES": (gettext_lazy("With issues"), "warning"),
    "PENDING_BILLING_INFO": (gettext_lazy("Billing pending"), "warning"),
    "DISAPPROVED": (gettext_lazy("Rejected"), "error"),
    "ARCHIVED": (pgettext_lazy("ad status", "Archived"), "neutral"),
    "DELETED": (gettext_lazy("Deleted"), "neutral"),
}

# Reading windows offered on the screens, in days.
RANGE_CHOICES = (7, 14, 30, 90)
DEFAULT_RANGE = 30

IMAGE_MAX_BYTES = 30 * 1024 * 1024
IMAGE_TYPES = ("image/jpeg", "image/png")


class AdsError(Exception):
    """Something the person can read and act on."""


class AdsNotConfiguredError(AdsError):
    pass


# ------------------------------------------------------------------
# Credentials and errors
# ------------------------------------------------------------------


def app_credentials(org_id) -> dict:
    """The Meta app's id and secret, plus the optional Login for Business config for ads.

    Raises ``AdsNotConfiguredError`` when the app is not set up. The Facebook Pages
    ``config_id`` is deliberately not reused: a Login for Business configuration
    fixes its permission list, and the Pages one has no ads permissions.
    """
    creds = resolve_platform_credentials(CREDENTIAL_PLATFORM, org_id)
    client_id = str(creds.get("client_id") or creds.get("app_id") or "").strip()
    client_secret = str(creds.get("client_secret") or creds.get("app_secret") or "").strip()
    if not client_id or not client_secret:
        raise AdsNotConfiguredError(_("The Meta app is not configured. Ask your administrator to set it up."))
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "ads_config_id": settings.PLATFORM_META_ADS_CONFIG_ID,
    }


def is_configured(org_id) -> bool:
    try:
        app_credentials(org_id)
    except AdsNotConfiguredError:
        return False
    return True


def client_for_org(org_id) -> meta_ads.MetaAdsClient:
    return meta_ads.MetaAdsClient(app_credentials(org_id))


def describe_error(exc: ProviderError) -> str:
    if isinstance(exc, TokenExpiredError):
        return _("The Meta sign-in expired or was revoked. Connect Meta Ads again.")
    if isinstance(exc, RateLimitError):
        return _("Meta is limiting requests to this ad account right now. Try again in a few minutes.")
    detail = str(exc).removeprefix("Meta Ads: ").strip()
    return _("Meta refused the request: %(detail)s") % {"detail": detail or _("no reason given")}


def _record_failure(connection: AdsConnection, exc: ProviderError) -> None:
    """A lapsed token turns the connection to ``error``; anything else leaves it as it was."""
    if isinstance(exc, TokenExpiredError):
        connection.status = AdsConnection.Status.ERROR
        connection.last_error = describe_error(exc)
        connection.save(update_fields=["status", "last_error", "updated_at"])


def _call(connection: AdsConnection, fn, *args, **kwargs):
    """Run a client call with the connection's token; Meta's refusal becomes an ``AdsError``.

    The client is kept on the connection object, so the several calls one page
    makes resolve the app credentials once.
    """
    client = getattr(connection, "_ads_client", None)
    if client is None:
        client = client_for_org(connection.workspace.organization_id)
        connection._ads_client = client  # type: ignore[attr-defined]
    try:
        return fn(client, connection.access_token, *args, **kwargs)
    except ProviderError as exc:
        logger.warning("Meta Ads call %s failed for workspace %s: %s", fn.__name__, connection.workspace_id, exc)
        _record_failure(connection, exc)
        raise AdsError(describe_error(exc)) from exc


# ------------------------------------------------------------------
# Connection
# ------------------------------------------------------------------


def get_connection(workspace_id) -> AdsConnection | None:
    """The workspace's Meta Ads connection (Pinterest's is ``apps.ads.pinterest.get_connection``)."""
    return (
        AdsConnection.objects.for_workspace(workspace_id)
        .filter(platform=AdsConnection.Platform.META)
        .select_related("workspace")
        .first()
    )


def finish_sign_in(*, workspace, user, code: str, redirect_uri: str) -> AdsConnection:
    """Trade the Login dialog's code for a long-lived token and keep it on the workspace.

    A reconnect keeps the ad account, Pixel and Page already chosen, as long as
    the new token still reaches that ad account; otherwise the choice starts over.
    """
    creds = app_credentials(workspace.organization_id)
    facebook = FacebookProvider(creds)
    try:
        short = facebook.exchange_code(code, redirect_uri)
        try:
            tokens = facebook.refresh_token(short.access_token)
        except ProviderError:
            logger.warning("Meta Ads long-lived token exchange failed; keeping the short-lived token")
            tokens = short
        profile = facebook.get_profile(tokens.access_token)
        reachable = {account.id for account in meta_ads.MetaAdsClient(creds).ad_accounts(tokens.access_token)}
    except ProviderError as exc:
        logger.warning("Meta Ads sign-in failed for workspace %s: %s", workspace.id, exc)
        raise AdsError(describe_error(exc)) from exc

    expires_at = timezone.now() + timedelta(seconds=tokens.expires_in) if tokens.expires_in else None
    with transaction.atomic():
        connection = (
            AdsConnection.objects.select_for_update()
            .filter(workspace=workspace, platform=AdsConnection.Platform.META)
            .first()
        )
        if connection is None:
            connection = AdsConnection(workspace=workspace, platform=AdsConnection.Platform.META)
        connection.access_token = tokens.access_token
        connection.token_expires_at = expires_at
        connection.meta_user_id = profile.platform_id
        connection.meta_user_name = profile.name
        connection.connected_by = user
        connection.last_error = ""
        if connection.ad_account_id and connection.ad_account_id in reachable:
            connection.status = AdsConnection.Status.CONNECTED
        else:
            _clear_assets(connection)
            connection.status = AdsConnection.Status.PENDING
        connection.save()
    return connection


def _clear_assets(connection: AdsConnection) -> None:
    connection.ad_account_id = connection.ad_account_name = ""
    connection.currency = connection.account_timezone = ""
    connection.pixel_id = connection.pixel_name = ""
    connection.page_id = connection.page_name = ""


@dataclass
class AssetChoices:
    accounts: list[meta_ads.AdAccount]
    pixels: list[meta_ads.Pixel]
    pages: list[meta_ads.Page]
    account: meta_ads.AdAccount | None


def asset_choices(connection: AdsConnection, ad_account_id: str = "") -> AssetChoices:
    """What the token reaches: the ad accounts, and the Pixels and Pages of the chosen one.

    Pixels and Pages come only from that account, so a Pixel or Page wired to
    another account cannot be paired with it and skew its results.
    """
    accounts = _call(connection, meta_ads.MetaAdsClient.ad_accounts)
    wanted = ad_account_id or connection.ad_account_id
    account = next((a for a in accounts if a.id == wanted), None)
    if account is None and len(accounts) == 1:
        account = accounts[0]
    pixels = _call(connection, meta_ads.MetaAdsClient.pixels, account.id) if account else []
    pages = _call(connection, meta_ads.MetaAdsClient.pages, account.id) if account else []
    return AssetChoices(accounts=accounts, pixels=pixels, pages=pages, account=account)


def choose_assets(connection: AdsConnection, *, ad_account_id: str, pixel_id: str, page_id: str) -> AdsConnection:
    """Keep the ad account, Pixel and Page — each only if this token really reaches it."""
    choices = asset_choices(connection, ad_account_id)
    account = choices.account if choices.account and choices.account.id == ad_account_id else None
    if account is None:
        raise AdsError(_("Choose one of the ad accounts your Meta sign-in can manage."))
    pixel = next((p for p in choices.pixels if p.id == pixel_id), None) if pixel_id else None
    if pixel_id and pixel is None:
        raise AdsError(_("That Pixel does not belong to the chosen ad account."))
    page = next((p for p in choices.pages if p.id == page_id), None) if page_id else None
    if page_id and page is None:
        raise AdsError(_("Choose one of the Pages your Meta sign-in manages."))

    connection.ad_account_id = account.id
    connection.ad_account_name = account.name
    connection.currency = account.currency
    connection.account_timezone = account.timezone
    connection.pixel_id = pixel.id if pixel else ""
    connection.pixel_name = pixel.name if pixel else ""
    connection.page_id = page.id if page else ""
    connection.page_name = page.name if page else ""
    connection.status = AdsConnection.Status.CONNECTED
    connection.last_error = ""
    connection.save()
    # Imported here: the store reads this module.
    from . import campaign_store

    campaign_store.queue_first_sync(connection)
    return connection


def disconnect(connection: AdsConnection) -> None:
    """Forget the token. Campaigns keep running on Meta: they belong to the ad account."""
    connection.delete()


# ------------------------------------------------------------------
# Campaigns
# ------------------------------------------------------------------


@dataclass
class Campaign:
    id: str
    name: str
    objective: str
    objective_label: str
    status: str  # what was set: ACTIVE / PAUSED / ARCHIVED
    effective_status: str
    status_label: str
    status_tone: str
    daily_budget: Decimal | None
    lifetime_budget: Decimal | None
    start_time: datetime | None
    stop_time: datetime | None
    insights: meta_ads.Insights = field(default_factory=meta_ads.Insights)
    # The same numbers for the window of equal length just before.
    previous: meta_ads.Insights = field(default_factory=meta_ads.Insights)
    # False when the platform has no numbers for that earlier window (Pinterest
    # keeps 90 days): then nothing is compared.
    compared: bool = True
    # The campaign in the platform's own ads manager.
    manager_url: str = ""

    @property
    def is_active(self) -> bool:
        return self.status == "ACTIVE"

    @property
    def can_toggle(self) -> bool:
        return self.status in ("ACTIVE", "PAUSED")

    @property
    def key_metric(self) -> str:
        """The number that says whether this campaign works, given what it is for."""
        return KEY_METRICS.get(self.objective, "cpm")

    @property
    def key_metric_label(self) -> str:
        return str(KEY_METRIC_LABELS[self.key_metric])

    @property
    def key_metric_short(self) -> str:
        """The label a table column has room for."""
        return str(KEY_METRIC_SHORT_LABELS[self.key_metric])

    @property
    def key_value(self) -> Decimal | None:
        return metric_value(self.insights, self.key_metric)

    @property
    def key_change(self) -> Change | None:
        if not self.compared:
            return None
        return compare(self.insights, self.previous, self.key_metric)

    @property
    def pays_back(self) -> bool | None:
        """Sales campaigns only: whether the purchases brought back at least what was spent."""
        if self.objective not in SALES_OBJECTIVES or self.insights.roas is None:
            return None
        return self.insights.roas >= 1


# ------------------------------------------------------------------
# Comparison with the previous window
# ------------------------------------------------------------------

# Which way a metric is good news. ``None``: neither, spending more is a choice
# rather than a result, so its change is shown without a colour.
BETTER = {
    "spend": None,
    "impressions": "higher",
    "reach": "higher",
    "link_clicks": "higher",
    "ctr": "higher",
    "cpc": "lower",
    "cpm": "lower",
    "purchases": "higher",
    "leads": "higher",
    "roas": "higher",
    "cost_per_lead": "lower",
}

# objective → the metric a campaign of that objective is judged by. Meta's
# objectives and Pinterest's (``objective_type``) have different names, so both
# sit here.
KEY_METRICS = {
    "OUTCOME_SALES": "roas",
    "OUTCOME_LEADS": "cost_per_lead",
    "OUTCOME_TRAFFIC": "cpc",
    "OUTCOME_ENGAGEMENT": "cpc",
    "OUTCOME_AWARENESS": "cpm",
    "SALES": "roas",
    "WEB_CONVERSION": "roas",
    "CATALOG_SALES": "roas",
    "LEADS": "cost_per_lead",
    "CONSIDERATION": "cpc",
    "WEB_SESSIONS": "cpc",
    "AWARENESS": "cpm",
}
SALES_OBJECTIVES = frozenset({"OUTCOME_SALES", "SALES", "WEB_CONVERSION", "CATALOG_SALES"})

KEY_METRIC_LABELS = {
    "roas": _("Return on ad spend"),
    "cost_per_lead": _("Cost per lead"),
    "cpc": _("Cost per click"),
    "cpm": _("Cost per 1,000 impressions"),
}
KEY_METRIC_SHORT_LABELS = {
    "roas": _("ROAS"),
    "cost_per_lead": _("Cost per lead"),
    "cpc": _("CPC"),
    "cpm": _("CPM"),
}


@dataclass(frozen=True)
class Change:
    """How a number moved against the previous window: ``delta`` in %, ``tone`` good/bad/neutral.

    ``from_nothing``: the previous window had no such number (no purchases, no
    clicks), so any value now reads as +100% and is not judged good or bad.
    """

    delta: float
    tone: str
    from_nothing: bool = False


def metric_value(insights: meta_ads.Insights, key: str) -> Decimal | None:
    if key == "cost_per_lead":
        return insights.spend / insights.leads if insights.leads else None
    value = getattr(insights, key)
    return None if value is None else Decimal(value)


def compare(current: meta_ads.Insights, previous: meta_ads.Insights, key: str) -> Change | None:
    """The change of ``key`` between the two windows; None only when there is no value now."""
    now, before = metric_value(current, key), metric_value(previous, key)
    if now is None:
        return None
    if not before:
        return Change(100.0 if now else 0.0, "neutral", from_nothing=True)
    delta = round(float((now - before) / before * 100), 1)
    better = BETTER[key]
    if not delta or better is None:
        return Change(delta, "neutral")
    return Change(delta, "good" if (delta > 0) == (better == "higher") else "bad")


def compare_all(current: meta_ads.Insights, previous: meta_ads.Insights) -> dict[str, Change | None]:
    return {key: compare(current, previous, key) for key in BETTER}


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


def _status(effective: str) -> tuple[str, str]:
    label, tone = EFFECTIVE_STATUSES.get(effective, (effective.replace("_", " ").title(), "neutral"))
    return str(label), tone


def _campaign_from_row(row: dict, currency: str, ad_account_id: str = "") -> Campaign:
    """``ad_account_id`` is the number, without "act_": it only builds the Ads Manager link."""
    effective = row.get("effective_status") or row.get("status") or ""
    label, tone = _status(effective)
    objective = row.get("objective") or ""
    campaign_id = str(row.get("id"))
    return Campaign(
        id=campaign_id,
        name=row.get("name") or "",
        objective=objective,
        objective_label=str(OBJECTIVES.get(objective, objective)),
        status=row.get("status") or "",
        effective_status=effective,
        status_label=label,
        status_tone=tone,
        daily_budget=meta_ads.from_minor_units(row.get("daily_budget"), currency),
        lifetime_budget=meta_ads.from_minor_units(row.get("lifetime_budget"), currency),
        start_time=_parse_time(row.get("start_time")),
        stop_time=_parse_time(row.get("stop_time")),
        manager_url=(
            "https://adsmanager.facebook.com/adsmanager/manage/campaigns?"
            + urlencode({"act": ad_account_id, "selected_campaign_ids": campaign_id})
        ),
    )


def date_window(days: int, end: date | None = None) -> tuple[str, str]:
    """The ``days`` days ending on ``end`` (today when ``None``), as Meta's since/until."""
    end = end or timezone.localdate()
    return (end - timedelta(days=days - 1)).isoformat(), end.isoformat()


def previous_window(days: int, end: date | None = None) -> tuple[str, str]:
    """The ``days`` days just before :func:`date_window`, what its numbers are compared with."""
    end = end or timezone.localdate()
    return (end - timedelta(days=2 * days - 1)).isoformat(), (end - timedelta(days=days)).isoformat()


def _per_campaign(connection: AdsConnection, since: str, until: str) -> dict[str, meta_ads.Insights]:
    rows = _call(
        connection,
        meta_ads.MetaAdsClient.insights,
        connection.ad_account_id,
        since=since,
        until=until,
        level="campaign",
    )
    return {row.campaign_id: row for row in rows}


def list_campaigns(connection: AdsConnection, *, days: int = DEFAULT_RANGE, end: date | None = None) -> list[Campaign]:
    """The ad account's campaigns (archived ones last), each with its numbers for the window
    and for the window before it."""
    rows = _call(connection, meta_ads.MetaAdsClient.campaigns, connection.ad_account_id)
    campaigns = [_campaign_from_row(row, connection.currency, _numeric_account_id(connection)) for row in rows]
    current = _per_campaign(connection, *date_window(days, end))
    previous = _per_campaign(connection, *previous_window(days, end))
    for campaign in campaigns:
        campaign.insights = current.get(campaign.id, meta_ads.Insights())
        campaign.previous = previous.get(campaign.id, meta_ads.Insights())
    campaigns.sort(key=lambda c: (c.status in ("ARCHIVED", "DELETED"), c.status != "ACTIVE"))
    return campaigns


def campaign_series(connection: AdsConnection, campaign_id: str, *, days: int, end: date | None = None) -> dict:
    """One campaign's daily series for the window, read from Meta."""
    since, until = date_window(days, end)
    daily = _call(connection, meta_ads.MetaAdsClient.insights, campaign_id, since=since, until=until, daily=True)
    return daily_series(daily, since, until)


@dataclass
class Snapshot:
    """An ad account read whole, for ``campaign_store`` to keep: its campaigns as
    the platform answered them and, for each preset period, every campaign's
    numbers and the account's totals. ``previous`` is None where the platform no
    longer has the window before."""

    rows: list[dict]
    # days → {"current": {campaign id: Insights}, "previous": {...} | None}
    campaigns: dict[int, dict]
    # days → {"totals": Insights, "previous": Insights | None, "daily": [Insights]}
    account: dict[int, dict]
    # campaign id → one Insights per day of the longest preset period
    campaign_daily: dict[str, list] = field(default_factory=dict)


def read_snapshot(connection: AdsConnection) -> Snapshot:
    """Everything the overview page shows for the preset periods (19 calls to Meta)."""
    rows = _call(connection, meta_ads.MetaAdsClient.campaigns, connection.ad_account_id)
    longest_since, today = date_window(max(RANGE_CHOICES))
    daily = account_insights(connection, since=longest_since, until=today, daily=True)
    snapshot = Snapshot(rows=rows, campaigns={}, account={})
    for row in _call(
        connection,
        meta_ads.MetaAdsClient.insights,
        connection.ad_account_id,
        since=longest_since,
        until=today,
        level="campaign",
        daily=True,
        fields=meta_ads.CHART_FIELDS,
    ):
        snapshot.campaign_daily.setdefault(row.campaign_id, []).append(row)
    for days in RANGE_CHOICES:
        since, until = date_window(days)
        before = previous_window(days)
        snapshot.campaigns[days] = {
            "current": _per_campaign(connection, since, until),
            "previous": _per_campaign(connection, *before),
        }
        snapshot.account[days] = {
            "totals": _first(account_insights(connection, since=since, until=until)),
            "previous": _first(account_insights(connection, since=before[0], until=before[1])),
            "daily": [row for row in daily if row.date_start >= since],
        }
    return snapshot


def _numeric_account_id(connection: AdsConnection) -> str:
    return connection.ad_account_id.removeprefix("act_")


def get_campaign(connection: AdsConnection, campaign_id: str) -> tuple[Campaign, dict]:
    """One campaign of *this* ad account, or ``AdsError``.

    A campaign id from the URL is never trusted on its own: the token may reach
    other ad accounts, so the campaign's ``account_id`` has to be the chosen one.
    """
    if not campaign_id.isdigit():
        raise AdsError(_("This campaign was not found in the connected ad account."))
    row = _call(connection, meta_ads.MetaAdsClient.campaign, campaign_id)
    if str(row.get("account_id") or "") != _numeric_account_id(connection):
        raise AdsError(_("This campaign was not found in the connected ad account."))
    return _campaign_from_row(row, connection.currency, _numeric_account_id(connection)), row


@dataclass
class AdSet:
    id: str
    name: str
    status_label: str
    status_tone: str
    daily_budget: Decimal | None
    lifetime_budget: Decimal | None
    end_time: datetime | None
    optimization_goal: str
    countries: list[str]
    age_min: int | None
    age_max: int | None


def campaign_ad_sets(connection: AdsConnection, campaign: Campaign) -> list[AdSet]:
    """The ad sets of a campaign already checked by :func:`get_campaign`."""
    ad_sets = []
    for row in _call(connection, meta_ads.MetaAdsClient.ad_sets, campaign.id):
        targeting = row.get("targeting") or {}
        label, tone = _status(row.get("effective_status") or row.get("status") or "")
        ad_sets.append(
            AdSet(
                id=str(row.get("id")),
                name=row.get("name") or "",
                status_label=label,
                status_tone=tone,
                daily_budget=meta_ads.from_minor_units(row.get("daily_budget"), connection.currency),
                lifetime_budget=meta_ads.from_minor_units(row.get("lifetime_budget"), connection.currency),
                end_time=_parse_time(row.get("end_time")),
                optimization_goal=row.get("optimization_goal") or "",
                countries=list((targeting.get("geo_locations") or {}).get("countries") or []),
                age_min=targeting.get("age_min"),
                age_max=targeting.get("age_max"),
            )
        )
    return ad_sets


def campaign_detail(
    connection: AdsConnection, campaign_id: str, *, days: int = DEFAULT_RANGE, end: date | None = None
) -> dict:
    """A campaign's numbers and where they come from: its ads (each with its own
    numbers, status and preview), its audience and its placements. Its ad sets are
    read apart (:func:`campaign_ad_sets`), only when the edit dialog opens."""
    campaign, _row = get_campaign(connection, campaign_id)
    since, until = date_window(days, end)
    ads = []
    for row in _call(connection, meta_ads.MetaAdsClient.ads, campaign.id, since=since, until=until):
        label, tone = _status(row.get("effective_status") or row.get("status") or "")
        ads.append(
            BreakdownRow(
                label=row.get("name") or "",
                insights=row["insights"],
                thumbnail_url=(row.get("creative") or {}).get("thumbnail_url") or "",
                # Meta's preview page: the ad as people see it, in each placement.
                preview_url=_https_url(row.get("preview_shareable_link")),
                status_label=label,
                status_tone=tone,
            )
        )
    totals = _first(_call(connection, meta_ads.MetaAdsClient.insights, campaign.id, since=since, until=until))
    before_since, before_until = previous_window(days, end)
    before = _first(
        _call(connection, meta_ads.MetaAdsClient.insights, campaign.id, since=before_since, until=before_until)
    )
    daily = _call(connection, meta_ads.MetaAdsClient.insights, campaign.id, since=since, until=until, daily=True)
    campaign.insights, campaign.previous = totals, before
    return {
        "campaign": campaign,
        "totals": totals,
        "changes": compare_all(totals, before),
        "series": daily_series(daily, since, until),
        "breakdowns": campaign_breakdowns(connection, campaign, ads, days=days, end=end),
    }


def _https_url(value) -> str:
    """``value`` when it is an https link, else "": it goes into an href."""
    value = str(value or "")
    return value if value.startswith("https://") else ""


def _first(rows: list[meta_ads.Insights]) -> meta_ads.Insights:
    return rows[0] if rows else meta_ads.Insights()


# ------------------------------------------------------------------
# Where a campaign's results come from
# ------------------------------------------------------------------

# A row needs at least this share of the campaign's spend to be called the best:
# a placement that spent R$ 2 and sold once would otherwise always win.
BEST_MIN_SPEND_SHARE = Decimal("0.1")

GENDERS = {"male": _("Men"), "female": _("Women"), "unknown": _("Not informed")}
PLATFORMS = {
    "facebook": "Facebook",
    "instagram": "Instagram",
    "messenger": "Messenger",
    "audience_network": "Audience Network",
    "threads": "Threads",
}
POSITIONS = {
    "feed": _("Feed"),
    "story": _("Stories"),
    "instagram_stories": _("Stories"),
    "facebook_stories": _("Stories"),
    "reels": _("Reels"),
    "instagram_reels": _("Reels"),
    "facebook_reels": _("Reels"),
    "facebook_reels_overlay": _("Reels overlay"),
    "explore": _("Explore"),
    "explore_home": _("Explore home"),
    "instagram_explore_grid_home": _("Explore home"),
    "profile_feed": _("Profile feed"),
    "instagram_profile_feed": _("Profile feed"),
    "marketplace": _("Marketplace"),
    "video_feeds": _("Video feeds"),
    "instream_video": _("In-stream video"),
    "right_hand_column": _("Right column"),
    "search": _("Search results"),
    "messenger_inbox": _("Inbox"),
    "an_classic": _("Apps and sites"),
    "rewarded_video": _("Rewarded video"),
}


@dataclass
class BreakdownRow:
    """One slice of a campaign's results: an ad, an age and gender, or a placement."""

    label: str
    insights: meta_ads.Insights
    key_value: Decimal | None = None
    is_best: bool = False
    thumbnail_url: str = ""
    preview_url: str = ""
    # An ad's own state ("Active", "Paused"…); blank for the other slices.
    status_label: str = ""
    status_tone: str = ""


def _placement_label(extra: dict) -> str:
    platform = extra.get("publisher_platform", "")
    position = extra.get("platform_position", "")
    platform_label = PLATFORMS.get(platform, platform.replace("_", " ").title())
    position_label = str(POSITIONS.get(position, position.replace("_", " ").capitalize()))
    return f"{platform_label} · {position_label}" if position_label else platform_label


def _audience_label(extra: dict) -> str:
    gender = extra.get("gender", "")
    return f"{extra.get('age', '')} · {GENDERS.get(gender, gender)}"


def _rank(rows: list[BreakdownRow], key: str, total_spend: Decimal) -> list[BreakdownRow]:
    """Rows by spend, the best one by the campaign's own metric marked."""
    for row in rows:
        row.key_value = metric_value(row.insights, key)
    floor = total_spend * BEST_MIN_SPEND_SHARE
    candidates = [r for r in rows if r.key_value is not None and r.key_value > 0 and r.insights.spend >= floor]
    if len(candidates) > 1:
        pick = max if BETTER[key] == "higher" else min
        pick(candidates, key=lambda r: r.key_value or Decimal(0)).is_best = True
    return sorted(rows, key=lambda r: r.insights.spend, reverse=True)


def campaign_breakdowns(
    connection: AdsConnection, campaign: Campaign, ads: list[BreakdownRow], *, days: int, end: date | None = None
) -> dict:
    """Which ads, audiences (age and gender) and placements bring a campaign's results.
    ``ads`` are the campaign's ads with their numbers (:func:`campaign_detail`).

    Meta Ads has no keywords: what an advertiser compares instead is the
    creative, who saw it and where. Each list is ranked by the metric the
    campaign is judged by (``Campaign.key_metric``).
    """
    since, until = date_window(days, end)

    def rows(**kwargs) -> list[meta_ads.Insights]:
        return _call(connection, meta_ads.MetaAdsClient.insights, campaign.id, since=since, until=until, **kwargs)

    audience = [BreakdownRow(label=_audience_label(row.extra), insights=row) for row in rows(breakdowns="age,gender")]
    placements = [
        BreakdownRow(label=_placement_label(row.extra), insights=row)
        for row in rows(breakdowns="publisher_platform,platform_position")
    ]
    key = campaign.key_metric
    total = campaign.insights.spend
    return {
        "key_metric": key,
        "key_metric_label": str(KEY_METRIC_LABELS[key]),
        "key_metric_short": str(KEY_METRIC_SHORT_LABELS[key]),
        "ads": _rank(ads, key, total),
        "audience": _rank(audience, key, total),
        "placements": _rank(placements, key, total),
    }


def set_campaign_status(connection: AdsConnection, campaign_id: str, status: str) -> Campaign:
    """Start (``ACTIVE``) or stop (``PAUSED``) a campaign; ``ARCHIVED`` retires it for good."""
    if status not in ("ACTIVE", "PAUSED", "ARCHIVED"):
        raise AdsError(_("Unknown campaign status."))
    campaign, _row = get_campaign(connection, campaign_id)
    _call(connection, meta_ads.MetaAdsClient.update, campaign.id, {"status": status})
    campaign.status = status
    return campaign


def update_campaign(connection: AdsConnection, campaign_id: str, *, name: str) -> None:
    campaign, _row = get_campaign(connection, campaign_id)
    _call(connection, meta_ads.MetaAdsClient.update, campaign.id, {"name": name})


def update_ad_set(
    connection: AdsConnection,
    campaign_id: str,
    ad_set_id: str,
    *,
    daily_budget: Decimal | None,
    end_time: datetime | None,
) -> None:
    """Change an ad set's daily budget and end; the ad set must belong to the campaign."""
    campaign, _row = get_campaign(connection, campaign_id)
    ad_sets = {str(row.get("id")): row for row in _call(connection, meta_ads.MetaAdsClient.ad_sets, campaign.id)}
    row = ad_sets.get(ad_set_id)
    if row is None:
        raise AdsError(_("This ad set is not part of the campaign."))
    fields: dict = {}
    if daily_budget is not None:
        if row.get("lifetime_budget") not in (None, "", "0"):
            raise AdsError(_("This ad set has a lifetime budget. Change it in Meta Ads Manager."))
        fields["daily_budget"] = meta_ads.to_minor_units(daily_budget, connection.currency)
    if end_time is not None:
        fields["end_time"] = end_time.isoformat()
    if fields:
        _call(connection, meta_ads.MetaAdsClient.update, ad_set_id, fields)


# ------------------------------------------------------------------
# Creation
# ------------------------------------------------------------------


@dataclass
class NewCampaign:
    name: str
    objective: str
    daily_budget: Decimal
    start_time: datetime | None
    end_time: datetime | None
    countries: list[str]
    age_min: int
    age_max: int
    genders: list[int]  # [] all, [1] men, [2] women
    image_bytes: bytes
    message: str
    headline: str
    link: str
    call_to_action: str
    description: str = ""
    regions: list[str] = field(default_factory=list)  # Meta's region keys; they replace the country
    locales: list[int] = field(default_factory=list)
    interests: list[dict] = field(default_factory=list)  # {"id", "name"}
    audiences_include: list[str] = field(default_factory=list)
    audiences_exclude: list[str] = field(default_factory=list)
    advantage_audience: bool = False
    platforms: list[str] = field(default_factory=list)  # [] lets Meta place the ad
    devices: list[str] = field(default_factory=list)  # [] every device
    bid_strategy: str = AUTOMATIC_BID
    bid_amount: Decimal | None = None
    instagram_id: str = ""  # the Instagram account the ad signs as, when the Page has one


@dataclass
class NewAd:
    """One more image ad for an ad set that exists: the creative alone."""

    name: str
    image_bytes: bytes
    message: str
    headline: str
    link: str
    call_to_action: str
    description: str = ""
    instagram_id: str = ""
    active: bool = False  # paused unless the person asked for it to run at once


def build_targeting(new: NewCampaign) -> dict:
    """Who sees the ad and where, as Meta's targeting spec."""
    # A region inside a listed country is refused as overlapping, so regions go alone.
    geo: dict = {"regions": [{"key": key} for key in new.regions]} if new.regions else {"countries": new.countries}
    # Explicit from v23 on: without it Meta refuses the ad set.
    targeting: dict = {
        "geo_locations": geo,
        "targeting_automation": {"advantage_audience": 1 if new.advantage_audience else 0},
    }
    if new.advantage_audience:
        targeting["age_min"] = min(new.age_min, ADVANTAGE_HARD_AGE_MIN)
        targeting["age_max"] = AGE_MAX
        if (new.age_min, new.age_max) != (AGE_MIN, AGE_MAX):
            targeting["age_range"] = [new.age_min, new.age_max]
    else:
        targeting["age_min"] = new.age_min
        targeting["age_max"] = new.age_max
    if new.genders:
        targeting["genders"] = new.genders
    if new.locales:
        targeting["locales"] = new.locales
    if new.interests:
        targeting["flexible_spec"] = [{"interests": [{"id": i["id"], "name": i["name"]} for i in new.interests]}]
    if new.audiences_include:
        targeting["custom_audiences"] = [{"id": audience} for audience in new.audiences_include]
    if new.audiences_exclude:
        targeting["excluded_custom_audiences"] = [{"id": audience} for audience in new.audiences_exclude]
    if new.platforms:
        targeting["publisher_platforms"] = new.platforms
    if new.devices:
        targeting["device_platforms"] = new.devices
    return targeting


def build_ad_set_payload(connection: AdsConnection, new: NewCampaign, campaign_id: str) -> dict:
    """The ad set Meta needs for the objective: what it optimises for, budget, bid, audience."""
    targeting = build_targeting(new)
    payload = {
        "name": f"{new.name} — {_('Ad set')}",
        "campaign_id": campaign_id,
        "daily_budget": meta_ads.to_minor_units(new.daily_budget, connection.currency),
        "billing_event": "IMPRESSIONS",
        "optimization_goal": OPTIMIZATION_GOALS[new.objective],
        "bid_strategy": new.bid_strategy,
        "targeting": json.dumps(targeting),
    }
    if new.bid_strategy != AUTOMATIC_BID:
        if not new.bid_amount:
            raise AdsError(_("Say how much to bid."))
        payload["bid_amount"] = meta_ads.to_minor_units(new.bid_amount, connection.currency)
    event = PIXEL_OBJECTIVES.get(new.objective)
    if event:
        if not connection.pixel_id:
            raise AdsError(_("Choose a Pixel in the connection settings to run sales or lead campaigns."))
        payload["promoted_object"] = json.dumps({"pixel_id": connection.pixel_id, "custom_event_type": event})
    if new.start_time:
        payload["start_time"] = new.start_time.isoformat()
    if new.end_time:
        payload["end_time"] = new.end_time.isoformat()
    return payload


def build_story_spec(connection: AdsConnection, new: NewCampaign | NewAd, image_hash: str) -> dict:
    link_data = {
        "link": new.link,
        "message": new.message,
        "name": new.headline,
        "image_hash": image_hash,
        "call_to_action": {"type": new.call_to_action, "value": {"link": new.link}},
    }
    if new.description:
        link_data["description"] = new.description
    spec: dict = {"page_id": connection.page_id, "link_data": link_data}
    if new.instagram_id:
        spec["instagram_user_id"] = new.instagram_id
    return spec


def _kept(key: str, seconds: int, read):
    """``read()``, kept for ``seconds``. A refusal is raised and not kept."""
    value = cache.get(key)
    if value is None:
        value = read()
        cache.set(key, value, seconds)
    return value


def targeting_choices(connection: AdsConnection) -> dict:
    """What the ad account offers the creation form: its audiences, the languages and
    Brazilian states Meta targets, the smallest daily budget it takes and how the Page
    signs its ads. Each is read on its own; one Meta refuses comes back as its reason
    in ``errors`` and the form goes on without it."""
    client = meta_ads.MetaAdsClient
    account, page = connection.ad_account_id, connection.page_id
    prefix = f"meta-ads:{connection.pk}:{account}"
    choices: dict = {
        "audiences": [],
        "locales": [],
        "regions": [],
        "identity": {},
        "min_daily_budget": None,
        "errors": {},
    }

    def read(name: str, key: str, seconds: int, fn, *args):
        try:
            return _kept(f"{prefix}:{key}", seconds, lambda: _call(connection, fn, *args))
        except AdsError as exc:
            choices["errors"][name] = str(exc)
            return None

    rows = read("audiences", "audiences", CHOICES_CACHE_SECONDS, client.custom_audiences, account)
    choices["audiences"] = [
        {"id": str(row["id"]), "name": row.get("name") or str(row["id"])} for row in rows or [] if row.get("id")
    ]
    rows = read("locales", "locales", CATALOGUE_CACHE_SECONDS, client.locales)
    choices["locales"] = sorted(
        ({"id": str(row["key"]), "name": row.get("name") or str(row["key"])} for row in rows or [] if row.get("key")),
        key=lambda option: option["name"],
    )
    rows = read("regions", f"regions:{REGION_COUNTRY}", CATALOGUE_CACHE_SECONDS, client.regions, REGION_COUNTRY)
    choices["regions"] = sorted(
        ({"id": str(row["key"]), "name": row.get("name") or str(row["key"])} for row in rows or [] if row.get("key")),
        key=lambda option: option["name"],
    )
    minimum = read("min_daily_budget", "min-budget", CHOICES_CACHE_SECONDS, client.min_daily_budget, account)
    if minimum:
        choices["min_daily_budget"] = meta_ads.from_minor_units(minimum, connection.currency)
    if page:
        choices["identity"] = (
            read("identity", f"identity:{page}", CHOICES_CACHE_SECONDS, client.page_identity, account, page) or {}
        )
    return choices


def search_interests(connection: AdsConnection, query: str, *, locale: str = "") -> list[dict]:
    """Interests matching ``query`` for the audience picker: ``id``, ``name`` and, when
    Meta says it, the subject the interest belongs to."""
    rows = _call(connection, meta_ads.MetaAdsClient.search_interests, query, locale=locale)
    return [
        {"id": str(row["id"]), "name": row.get("name") or "", "topic": row.get("topic") or ""}
        for row in rows
        if row.get("id") and row.get("name")
    ]


def read_image(asset) -> bytes:
    """The bytes of a library image, refused above Meta's upload size."""
    if asset.file_size and asset.file_size > IMAGE_MAX_BYTES:
        raise AdsError(_("The image is larger than Meta accepts (30 MB)."))
    with asset.file.open("rb") as handle:
        content = handle.read(IMAGE_MAX_BYTES + 1)
    if len(content) > IMAGE_MAX_BYTES:
        raise AdsError(_("The image is larger than Meta accepts (30 MB)."))
    return content


def create_campaign(connection: AdsConnection, new: NewCampaign) -> str:
    """Create campaign, ad set, image, creative and ad; return the campaign id.

    The campaign is created paused and stays paused until someone activates it.
    A failure part-way deletes the campaign again (which takes its ad set and ad
    with it), so a refused creative never leaves an empty campaign behind.
    """
    if not connection.is_ready:
        raise AdsError(_("Finish connecting Meta Ads before creating campaigns."))
    if not connection.page_id:
        raise AdsError(_("Choose the Facebook Page your ads are published as in the connection settings."))
    if new.objective not in CREATABLE_OBJECTIVES:
        raise AdsError(_("Choose one of the offered objectives."))
    if new.objective in PIXEL_OBJECTIVES and not connection.pixel_id:
        raise AdsError(_("Choose a Pixel in the connection settings to run sales or lead campaigns."))
    account = connection.ad_account_id
    campaign_id = _call(
        connection, meta_ads.MetaAdsClient.create_campaign, account, name=new.name, objective=new.objective
    )
    try:
        ad_set_id = _call(
            connection,
            meta_ads.MetaAdsClient.create_ad_set,
            account,
            {**build_ad_set_payload(connection, new, campaign_id), "status": "ACTIVE"},
        )
        image_hash = _call(connection, meta_ads.MetaAdsClient.upload_image, account, new.image_bytes)
        creative_id = _call(
            connection,
            meta_ads.MetaAdsClient.create_creative,
            account,
            name=new.name,
            object_story_spec=build_story_spec(connection, new, image_hash),
        )
        _call(
            connection,
            meta_ads.MetaAdsClient.create_ad,
            account,
            name=new.name,
            ad_set_id=ad_set_id,
            creative_id=creative_id,
            status="ACTIVE",
        )
    except AdsError:
        try:
            _call(connection, meta_ads.MetaAdsClient.delete, campaign_id)
        except AdsError:
            logger.error("Meta Ads campaign %s was left half-created and could not be deleted", campaign_id)
        raise
    return campaign_id


def create_ad(connection: AdsConnection, campaign_id: str, ad_set_id: str, new: NewAd) -> str:
    """Add an image ad to an ad set of one of this ad account's campaigns; return the ad id.

    The ad is created paused unless ``new.active``: in a running campaign an active
    ad starts spending at once, so that is the person's choice. The ad set has to
    be one of the campaign's, which is checked against the ad account first. A
    refused ad takes its creative with it.
    """
    if not connection.is_ready:
        raise AdsError(_("Finish connecting Meta Ads before creating ads."))
    if not connection.page_id:
        raise AdsError(_("Choose the Facebook Page your ads are published as in the connection settings."))
    campaign, _row = get_campaign(connection, campaign_id)
    if ad_set_id not in {ad_set.id for ad_set in campaign_ad_sets(connection, campaign)}:
        raise AdsError(_("This ad set was not found in the campaign."))
    account = connection.ad_account_id
    image_hash = _call(connection, meta_ads.MetaAdsClient.upload_image, account, new.image_bytes)
    creative_id = _call(
        connection,
        meta_ads.MetaAdsClient.create_creative,
        account,
        name=new.name,
        object_story_spec=build_story_spec(connection, new, image_hash),
    )
    try:
        return _call(
            connection,
            meta_ads.MetaAdsClient.create_ad,
            account,
            name=new.name,
            ad_set_id=ad_set_id,
            creative_id=creative_id,
            status="ACTIVE" if new.active else "PAUSED",
        )
    except AdsError:
        try:
            _call(connection, meta_ads.MetaAdsClient.delete, creative_id)
        except AdsError:
            logger.warning("Meta Ads creative %s was left without an ad and could not be deleted", creative_id)
        raise


# ------------------------------------------------------------------
# Insights
# ------------------------------------------------------------------


def daily_series(rows: list[meta_ads.Insights], since: str, until: str) -> dict[str, list]:
    """Spend, impressions and clicks per day over the whole window; missing days are 0."""
    by_day = {row.date_start: row for row in rows}
    start, end = date.fromisoformat(since), date.fromisoformat(until)
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    return {
        "days": days,
        "spend": [float(by_day[d].spend) if d in by_day else 0 for d in days],
        "impressions": [by_day[d].impressions if d in by_day else 0 for d in days],
        "clicks": [by_day[d].link_clicks if d in by_day else 0 for d in days],
    }


def account_insights(connection: AdsConnection, *, since: str, until: str, daily: bool = False) -> list:
    """The ad account's insights for ``since``..``until``: one total row, or one row per day."""
    return _call(
        connection, meta_ads.MetaAdsClient.insights, connection.ad_account_id, since=since, until=until, daily=daily
    )


def account_overview(connection: AdsConnection, *, days: int = DEFAULT_RANGE, end: date | None = None) -> dict:
    """The ad account's totals and daily series for the window, and how each total
    moved against the window before it."""
    since, until = date_window(days, end)
    totals = _first(account_insights(connection, since=since, until=until))
    before_since, before_until = previous_window(days, end)
    before = _first(account_insights(connection, since=before_since, until=before_until))
    daily = account_insights(connection, since=since, until=until, daily=True)
    return {"totals": totals, "changes": compare_all(totals, before), "series": daily_series(daily, since, until)}
