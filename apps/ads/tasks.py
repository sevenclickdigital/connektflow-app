"""Background tasks of the Ads app: the hourly copy of campaigns and numbers."""

import logging

from background_task import background

logger = logging.getLogger(__name__)


@background(schedule=0)
def sync_all_ads_campaigns():
    """Queue one sync per connection that has an ad account and a working sign-in."""
    from .models import AdsConnection

    ready = AdsConnection.objects.filter(status=AdsConnection.Status.CONNECTED).exclude(ad_account_id="")
    for connection_id in ready.values_list("id", flat=True):
        sync_ads_campaigns(str(connection_id))


@background(schedule=0)
def sync_ads_campaigns(connection_id: str):
    """Replace the stored campaigns and numbers of one connection.

    A refusal by the platform is logged and waits for the next hour: a sign-in
    that lapsed is already recorded on the connection, where the page shows it.
    """
    from . import campaign_store
    from .models import AdsConnection
    from .services import AdsError

    connection = AdsConnection.objects.filter(id=connection_id).first()
    if connection is None or not connection.is_ready:
        return
    try:
        campaign_store.sync(connection)
    except AdsError as exc:
        logger.warning("Ads campaigns of connection %s not synced: %s", connection_id, exc)
