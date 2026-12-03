"""Importing the posts a channel already had, so analytics can see them.

Analytics reads ``PlatformPost``, which only ever held what this product
published. A freshly connected account therefore shows an empty post table
beside a profile full of content — and so does an account whose owner posts
from the platform's own app.

This closes that gap by reading the account's own timeline
(``SocialProvider.list_existing_posts``) and creating the rows analytics
expects. Imported posts are ordinary ``PlatformPost`` rows, measured by the
same sync path as everything else; they carry a marker in ``platform_extra``
so the composer can tell them apart from posts it actually sent.

Nothing here fetches metrics. The existing analytics sync picks the new rows
up on its next pass, which keeps one definition of how a post is measured.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Marker written into ``PlatformPost.platform_extra``. Its presence is what
#: "this post came from the channel, not from us" means — there is no column
#: for it, and inferring it from a missing draft would be guesswork.
IMPORT_MARKER = "imported_from_platform"

#: How many posts one import reads. Generous enough to cover a year of
#: ordinary posting, bounded so a decade-old account cannot turn a single
#: click into thousands of API calls.
DEFAULT_IMPORT_LIMIT = 200

#: How far back a pasted link is looked for on the account's own timeline: the
#: most the providers page through (``meta_history.MAX_HISTORY_PAGES``).
LINK_SEARCH_LIMIT = 1000

#: How long that timeline read is kept, so looking for a second link, or the
#: same one typed again, does not walk the account's history a second time.
LINK_SEARCH_CACHE_SECONDS = 120

#: How often an account's imported pictures are read again. The platforms sign
#: a picture's address and let it expire within days, so the one kept at import
#: stops loading unless it is renewed.
PREVIEW_REFRESH_SECONDS = 24 * 60 * 60


@dataclass(frozen=True)
class ImportResult:
    """What one import did. ``skipped`` is posts already known, not failures."""

    imported: int = 0
    skipped: int = 0
    available: int = 0

    @property
    def found_nothing(self) -> bool:
        return self.available == 0


def _is_imported(platform_post) -> bool:
    return bool((platform_post.platform_extra or {}).get(IMPORT_MARKER))


def imported_preview_url(platform_post) -> str:
    """The picture the platform gave for an imported post, or ``""``.

    An address on the platform's own servers, shown as it is: an imported post
    has no file in the media library.
    """
    extra = platform_post.platform_extra or {}
    if not extra.get(IMPORT_MARKER):
        return ""
    url = str(extra.get("thumbnail_url") or "")
    return url if url.startswith("https://") else ""


def importable_count(account, *, provider=None, access_token: str | None = None) -> int:
    """How many posts an import would bring in, without importing them.

    What the "import history" offer shows before anyone commits to it: a
    number the user can judge, rather than a button whose cost is unknown.
    """
    posts = _read_history(account, provider=provider, access_token=access_token)
    if not posts:
        return 0
    return len(_not_yet_known(account, posts))


def _read_history(
    account, *, provider=None, access_token: str | None = None, limit=DEFAULT_IMPORT_LIMIT, raise_errors=False
):
    """The account's own timeline, newest first.

    A read the platform refuses comes back as ``[]``: behind the import button
    it means the same as an empty history. ``raise_errors`` is for a caller
    that tells its user the difference.
    """
    from apps.analytics.tasks import _analytics_provider_and_token

    try:
        if provider is None or access_token is None:
            provider, access_token = _analytics_provider_and_token(account)
        return provider.list_existing_posts(access_token, limit=limit)
    except Exception as exc:
        if raise_errors:
            raise
        # Deliberately broad: every failure here means the same thing to the
        # caller. The specific error is logged, not raised.
        logger.warning("history import: %s refused the history read: %s", account.platform, exc)
        return []


def _not_yet_known(account, posts: list) -> list:
    """The posts of ``posts`` no ``PlatformPost`` of this account holds yet,
    under the id the platform lists or any other it is stored under."""
    known = _known_platform_post_ids(account, [i for p in posts for i in (p.platform_post_id, *p.also_known_as)])
    return [p for p in posts if known.isdisjoint((p.platform_post_id, *p.also_known_as))]


def _known_platform_post_ids(account, candidate_ids: list[str]) -> set[str]:
    """Ids already on a ``PlatformPost`` for this account.

    Scoped to the candidates rather than loading the account's whole history:
    an account this product has published to for a year would otherwise pull
    every row to answer a question about fifty.
    """
    from apps.composer.models import PlatformPost

    return set(
        PlatformPost.objects.filter(
            social_account=account,
            platform_post_id__in=candidate_ids,
        ).values_list("platform_post_id", flat=True)
    )


def _create_imported(account, entry, now):
    """The ``PlatformPost`` of one post read from the account's timeline."""
    from apps.composer.models import PlatformPost, Post

    # Each imported post gets its own Post: the parent is what carries the
    # caption and the workspace, and sharing one across unrelated posts
    # would make the composer show them as variants of each other.
    # No status passed: ``Post.status`` is a property derived from its
    # ``PlatformPost`` children, so creating the child below as PUBLISHED
    # is what makes the parent read as published.
    post = Post.objects.create(
        workspace=account.workspace,
        caption=entry.caption,
        published_at=entry.published_at or now,
    )
    return PlatformPost.objects.create(
        post=post,
        social_account=account,
        status=PlatformPost.Status.PUBLISHED,
        platform_post_id=entry.platform_post_id,
        platform_specific_caption=entry.caption,
        # Platforms with a title of their own (a pin's) hand it over in ``extra``.
        platform_specific_title=(entry.extra or {}).get("title") or None,
        published_at=entry.published_at or now,
        platform_extra={
            IMPORT_MARKER: True,
            "imported_at": now.isoformat(),
            "permalink": entry.permalink,
            "media_url": entry.media_url,
            "thumbnail_url": entry.thumbnail_url,
            "media_kind": entry.media_kind,
        },
    )


def find_post_on_platform(account, tokens: list[str]):
    """The account's post a pasted link points at, imported if it was not known.

    ``tokens`` are the parts of the link that identify a post (its id, or the
    code in its address). They are looked for on the account's own timeline,
    so a link to somebody else's post finds nothing. Returns the
    ``PlatformPost`` — the one already stored when this product published the
    post — or ``None``. Raises what the platform raised when the timeline
    could not be read.
    """
    from django.core.cache import cache

    from apps.composer.models import PlatformPost

    tokens = [token for token in tokens if token]
    if not tokens:
        return None

    cache_key = f"analytics:link-search-history:{account.pk}"
    history = cache.get(cache_key)
    if history is None:
        history = _read_history(account, limit=LINK_SEARCH_LIMIT, raise_errors=True)
        cache.set(cache_key, history, LINK_SEARCH_CACHE_SECONDS)

    for entry in history:
        ids = (entry.platform_post_id, *entry.also_known_as)
        if not any(
            token in ids or token in entry.permalink or any(i.endswith(f"_{token}") for i in ids) for token in tokens
        ):
            continue
        # The account's row is held while the post is looked up and created,
        # so the same link asked for twice at once imports it once.
        with transaction.atomic():
            type(account).objects.select_for_update().only("pk").get(pk=account.pk)
            known = PlatformPost.objects.filter(social_account=account, platform_post_id__in=ids).first()
            return known or _create_imported(account, entry, timezone.now())
    return None


@transaction.atomic
def import_history(account, *, provider=None, access_token: str | None = None, limit=DEFAULT_IMPORT_LIMIT, since=None):
    """Create ``PlatformPost`` rows for this account's existing posts.

    ``since`` (an aware datetime) keeps only the posts published from then on;
    a post whose date the platform does not give is kept.

    Idempotent by ``platform_post_id``: a post already known — whether this
    product published it or a previous import created it — is skipped, so
    running this twice imports nothing the second time.
    """
    existing = _read_history(account, provider=provider, access_token=access_token, limit=limit)
    if since is not None:
        existing = [p for p in existing if p.published_at is None or p.published_at >= since]
    if not existing:
        return ImportResult()

    to_create = _not_yet_known(account, existing)

    now = timezone.now()
    created = 0

    for entry in to_create:
        _create_imported(account, entry, now)
        created += 1

    logger.info(
        "history import: %s — %s imported, %s already known",
        account,
        created,
        len(existing) - created,
    )
    return ImportResult(imported=created, skipped=len(existing) - created, available=len(existing))


def import_channel_history(account):
    """The posts the channel already had and, where the platform gives a daily
    series, the account chart for the days before the connection: one action,
    as the analytics page and the account's menu offer it.

    Returns the posts' ``ImportResult`` and how many chart days were filled in.
    """
    from .tasks import backfill_account_series

    result = import_history(account)
    return result, backfill_account_series(account)


def refresh_imported_previews(account, *, provider=None, access_token: str | None = None) -> int:
    """Renew the picture address of the account's imported posts, at most once
    every ``PREVIEW_REFRESH_SECONDS``. Returns how many rows changed.

    One read of the account's history serves every imported post, and an
    account with none costs no call at all. A read that fails is tried again
    only when the next interval comes round, like a read that worked.
    """
    from django.core.cache import cache

    from apps.composer.models import PlatformPost

    if not cache.add(f"analytics:imported-previews:{account.pk}", 1, PREVIEW_REFRESH_SECONDS):
        return 0
    imported = list(
        PlatformPost.objects.filter(social_account=account, platform_extra__has_key=IMPORT_MARKER).only(
            "id", "platform_post_id", "platform_extra"
        )
    )
    if not imported:
        return 0
    fresh = {p.platform_post_id: p for p in _read_history(account, provider=provider, access_token=access_token)}

    changed = []
    for row in imported:
        entry = fresh.get(row.platform_post_id)
        if entry is None or not entry.thumbnail_url or row.platform_extra.get("thumbnail_url") == entry.thumbnail_url:
            continue
        row.platform_extra = {**row.platform_extra, "media_url": entry.media_url, "thumbnail_url": entry.thumbnail_url}
        changed.append(row)
    PlatformPost.objects.bulk_update(changed, ["platform_extra"])
    return len(changed)
