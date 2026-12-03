"""Instagram Graph API provider implementation.

Instagram's API is accessed through the Facebook Graph API. Authentication
uses the Facebook OAuth flow with Instagram-specific scopes.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from urllib.parse import urlencode

import httpx

from . import meta_history
from .base import SocialProvider
from .exceptions import APIError, MessagingError, OAuthError, ProviderError, PublishError, WebhookChannelError
from .meta_accounts import fetch_me_accounts, page_can_publish
from .meta_comments import (
    fetch_instagram_comments,
    find_own_instagram_comment,
    instagram_media_preview,
    parse_graph_time,
    resolve_comment_reply_target,
)
from .meta_errors import permanent_graph_api_error
from .meta_feed_extras import apply_instagram_extras
from .meta_insights import fetch_insights_safe, fetch_insights_series, instagram_media_insights
from .meta_messaging import (
    InstagramMessageBatch,
    build_send_payload,
    enabled,
    fetch_instagram_page_messages,
    fetch_user_profile,
    merge_page_message_subscription,
    meta_subscription_needs_reconnect,
    require_message_id,
    resolve_private_reply_comment_id,
    resolve_recipient_id,
    validate_instagram_text,
)
from .meta_oauth import facebook_login_params
from .types import (
    AccountMetrics,
    AccountProfile,
    AuthType,
    CommentResult,
    ExistingPost,
    InboxMessage,
    MediaType,
    OAuthTokens,
    PostMetrics,
    PostType,
    PublishContent,
    PublishResult,
    RateLimitConfig,
    ReplyResult,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://graph.facebook.com/v25.0"
OAUTH_URL = "https://www.facebook.com/v25.0/dialog/oauth"
TOKEN_URL = f"{BASE_URL}/oauth/access_token"
# What one Instagram Story video may be (Content Publishing API, media_type
# STORIES): up to 60 seconds and 100 MB. Over either, Meta accepts the upload
# and then fails the container with subcode 2207032 "try re-creating the
# media". Shared with the Instagram Login provider: both publish through it.
INSTAGRAM_STORY_VIDEO_LIMITS = (60, 100 * 1024 * 1024)

# Subscribed on the Instagram user, NOT on the linked Facebook Page. These are
# fields of Meta's *Instagram* webhook object; a Page accepts only its own
# ({feed, mention, messages, ...}) and answers anything else with
# "(#100) Param subscribed_fields[0] must be one of {...}". Sending them to the
# Page is what left every Instagram inbox deaf to comments.
#
# Messaging is subscribed separately on the linked Page. Its field list must
# be merged so connecting Instagram never removes Facebook's feed/mention fields.
INSTAGRAM_WEBHOOK_FIELDS = ["comments", "mentions"]
INSTAGRAM_ACCOUNT_INSIGHTS = [
    "reach",
    "views",
    "accounts_engaged",
    "total_interactions",
]
INSTAGRAM_MEDIA_INSIGHTS = [
    "reach",
    "views",
    "likes",
    "comments",
    "saved",
    "shares",
    "total_interactions",
]
INSTAGRAM_MEDIA_FIELDS = [
    "id",
    "caption",
    "media_type",
    "media_product_type",
    "media_url",
    "thumbnail_url",
    "permalink",
    "timestamp",
    "like_count",
    "comments_count",
]

# Fields read for a media item someone else posted: a caption mention or a
# post the account was tagged in. ``username`` names its author; ``owner`` is
# only returned for the account's own media.
INSTAGRAM_FOREIGN_MEDIA_FIELDS = "id,caption,username,timestamp,permalink,media_type"
# The ``/tags`` edge also gives the picture and the kind of post, for the inbox's post card.
INSTAGRAM_TAG_FIELDS = f"{INSTAGRAM_FOREIGN_MEDIA_FIELDS},media_url,thumbnail_url,media_product_type"
# ``mentioned_comment`` exposes no author, only the text and the media it is on.
INSTAGRAM_MENTIONED_COMMENT_FIELDS = "id,text,timestamp,media{id,permalink,username}"
# One page of the ``/tags`` edge per poll: the inbox dedupes on the media id,
# so a poll only has to see what is new since the last one.
INSTAGRAM_TAGS_PAGE_SIZE = 25

# Public fields of another professional account, read through Business
# Discovery, and of its recent posts. ``view_count`` mixes paid and organic.
INSTAGRAM_DISCOVERY_PROFILE_FIELDS = (
    "username,name,biography,website,profile_picture_url,followers_count,follows_count,media_count"
)
INSTAGRAM_DISCOVERY_MEDIA_FIELDS = (
    "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count,"
    "view_count,media_url,thumbnail_url"
)
INSTAGRAM_DISCOVERY_MEDIA_LIMIT = 12
# Hashtag media cannot return ``username`` or ``thumbnail_url``.
INSTAGRAM_HASHTAG_MEDIA_FIELDS = "id,caption,media_type,permalink,timestamp,like_count,comments_count,media_url"
INSTAGRAM_HASHTAG_MEDIA_LIMIT = 24
INSTAGRAM_HASHTAG_EDGES = ("top_media", "recent_media")

# Polling settings for container status checks
CONTAINER_POLL_INTERVAL = 2  # seconds
CONTAINER_POLL_TIMEOUT = 120  # seconds


class InstagramProvider(SocialProvider):
    """Instagram Graph API provider (via Facebook Graph API v25.0)."""

    # Publishes from hosted URLs only — the platform fetches the media
    # itself, so ``PublishContent.media_files`` is never read and the engine
    # can skip downloading the asset to local disk entirely.
    needs_local_media = False

    # One login reaches every Business account linked to a Page it administers;
    # see ``get_user_pages``.
    offers_account_picker = True
    story_video_limits = INSTAGRAM_STORY_VIDEO_LIMITS

    def __init__(self, credentials: dict | None = None):
        creds = dict(credentials or {})
        # Normalize: accept app_id/app_secret as aliases for client_id/client_secret
        if "app_id" in creds and "client_id" not in creds:
            creds["client_id"] = creds.pop("app_id")
        if "app_secret" in creds and "client_secret" not in creds:
            creds["client_secret"] = creds.pop("app_secret")
        super().__init__(creds)

    # ------------------------------------------------------------------
    # Metadata
    # ------------------------------------------------------------------

    @property
    def platform_name(self) -> str:
        return "Instagram"

    @property
    def auth_type(self) -> AuthType:
        return AuthType.OAUTH2

    @property
    def max_caption_length(self) -> int:
        return 2200

    @property
    def supported_post_types(self) -> list[PostType]:
        # VIDEO is accepted (and published as a Reel) even though Instagram has
        # no standalone feed video, because an explicit post_type hint can still
        # deliver it.
        return [PostType.IMAGE, PostType.VIDEO, PostType.CAROUSEL, PostType.REEL, PostType.STORY]

    @property
    def supported_media_types(self) -> list[MediaType]:
        return [MediaType.JPEG, MediaType.PNG, MediaType.GIF, MediaType.MP4, MediaType.MOV]

    # Deleting media is its own Meta permission, not part of publishing.
    delete_post_scope = "instagram_manage_contents"

    @property
    def required_scopes(self) -> list[str]:
        return [
            "instagram_basic",
            "instagram_content_publish",
            "instagram_manage_comments",
            "instagram_manage_insights",
            "instagram_manage_messages",
            "pages_show_list",
            "pages_read_engagement",
            "pages_manage_metadata",
            # The Meta app must carry this permission: Facebook Login refuses
            # the whole dialog over a scope the app was never given.
            self.delete_post_scope,
        ]

    @property
    def dm_oauth_scopes_enabled(self) -> bool:
        return enabled(self.credentials.get("dm_oauth_scopes_enabled", True))

    @property
    def oauth_scopes(self) -> list[str]:
        """Request messaging by default unless the deployment opts out.

        Keep required_scopes complete: grant readback and existing DM access
        must continue to depend on the token, not this permission-request setting.
        """
        return [
            scope
            for scope in self.required_scopes
            if scope != "instagram_manage_messages" or self.dm_oauth_scopes_enabled
        ]

    @property
    def rate_limits(self) -> RateLimitConfig:
        return RateLimitConfig(
            requests_per_hour=200,
            requests_per_day=5000,
            publish_per_day=100,
            extra={"published_posts_per_24h": 100},
        )

    # ------------------------------------------------------------------
    # OAuth (uses Facebook OAuth flow)
    # ------------------------------------------------------------------

    def get_auth_url(self, redirect_uri: str, state: str, code_verifier: str | None = None) -> str:
        params = facebook_login_params(
            client_id=self.credentials["client_id"],
            redirect_uri=redirect_uri,
            state=state,
            scopes=self.oauth_scopes,
            config_id=str(self.credentials.get("config_id") or "").strip(),
        )
        return f"{OAUTH_URL}?{urlencode(params)}"

    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str | None = None) -> OAuthTokens:
        resp = self._request(
            "POST",
            TOKEN_URL,
            params={
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": self.credentials["client_id"],
                "client_secret": self.credentials["client_secret"],
            },
        )
        data = resp.json()
        if "access_token" not in data:
            raise OAuthError(
                "Instagram token exchange failed",
                platform=self.platform_name,
                raw_response=data,
            )
        return OAuthTokens(
            access_token=data["access_token"],
            expires_in=data.get("expires_in"),
            token_type=data.get("token_type", "Bearer"),
            raw_response=data,
        )

    def refresh_token(self, short_lived_token: str) -> OAuthTokens:
        """Exchange short-lived token for a long-lived one (same as Facebook)."""
        resp = self._request(
            "GET",
            f"{BASE_URL}/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": self.credentials["client_id"],
                "client_secret": self.credentials["client_secret"],
                "fb_exchange_token": short_lived_token,
            },
        )
        data = resp.json()
        if "access_token" not in data:
            raise OAuthError(
                "Instagram long-lived token exchange failed",
                platform=self.platform_name,
                raw_response=data,
            )
        return OAuthTokens(
            access_token=data["access_token"],
            expires_in=data.get("expires_in"),
            token_type=data.get("token_type", "Bearer"),
            raw_response=data,
        )

    # ------------------------------------------------------------------
    # Profile
    # ------------------------------------------------------------------

    def get_profile(self, access_token: str) -> AccountProfile:
        ig_user_id = self._get_ig_user_id(access_token)
        resp = self._request(
            "GET",
            f"{BASE_URL}/{ig_user_id}",
            access_token=access_token,
            params={"fields": "id,username,name,profile_picture_url,followers_count,media_count"},
        )
        data = resp.json()
        return AccountProfile(
            platform_id=data["id"],
            name=data.get("name", ""),
            handle=data.get("username"),
            avatar_url=data.get("profile_picture_url"),
            follower_count=data.get("followers_count", 0),
            extra=data,
        )

    # ------------------------------------------------------------------
    # Accounts
    # ------------------------------------------------------------------

    def get_user_pages(self, access_token: str) -> list[dict]:
        """Fetch linked Instagram Business accounts for Facebook-login OAuth.

        The user authenticates through Facebook, but the connected account in
        Connekt Flow should be the Instagram Business account selected from the
        Facebook Pages the user manages.
        """
        raw_pages = fetch_me_accounts(
            self,
            access_token=access_token,
            base_url=BASE_URL,
            fields=(
                "id,name,access_token,category,picture,tasks,"
                "instagram_business_account{id,username,name,profile_picture_url,followers_count,media_count}"
            ),
            error_message="Failed to fetch Instagram accounts",
        )

        accounts: list[dict] = []
        for page in raw_pages:
            ig_account = page.get("instagram_business_account")
            if not ig_account:
                continue

            picture_url = ig_account.get("profile_picture_url")
            if not picture_url and "picture" in page and "data" in page["picture"]:
                picture_url = page["picture"]["data"].get("url")

            username = ig_account.get("username", "")
            name = ig_account.get("name") or username or page.get("name", "")
            account = {
                "id": str(ig_account["id"]),
                "name": name,
                "handle": username,
                "category": page.get("category", ""),
                "picture": picture_url,
                "followers_count": ig_account.get("followers_count", 0),
                "page_id": page.get("id"),
                "page_name": page.get("name", ""),
                "tasks": page.get("tasks") or [],
                "can_publish": page_can_publish(page),
                "can_message": "MESSAGING" in page["tasks"] if "tasks" in page else None,
            }
            page_token = page.get("access_token")
            if page_token:
                account["access_token"] = page_token
            accounts.append(account)
        return accounts

    # ------------------------------------------------------------------
    # Publishing (two-step container flow)
    # ------------------------------------------------------------------

    def _error_for_response(self, response: httpx.Response) -> ProviderError:
        """A refusal Meta marks ``is_transient: false`` is permanent and carries
        Meta's own sentence (``meta_errors.permanent_graph_api_error``)."""
        return permanent_graph_api_error(self, response) or super()._error_for_response(response)

    def publish_post(self, access_token: str, content: PublishContent) -> PublishResult:
        if not content.media_urls:
            raise PublishError(
                "Instagram requires at least one media item",
                platform=self.platform_name,
                retryable=False,
            )

        ig_user_id = content.extra.get("ig_user_id") or self._get_ig_user_id(access_token)

        # A carousel takes 2-20 children; with a single item Meta rejects the
        # parent container, so publish it as an ordinary single post instead.
        if content.post_type == PostType.CAROUSEL and len(content.media_urls) > 1:
            return self._publish_carousel(access_token, ig_user_id, content)
        return self._publish_single(access_token, ig_user_id, content)

    def _publish_single(self, access_token: str, ig_user_id: str, content: PublishContent) -> PublishResult:
        """Publish a single image, reel, or story."""
        payload: dict = {}

        # Stories take no caption: Meta rejects or drops it, so it is not sent.
        if content.text and content.post_type != PostType.STORY:
            payload["caption"] = content.text

        # Route on what the asset *is*, not only on which post types name a
        # video: any post type carrying a video has to reach a video field, or
        # the .mp4 goes out as image_url and Instagram rejects it with "The
        # image format is not supported" (36001).
        url = content.media_urls[0]
        is_video = content.is_video(0)

        if content.post_type == PostType.STORY:
            payload["media_type"] = "STORIES"
            payload["video_url" if is_video else "image_url"] = url
            kind = "story"
        elif is_video or content.post_type in (PostType.REEL, PostType.VIDEO):
            # Instagram has no standalone feed video: a single video is
            # published as a Reel. This also catches a lone video that arrived
            # under some other post type — PostType.VIDEO (the engine's
            # fallback for one video asset) or a CAROUSEL that ended up with a
            # single item.
            payload["media_type"] = "REELS"
            payload["video_url"] = url
            kind = "reel"
        else:
            payload["image_url"] = url
            kind = "image"
        apply_instagram_extras(payload, content.extra, kind=kind)

        # Step 1: create container
        container_id = self._create_container(access_token, ig_user_id, payload)

        # Step 2: wait for container to be ready
        self._wait_for_container(access_token, container_id)

        # Step 3: publish
        return self._publish_container(access_token, ig_user_id, container_id)

    def _publish_carousel(self, access_token: str, ig_user_id: str, content: PublishContent) -> PublishResult:
        """Publish a carousel post with multiple media items."""
        child_ids: list[str] = []
        child_payloads: list[dict] = []

        for index, url in enumerate(content.media_urls):
            child_payload: dict = {
                "is_carousel_item": True,
            }
            if content.is_video(index):
                child_payload["media_type"] = "VIDEO"
                child_payload["video_url"] = url
            else:
                child_payload["image_url"] = url
                # Tagged people go on the first photo; a carousel parent
                # takes no tags of its own.
                if not any("user_tags" in previous for previous in child_payloads):
                    apply_instagram_extras(child_payload, content.extra, kind="carousel_item")
            child_payloads.append(child_payload)

            child_id = self._create_container(access_token, ig_user_id, child_payload)
            self._wait_for_container(access_token, child_id)
            child_ids.append(child_id)

        # Create carousel container
        carousel_payload: dict = {
            "media_type": "CAROUSEL",
            "children": ",".join(child_ids),
        }
        if content.text:
            carousel_payload["caption"] = content.text
        apply_instagram_extras(carousel_payload, content.extra, kind="carousel")

        carousel_id = self._create_container(access_token, ig_user_id, carousel_payload)
        self._wait_for_container(access_token, carousel_id)

        return self._publish_container(access_token, ig_user_id, carousel_id)

    def _create_container(self, access_token: str, ig_user_id: str, payload: dict) -> str:
        resp = self._request(
            "POST",
            f"{BASE_URL}/{ig_user_id}/media",
            access_token=access_token,
            json=payload,
        )
        data = resp.json()
        container_id = data.get("id")
        if not container_id:
            raise PublishError(
                "Failed to create Instagram media container",
                platform=self.platform_name,
                raw_response=data,
            )
        return container_id

    def _wait_for_container(self, access_token: str, container_id: str) -> None:
        """Poll container status until FINISHED or error."""

        def finished() -> bool:
            resp = self._request(
                "GET",
                f"{BASE_URL}/{container_id}",
                access_token=access_token,
                params={"fields": "status_code,status"},
            )
            data = resp.json()
            status = data.get("status_code", "")
            if status == "ERROR":
                raise PublishError(
                    f"Instagram container failed: {data.get('status', 'unknown error')}",
                    platform=self.platform_name,
                    raw_response=data,
                )
            return status == "FINISHED"

        self._poll_until(
            finished,
            deadline=time.monotonic() + CONTAINER_POLL_TIMEOUT,
            interval=CONTAINER_POLL_INTERVAL,
            on_timeout=lambda: PublishError("Instagram container processing timed out", platform=self.platform_name),
        )

    def _publish_container(self, access_token: str, ig_user_id: str, container_id: str) -> PublishResult:
        resp = self._request(
            "POST",
            f"{BASE_URL}/{ig_user_id}/media_publish",
            access_token=access_token,
            json={"creation_id": container_id},
        )
        data = resp.json()
        media_id = data.get("id", "")
        return PublishResult(
            platform_post_id=media_id,
            url=f"https://www.instagram.com/p/{media_id}/",
            extra=data,
        )

    @classmethod
    def can_delete_post(cls, post_format: str) -> bool:
        # Posts, Reels, Stories and whole carousels; never a post run as an ad.
        return True

    def delete_post(self, access_token: str, post_id: str, *, post_format: str = "default") -> None:
        self._request("DELETE", f"{BASE_URL}/{post_id}", access_token=access_token)

    # ------------------------------------------------------------------
    # Comments
    # ------------------------------------------------------------------

    def publish_comment(self, access_token: str, post_id: str, text: str) -> CommentResult:
        """Comment on a media item (used for the first comment).

        No ``fields`` param: Meta answers a comment POST that carries one with
        error code 20 / subcode 1772107 ("does not support the requested
        response format") *after* creating the comment. The call then reads as a
        clean 400, the retry queue re-sends it, and the account ends up with one
        comment per attempt.
        """
        resp = self._request(
            "POST",
            f"{BASE_URL}/{post_id}/comments",
            access_token=access_token,
            json={"message": text},
        )
        data = resp.json()
        return CommentResult(platform_comment_id=data["id"], extra=data)

    def find_own_comment(self, access_token: str, post_id: str, text: str) -> str | None:
        """Find a comment this account already left on ``post_id``.

        Called before retrying a first comment whose previous attempt failed —
        the platform may have created it anyway.
        """
        return find_own_instagram_comment(
            self._request,
            api_base=BASE_URL,
            access_token=access_token,
            media_id=post_id,
            text=text,
            # Both set by _resolve_publish_credentials in apps/publisher/engine.py.
            own_id=str(self.credentials.get("ig_user_id") or ""),
            own_handle=str(self.credentials.get("account_handle") or ""),
        )

    # ------------------------------------------------------------------
    # Analytics
    # ------------------------------------------------------------------

    def get_post_metrics(self, access_token: str, post_id: str) -> PostMetrics:
        fields = self._get_media_fields(access_token, post_id)
        values, errors = fetch_insights_safe(
            self._request,
            platform=self.platform_name,
            endpoint=f"{BASE_URL}/{post_id}/insights",
            access_token=access_token,
            metrics=instagram_media_insights(fields, INSTAGRAM_MEDIA_INSIGHTS),
            endpoint_type="media",
            require_success=True,
        )
        likes = values.get("likes", fields.get("like_count", 0))
        comments = values.get("comments", fields.get("comments_count", 0))

        return PostMetrics(
            reach=values.get("reach", 0),
            likes=likes,
            comments=comments,
            saves=values.get("saved", 0),
            shares=values.get("shares", 0),
            video_views=values.get("views", 0),
            extra={
                "total_interactions": values.get("total_interactions", 0),
                "raw_fields": fields,
                "raw_insights": values,
                "insight_errors": errors,
            },
        )

    def list_existing_posts(self, access_token: str, *, limit: int = 100) -> list[ExistingPost]:
        """The linked Instagram Business account's own media."""
        return meta_history.list_instagram_history(
            self._request,
            api_base=BASE_URL,
            owner=self._get_ig_user_id(access_token),
            access_token=access_token,
            limit=limit,
        )

    #: Account metrics Meta will break out per day. The rest of
    #: ``INSTAGRAM_ACCOUNT_INSIGHTS`` are ``total_value`` only — the API
    #: returns a single number for the whole range however it is asked — so a
    #: backfill can rebuild the reach chart and nothing else.
    HISTORICAL_ACCOUNT_METRICS = ("reach",)

    def get_account_metrics_series(
        self, access_token: str, date_range: tuple[datetime, datetime]
    ) -> dict[str, dict[str, float]]:
        """Daily reach for the range. See ``HISTORICAL_ACCOUNT_METRICS``."""
        return fetch_insights_series(
            self._request,
            platform=self.platform_name,
            endpoint=f"{BASE_URL}/{self._get_ig_user_id(access_token)}/insights",
            access_token=access_token,
            metrics=list(self.HISTORICAL_ACCOUNT_METRICS),
            since=int(date_range[0].timestamp()),
            until=int(date_range[1].timestamp()),
        )

    def get_account_metrics(self, access_token: str, date_range: tuple[datetime, datetime]) -> AccountMetrics:
        ig_user_id = self.credentials.get("ig_user_id", "me")
        since = int(date_range[0].timestamp())
        until = int(date_range[1].timestamp())
        values, errors = fetch_insights_safe(
            self._request,
            platform=self.platform_name,
            endpoint=f"{BASE_URL}/{ig_user_id}/insights",
            access_token=access_token,
            metrics=INSTAGRAM_ACCOUNT_INSIGHTS,
            base_params={
                "period": "day",
                "since": since,
                "until": until,
            },
            metric_params={
                "views": {"metric_type": "total_value"},
                "accounts_engaged": {"metric_type": "total_value"},
                "total_interactions": {"metric_type": "total_value"},
            },
            endpoint_type="account",
            require_success=True,
        )
        profile = self._get_profile_fields(access_token, ig_user_id)
        # ``None`` means the fetch FAILED (vs a real 0): leave followers unset so
        # _account_metrics_to_dict skips it and we don't poison the snapshot with 0.
        followers = profile.get("followers_count", 0) if profile is not None else None

        return AccountMetrics(
            reach=values.get("reach", 0),
            followers=followers,
            extra={
                "views": values.get("views", 0),
                "accounts_engaged": values.get("accounts_engaged", 0),
                "total_interactions": values.get("total_interactions", 0),
                "raw_insights": values,
                "insight_errors": errors,
            },
        )

    # ------------------------------------------------------------------
    # Inbox
    # ------------------------------------------------------------------

    def get_messages(self, access_token: str, since: datetime | None = None) -> list[InboxMessage]:
        messages = InstagramMessageBatch()
        failures = []
        for label, fetch in (
            ("comment", self._fetch_media_comments),
            ("tag", self._fetch_tagged_media),
            ("DM", self._fetch_direct_messages),
        ):
            try:
                batch = fetch(access_token, since)
                messages.extend(batch)
                if isinstance(batch, InstagramMessageBatch):
                    messages.poll_state = batch.poll_state
            except Exception as exc:
                failures.append(exc)
                logger.warning("Instagram %s poll failed: error_type=%s", label, type(exc).__name__)
        if failures and not messages and messages.poll_state is None:
            raise failures[0]
        return messages

    def _fetch_direct_messages(self, access_token: str, since: datetime | None = None) -> list[InboxMessage]:
        page_id = self.credentials.get("page_id")
        # Legacy comment-only connections can still sync their comments.
        if not page_id or self.credentials.get("messaging_access") is False:
            return []
        if "instagram_manage_messages" in self.credentials.get("missing_scopes", []):
            return []
        return fetch_instagram_page_messages(
            self._request,
            base_url=BASE_URL,
            page_id=page_id,
            owner_id=self.credentials.get("ig_user_id"),
            access_token=access_token,
            since=since,
            poll_state=self.credentials.get("instagram_dm_poll_state"),
        )

    def reply_to_message(
        self, access_token: str, message_id: str, text: str, extra: dict | None = None, *, human_agent: bool = False
    ) -> ReplyResult:
        """Send an Instagram DM through the linked Page's Send API.

        ``extra["private_reply_to_comment_id"]`` sends it as a private reply to
        that comment, which needs no IGSID — the commenter may never have
        messaged the account, so no scoped ID exists yet. The linked Page is
        still required: this login path always sends with the Page token.
        ``extra["quote_message_id"]`` sends it as a reply to that message of
        the chat, the customer's or one of ours.
        """
        page_id = self.credentials.get("page_id")
        private_reply_comment_id = resolve_private_reply_comment_id(extra)
        recipient_id = resolve_recipient_id(extra)
        if not page_id:
            raise MessagingError(
                "Reconnect Instagram to obtain its linked Page and Page token.", platform=self.platform_name
            )
        if not recipient_id and not private_reply_comment_id:
            raise MessagingError(
                "The original message is missing its Instagram-scoped sender ID.", platform=self.platform_name
            )
        # An audio goes alone, without text.
        if not (extra or {}).get("audio_url"):
            validate_instagram_text(text, platform=self.platform_name)
        # Buttons on ``extra`` — see the note in ``facebook.py``.
        payload = build_send_payload(
            recipient_id,
            text,
            human_agent=human_agent,
            comment_id=private_reply_comment_id,
            buttons=(extra or {}).get("buttons"),
            image_url=(extra or {}).get("image_url", ""),
            audio_url=(extra or {}).get("audio_url", ""),
        )
        quoted = str((extra or {}).get("quote_message_id") or "")
        if quoted and not private_reply_comment_id:
            payload["reply_to"] = {"mid": quoted}
        data = self._request("POST", f"{BASE_URL}/{page_id}/messages", access_token=access_token, json=payload).json()
        return ReplyResult(platform_message_id=require_message_id(data, platform=self.platform_name), extra=data)

    def react_to_message(self, access_token: str, message_id: str, emoji: str, recipient: str) -> None:
        """Put a heart on a message of the chat, or take it off with ``""``.

        Instagram's Send API has one reaction, ``love``, whatever ``emoji`` is.
        """
        page_id = self.credentials.get("page_id")
        if not page_id:
            raise MessagingError(
                "Reconnect Instagram to obtain its linked Page and Page token.", platform=self.platform_name
            )
        if not recipient or not message_id:
            raise MessagingError(
                "The original message is missing its Instagram-scoped sender ID.", platform=self.platform_name
            )
        payload: dict = {"message_id": message_id}
        if emoji:
            payload["reaction"] = "love"
        self._request(
            "POST",
            f"{BASE_URL}/{page_id}/messages",
            access_token=access_token,
            json={
                "recipient": {"id": recipient},
                "sender_action": "react" if emoji else "unreact",
                "payload": payload,
            },
        )

    def _fetch_media_comments(self, access_token: str, since: datetime | None = None) -> list[InboxMessage]:
        """Poll comments on the account's recent media.

        Polling is the fallback for missed or unavailable comment webhooks.
        """
        ig_user_id = str(self.credentials.get("ig_user_id") or "")
        if not ig_user_id:
            # Deliberately not falling back to ``_get_ig_user_id``: it picks the
            # first Page with a linked IG account, and on a multi-page login
            # that is a different account whose media we would poll into this
            # workspace's inbox.
            logger.warning("Skipping Instagram comment poll: no ig_user_id in credentials")
            return []

        return fetch_instagram_comments(
            self._request,
            platform=self.platform_name,
            host=BASE_URL,
            media_url=f"{BASE_URL}/{ig_user_id}/media",
            access_token=access_token,
            since=since,
            owner_id=ig_user_id,
            owner_handle=str(self.credentials.get("account_handle") or ""),
        )

    def _fetch_tagged_media(self, access_token: str, since: datetime | None = None) -> list[InboxMessage]:
        """Posts by other accounts that tagged this one in the photo.

        Meta sends no webhook for a tag, so the ``/tags`` edge is polled. A tag
        cannot be answered through the API ("commenting on photos in which you
        were tagged is not supported"), so these arrive as ``tag`` items the
        inbox shows without a reply box. ``since`` is not applied: dedupe on
        the media id already keeps a repeat poll from filing anything twice.
        """
        ig_user_id = str(self.credentials.get("ig_user_id") or "")
        if not ig_user_id or "instagram_manage_comments" in self.credentials.get("missing_scopes", []):
            return []
        data = self._request(
            "GET",
            f"{BASE_URL}/{ig_user_id}/tags",
            access_token=access_token,
            params={"fields": INSTAGRAM_TAG_FIELDS, "limit": INSTAGRAM_TAGS_PAGE_SIZE},
        ).json()
        messages = []
        for media in data.get("data", []):
            media_id = str(media.get("id") or "")
            if not media_id:
                continue
            username = str(media.get("username") or "")
            preview = instagram_media_preview(media)
            messages.append(
                InboxMessage(
                    platform_message_id=f"tag_{media_id}",
                    sender_id=username,
                    sender_name=username or "Instagram",
                    text=str(media.get("caption") or ""),
                    timestamp=parse_graph_time(media.get("timestamp")) or datetime.now(UTC),
                    message_type="tag",
                    extra={
                        "media_id": media_id,
                        "permalink": media.get("permalink") or "",
                        "source": "poll",
                        # Re-polled every cycle, so the CDN link is refreshed before it expires.
                        "post_image": preview["image_url"],
                        "post_origin": preview["product_type"],
                    },
                )
            )
        return messages

    def get_mention(self, access_token: str, *, media_id: str, comment_id: str = "") -> dict:
        """What a mention says, for one the ``mentions`` webhook named only by id.

        Returns ``{"text", "username", "timestamp", "permalink"}``; ``username``
        is empty for a comment mention, which Meta returns without its author.
        Errors propagate: the caller decides whether the placeholder stays.
        """
        ig_user_id = str(self.credentials.get("ig_user_id") or "")
        if not ig_user_id:
            raise APIError("Reconnect Instagram to read its mentions.", platform=self.platform_name)
        if comment_id:
            field = f"mentioned_comment.comment_id({comment_id}){{{INSTAGRAM_MENTIONED_COMMENT_FIELDS}}}"
        else:
            field = f"mentioned_media.media_id({media_id}){{{INSTAGRAM_FOREIGN_MEDIA_FIELDS}}}"
        data = self._request(
            "GET",
            f"{BASE_URL}/{ig_user_id}",
            access_token=access_token,
            params={"fields": field},
        ).json()
        if comment_id:
            found = data.get("mentioned_comment") or {}
            media = found.get("media") or {}
            return {
                "text": str(found.get("text") or ""),
                "username": "",
                "timestamp": found.get("timestamp") or "",
                "permalink": media.get("permalink") or "",
            }
        found = data.get("mentioned_media") or {}
        return {
            "text": str(found.get("caption") or ""),
            "username": str(found.get("username") or ""),
            "timestamp": found.get("timestamp") or "",
            "permalink": found.get("permalink") or "",
        }

    # ------------------------------------------------------------------
    # Research (Business Discovery, hashtag search)
    # ------------------------------------------------------------------

    def _research_user_id(self) -> str:
        ig_user_id = str(self.credentials.get("ig_user_id") or "")
        if not ig_user_id:
            raise APIError("Reconnect Instagram to use it for research.", platform=self.platform_name)
        return ig_user_id

    def business_discovery(self, access_token: str, username: str) -> dict:
        """Public profile and recent posts of another business or creator account.

        Queried *through* the connected account: Meta answers only for
        professional accounts, and not for age-gated ones. Returns the profile
        fields plus ``media`` (a list, newest first).
        """
        handle = username.strip().lstrip("@")
        fields = (
            f"business_discovery.username({handle}){{{INSTAGRAM_DISCOVERY_PROFILE_FIELDS},"
            f"media.limit({INSTAGRAM_DISCOVERY_MEDIA_LIMIT}){{{INSTAGRAM_DISCOVERY_MEDIA_FIELDS}}}}}"
        )
        data = self._request(
            "GET",
            f"{BASE_URL}/{self._research_user_id()}",
            access_token=access_token,
            params={"fields": fields},
        ).json()
        profile = dict(data.get("business_discovery") or {})
        profile["media"] = list((profile.get("media") or {}).get("data") or [])
        return profile

    def hashtag_media(self, access_token: str, hashtag: str, *, edge: str = "top_media") -> list[dict]:
        """Public posts carrying a hashtag, the most popular or the most recent.

        Needs the Instagram Public Content Access feature approved in App
        Review. Each distinct hashtag counts against Meta's limit of 30 per
        account in a rolling seven days, whether looked up by name or by id.
        """
        if edge not in INSTAGRAM_HASHTAG_EDGES:
            raise ValueError(f"Unknown hashtag edge {edge!r}")
        user_id = self._research_user_id()
        found = self._request(
            "GET",
            f"{BASE_URL}/ig_hashtag_search",
            access_token=access_token,
            params={"user_id": user_id, "q": hashtag.strip().lstrip("#")},
        ).json()
        hashtag_id = next((str(item.get("id")) for item in found.get("data") or [] if item.get("id")), "")
        if not hashtag_id:
            return []
        data = self._request(
            "GET",
            f"{BASE_URL}/{hashtag_id}/{edge}",
            access_token=access_token,
            params={
                "user_id": user_id,
                "fields": INSTAGRAM_HASHTAG_MEDIA_FIELDS,
                "limit": INSTAGRAM_HASHTAG_MEDIA_LIMIT,
            },
        ).json()
        return list(data.get("data") or [])

    def fetch_user_profile(self, access_token: str, user_id: str, fields: tuple[str, ...] | None = None) -> dict:
        """Profile fields for one person, or an empty dict. See ``SocialProvider``.

        Meta only answers for someone who has messaged the business, so a
        commenter who has not yields nothing — see
        ``meta_messaging.fetch_user_profile``.
        """
        return fetch_user_profile(
            self._request,
            base_url=BASE_URL,
            user_id=user_id,
            access_token=access_token,
            **({"fields": fields} if fields else {}),
        )

    def reply_to_comment(self, access_token: str, comment_id: str, text: str, extra: dict | None = None) -> ReplyResult:
        """Reply to a comment, or comment on a media item.

        Which object and edge to post to depends on what the inbox item is —
        see ``resolve_comment_reply_target``. A mention is on media another
        account owns, where those edges are refused; Meta takes the reply on
        the account's own ``/mentions`` edge instead, naming the media and, for
        a comment mention, the comment.
        """
        extra = extra or {}
        if extra.get("mention"):
            return self._reply_to_mention(access_token, comment_id, text, extra)
        target, edge = resolve_comment_reply_target(comment_id, extra)
        resp = self._request(
            "POST",
            f"{BASE_URL}/{target}/{edge}",
            access_token=access_token,
            json={"message": text},
        )
        data = resp.json()
        return ReplyResult(platform_message_id=data.get("id", ""), extra=data)

    def _reply_to_mention(self, access_token: str, mention_id: str, text: str, extra: dict) -> ReplyResult:
        ig_user_id = str(self.credentials.get("ig_user_id") or "")
        media_id = str(extra.get("media_id") or extra.get("post_id") or "")
        if not ig_user_id or not media_id:
            raise MessagingError("Reconnect Instagram to reply to this mention.", platform=self.platform_name)
        payload = {"media_id": media_id, "message": text}
        comment_id = str(extra.get("comment_id") or "")
        if comment_id:
            payload["comment_id"] = comment_id
        data = self._request(
            "POST",
            f"{BASE_URL}/{ig_user_id}/mentions",
            access_token=access_token,
            json=payload,
        ).json()
        return ReplyResult(platform_message_id=data.get("id", ""), extra=data)

    def inspect_token(self, access_token: str) -> dict | None:
        """Inspect credential identity without confusing Page scopes with consent."""
        client_id = self.credentials.get("client_id")
        client_secret = self.credentials.get("client_secret")
        if not client_id or not client_secret:
            return None
        resp = self._request(
            "GET",
            f"{BASE_URL}/debug_token",
            params={"input_token": access_token, "access_token": f"{client_id}|{client_secret}"},
        )
        return resp.json().get("data") or None

    def get_user_granted_scopes(self, user_access_token: str = "", *, user_id: str = "") -> set[str] | None:
        """Read the person's consent, using their token or an app-authorized ID."""
        access_token = user_access_token
        target = "me"
        if user_id:
            client_id = self.credentials.get("client_id")
            client_secret = self.credentials.get("client_secret")
            if not client_id or not client_secret:
                return None
            access_token = f"{client_id}|{client_secret}"
            target = user_id
        if not access_token:
            return None
        resp = self._request("GET", f"{BASE_URL}/{target}/permissions", access_token=access_token)
        data = resp.json().get("data")
        if not isinstance(data, list):
            return None
        return {row["permission"] for row in data if row.get("status") == "granted" and row.get("permission")}

    def get_granted_scopes(self, access_token: str) -> set[str] | None:
        """Read the grant back by inspecting the token itself.

        Not ``/me/permissions``: these accounts hold a *Page* token, and ``/me``
        resolves to whatever the token identifies — the Page, which has no
        ``permissions`` edge. ``/debug_token`` reports the scopes carried by any
        token, Page ones included, and is the documented way to ask.

        Needs an app access token to make the call, so a provider built without
        app credentials reports "unknown" rather than guessing.
        """
        client_id = self.credentials.get("client_id")
        client_secret = self.credentials.get("client_secret")
        if not client_id or not client_secret:
            return None

        try:
            resp = self._request(
                "GET",
                f"{BASE_URL}/debug_token",
                params={
                    "input_token": access_token,
                    # Meta's documented app-token form. Never log this.
                    "access_token": f"{client_id}|{client_secret}",
                },
            )
        except ProviderError:
            logger.warning("Could not read granted permissions for %s", self.platform_name)
            return None

        data = resp.json().get("data") or {}
        scopes = data.get("scopes")
        if scopes is None:
            # A token Meta declines to describe is unknown, not unscoped.
            return None
        return set(scopes)

    def revoke_token(self, access_token: str) -> bool:
        """Deliberately a no-op — see ``FacebookProvider.revoke_token``.

        This connection shares the Facebook user's grant, so revoking it would
        also sever every sibling connection. Left explicit rather than
        inherited so the next reader does not "fix" it by adding
        DELETE /me/permissions.
        """
        return False

    # ------------------------------------------------------------------
    # Webhooks
    # ------------------------------------------------------------------

    def subscribe_webhooks(self, access_token: str, account_id: str) -> bool:
        """Subscribe to Instagram webhooks on the Instagram user.

        ``account_id`` is the IG user ID, not the ID of the Facebook Page the
        account is linked to — see ``INSTAGRAM_WEBHOOK_FIELDS`` for why the Page
        cannot carry these fields. The app must also be subscribed to the
        Instagram object in the Meta App Dashboard; no API call can set that.
        """
        failures = []
        needs_reconnect = False
        try:
            resp = self._request(
                "POST",
                f"{BASE_URL}/{account_id}/subscribed_apps",
                access_token=access_token,
                params={"subscribed_fields": ",".join(INSTAGRAM_WEBHOOK_FIELDS)},
            )
            if not resp.json().get("success"):
                failures.append("Comment/mention notifications were not enabled.")
        except Exception as exc:
            needs_reconnect |= meta_subscription_needs_reconnect(exc)
            failures.append(
                "Comment/mention notifications failed. Reconnect Instagram to restore comment permissions."
                if needs_reconnect
                else "Comment/mention notifications failed. Try again."
            )
        page_id = self.credentials.get("page_id")
        if page_id:
            missing = set(self.credentials.get("missing_scopes", []))
            if "pages_manage_metadata" in missing:
                failures.append("DM notifications require Page metadata permissions. Reconnect Instagram.")
                needs_reconnect = True
            elif "instagram_manage_messages" in missing and not self.dm_oauth_scopes_enabled:
                # The account cannot grant a permission we deliberately omit.
                # Keep its comment subscription without prompting a reconnect.
                pass
            elif "instagram_manage_messages" in missing or self.credentials.get("messaging_access") is False:
                failures.append(
                    "DM notifications require messaging permissions and Page messaging access. Reconnect Instagram."
                )
                needs_reconnect = True
            else:
                try:
                    if not merge_page_message_subscription(
                        self._request,
                        base_url=BASE_URL,
                        page_id=page_id,
                        access_token=access_token,
                        app_id=self.credentials.get("client_id"),
                    ):
                        failures.append("DM notifications could not be confirmed on the linked Page.")
                except Exception as exc:
                    dm_needs_reconnect = meta_subscription_needs_reconnect(exc)
                    needs_reconnect |= dm_needs_reconnect
                    failures.append(
                        "DM notifications failed. Check messaging permissions and reconnect Instagram."
                        if dm_needs_reconnect
                        else "DM notifications failed. Try again."
                    )
        if failures:
            raise WebhookChannelError(" ".join(failures), platform=self.platform_name, needs_reconnect=needs_reconnect)
        return True

    def unsubscribe_webhooks(self, access_token: str, account_id: str) -> bool:
        resp = self._request(
            "DELETE",
            f"{BASE_URL}/{account_id}/subscribed_apps",
            access_token=access_token,
        )
        success = bool(resp.json().get("success"))
        page_id = self.credentials.get("page_id")
        if page_id and not self.credentials.get("preserve_page_subscription"):
            self._request("DELETE", f"{BASE_URL}/{page_id}/subscribed_apps", access_token=access_token)
        return success

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_ig_user_id(self, access_token: str) -> str:
        """Resolve the Instagram Business Account ID from the connected
        Facebook Page.

        The IG user ID can be stored in credentials to avoid an extra API call.
        """
        if "ig_user_id" in self.credentials:
            return self.credentials["ig_user_id"]

        # Get pages and find the one with an instagram_business_account
        resp = self._request(
            "GET",
            f"{BASE_URL}/me/accounts",
            access_token=access_token,
            params={"fields": "id,instagram_business_account"},
        )
        for page in resp.json().get("data", []):
            ig_account = page.get("instagram_business_account")
            if ig_account:
                return ig_account["id"]

        raise APIError(
            "No Instagram Business Account found linked to any Facebook Page",
            platform=self.platform_name,
        )

    def _get_profile_fields(self, access_token: str, ig_user_id: str) -> dict | None:
        # Returns ``None`` on failure so callers can distinguish a failed fetch
        # from a successful one with no data (a genuine 0).
        try:
            return self._request(
                "GET",
                f"{BASE_URL}/{ig_user_id}",
                access_token=access_token,
                params={"fields": "id,username,name,profile_picture_url,followers_count,media_count"},
            ).json()
        except APIError as exc:
            logger.debug("Instagram profile fields unavailable for %s: %s", ig_user_id, exc)
            return None

    def get_post_preview(self, access_token: str, post_id: str) -> dict | None:
        fields = self._get_media_fields(access_token, post_id)
        if not fields:
            raise APIError(f"Instagram media {post_id} could not be read.", platform=self.platform_name)
        return instagram_media_preview(fields)

    def _get_media_fields(self, access_token: str, media_id: str) -> dict:
        try:
            return self._request(
                "GET",
                f"{BASE_URL}/{media_id}",
                access_token=access_token,
                params={"fields": ",".join(INSTAGRAM_MEDIA_FIELDS)},
            ).json()
        except APIError as exc:
            logger.debug("Instagram media fields unavailable for %s: %s", media_id, exc)
            return {}
