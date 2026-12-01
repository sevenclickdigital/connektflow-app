"""The stored copy of each ad account's campaigns and numbers (``AdsCampaign``).

The overview pages of Meta Ads and Pinterest Ads read their preset periods from
here instead of asking the platform on every visit. ``sync`` reads the ad
account whole and replaces the copy: every hour (``tasks``) and when someone
presses "Sync". A custom period is not kept and is still read from the
platform, as is a connection that has no copy yet.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, fields
from decimal import Decimal

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from providers import pinterest_ads
from providers.meta_ads import Insights

from . import pinterest, services
from .models import AdsCampaign, AdsConnection
from .services import AdsError, Campaign

logger = logging.getLogger(__name__)

_DECIMAL_FIELDS = {f.name for f in fields(Insights) if "Decimal" in str(f.type)}
_INSIGHT_FIELDS = {f.name for f in fields(Insights)}


def _dump(insights: Insights | None) -> dict | None:
    return None if insights is None else asdict(insights)


def _load(data: dict | None) -> Insights:
    """Stored insights back as ``Insights``; the JSON keeps decimals as text."""
    values = {key: value for key, value in (data or {}).items() if key in _INSIGHT_FIELDS}
    for key in _DECIMAL_FIELDS & values.keys():
        if values[key] is not None:
            values[key] = Decimal(str(values[key]))
    return Insights(**values)


def _is_pinterest(connection: AdsConnection) -> bool:
    return connection.platform == AdsConnection.Platform.PINTEREST


def sync(connection: AdsConnection) -> None:
    """Read the ad account from its platform and replace what is stored for it.

    Raises ``AdsError`` when the platform refuses; what was stored stays as it was.
    """
    snapshot = (pinterest if _is_pinterest(connection) else services).read_snapshot(connection)
    overview = {
        "ad_account_id": connection.ad_account_id,
        "ranges": {
            str(days): {
                "totals": _dump(numbers["totals"]),
                "previous": _dump(numbers["previous"]),
                "daily": [_dump(row) for row in numbers["daily"]],
            }
            for days, numbers in snapshot.account.items()
        },
    }
    rows = []
    for row in snapshot.rows:
        campaign_id = str(row.get("id"))
        # The days of the longest period, kept short: only what the chart draws.
        numbers: dict = {
            "daily": [
                {"day": day.date_start, "spend": day.spend, "impressions": day.impressions, "clicks": day.link_clicks}
                for day in snapshot.campaign_daily.get(campaign_id, [])
            ]
        }
        for days, windows in snapshot.campaigns.items():
            previous = windows["previous"]
            numbers[str(days)] = {
                "current": _dump(windows["current"].get(campaign_id, Insights())),
                "previous": None if previous is None else _dump(previous.get(campaign_id, Insights())),
            }
        rows.append(
            AdsCampaign(
                workspace_id=connection.workspace_id,
                connection=connection,
                campaign_id=campaign_id,
                name=(row.get("name") or "")[:255],
                data=row,
                numbers=numbers,
                synced_at=timezone.now(),
            )
        )
    with transaction.atomic():
        AdsCampaign.objects.bulk_create(
            rows,
            update_conflicts=True,
            unique_fields=["connection", "campaign_id"],
            update_fields=["name", "data", "numbers", "synced_at"],
        )
        connection.campaigns.exclude(campaign_id__in=[row.campaign_id for row in rows]).delete()
        connection.overview_numbers = overview
        connection.campaigns_synced_at = timezone.now()
        connection.save(update_fields=["overview_numbers", "campaigns_synced_at", "updated_at"])
    forget_details(connection)


def is_synced(connection: AdsConnection) -> bool:
    """Whether a copy exists for the ad account the connection uses now."""
    stored = connection.overview_numbers or {}
    return bool(connection.campaigns_synced_at) and stored.get("ad_account_id") == connection.ad_account_id


def queue_first_sync(connection: AdsConnection) -> None:
    """Queue a sync for an ad account that has no copy yet (just chosen, or changed).

    Without it the pages read the platform on every load until the hourly task
    comes round, which can be most of an hour.
    """
    from .tasks import sync_ads_campaigns

    if connection.is_ready and not is_synced(connection):
        sync_ads_campaigns(str(connection.pk))


# How long what a campaign's own page reads from the platform is kept. The page
# costs several calls and seconds; "Sync" and any change made here drop it sooner.
DETAIL_SECONDS = 5 * 60


def _details_stamp_key(connection: AdsConnection) -> str:
    return f"ads:details-stamp:{connection.pk}"


def kept_detail(connection: AdsConnection, campaign_id: str, part: str, read):
    """``read()`` for one campaign of the connection's ad account, kept for a few minutes.

    Only an answer is kept, never a refusal, and under the connection and its ad
    account: ``read`` is what checks that the campaign belongs to that account, so
    nothing it refused can be found here. An id that is not a number is not looked
    up at all. ``part`` names what is read (and its period).
    """
    if not campaign_id.isdigit():
        return read()
    stamp = cache.get(_details_stamp_key(connection), "")
    key = f"ads:detail:{connection.pk}:{connection.ad_account_id}:{campaign_id}:{part}:{stamp}"
    value = cache.get(key)
    if value is None:
        value = read()
        cache.set(key, value, DETAIL_SECONDS)
    return value


def forget_details(connection: AdsConnection) -> None:
    """Drop every campaign page kept for the connection: its campaigns were read
    again or one was changed."""
    cache.set(_details_stamp_key(connection), timezone.now().isoformat(), DETAIL_SECONDS * 2)


def _campaign(connection: AdsConnection, row: dict) -> Campaign:
    if _is_pinterest(connection):
        return pinterest._campaign_from_row(connection, row)
    return services._campaign_from_row(row, connection.currency, services._numeric_account_id(connection))


def campaigns(connection: AdsConnection, days: int) -> list[Campaign]:
    """The stored campaigns (archived ones last) with their numbers for the last ``days`` days."""
    result = []
    for stored in connection.campaigns.all():
        campaign = _campaign(connection, stored.data)
        numbers = stored.numbers.get(str(days)) or {}
        campaign.insights = _load(numbers.get("current"))
        campaign.previous = _load(numbers.get("previous"))
        campaign.compared = numbers.get("previous") is not None
        result.append(campaign)
    result.sort(key=lambda c: (c.status in ("ARCHIVED", "DELETED"), c.status != "ACTIVE", c.name.lower()))
    return result


def campaign_names(connection: AdsConnection) -> list[tuple[str, str]]:
    """The id and name of the stored campaigns an ad can still be added to (not
    archived or deleted), by name; none while the copy is of another ad account."""
    if not is_synced(connection):
        return []
    live = [_campaign(connection, stored.data) for stored in connection.campaigns.all()]
    return sorted(
        ((c.id, c.name) for c in live if c.status not in ("ARCHIVED", "DELETED")), key=lambda pair: pair[1].lower()
    )


def campaign_series(connection: AdsConnection, campaign_id: str, days: int) -> dict:
    """A stored campaign's daily series for the last ``days`` days."""
    stored = connection.campaigns.filter(campaign_id=campaign_id).first()
    since, until = services.date_window(days, timezone.localdate(connection.campaigns_synced_at))
    rows = [
        Insights(
            date_start=day["day"],
            spend=Decimal(str(day["spend"])),
            impressions=day["impressions"],
            link_clicks=day["clicks"],
        )
        for day in (stored.numbers.get("daily") or [] if stored else [])
    ]
    return services.daily_series(rows, since, until)


def overview(connection: AdsConnection, days: int) -> dict:
    """The stored account totals for the last ``days`` days, in the shape of ``account_overview``."""
    numbers = ((connection.overview_numbers or {}).get("ranges") or {}).get(str(days)) or {}
    totals = _load(numbers.get("totals"))
    previous = numbers.get("previous")
    since, until = services.date_window(days, timezone.localdate(connection.campaigns_synced_at))
    return {
        "totals": totals,
        "changes": services.compare_all(totals, _load(previous)) if previous is not None else {},
        "series": services.daily_series([_load(row) for row in numbers.get("daily") or []], since, until),
    }


def refresh_campaign(connection: AdsConnection, campaign_id: str) -> None:
    """Store one campaign again after it was created or changed here, so the list
    shows it at once; its numbers wait for the next sync. A platform refusal is
    logged and left to that sync: the change itself already went through."""
    forget_details(connection)
    try:
        if _is_pinterest(connection):
            row = pinterest._call(
                connection, pinterest_ads.PinterestAdsClient.campaign, connection.ad_account_id, campaign_id
            )
        else:
            row = services.get_campaign(connection, campaign_id)[1]
    except AdsError as exc:
        logger.warning("Ads campaign %s not refreshed after a change: %s", campaign_id, exc)
        return
    AdsCampaign.objects.update_or_create(
        connection=connection,
        campaign_id=campaign_id,
        defaults={"name": (row.get("name") or "")[:255], "data": row},
        create_defaults={"workspace_id": connection.workspace_id, "name": (row.get("name") or "")[:255], "data": row},
    )
