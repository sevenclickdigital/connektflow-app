"""Models for the Unified Social Inbox (F-3.1)."""

import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from apps.common.managers import WorkspaceScopedManager


class InboxMessage(models.Model):
    api_refreshed_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class MessageType(models.TextChoices):
        COMMENT = "comment", _("Comment")
        MENTION = "mention", _("Mention")
        # A post by another account that tagged this one in the photo. Kept
        # apart from MENTION because the platform offers no way to answer it.
        TAG = "tag", pgettext_lazy("inbox message type", "Tag")
        DM = "dm", _("Direct Message")
        REVIEW = "review", _("Review")

    class Status(models.TextChoices):
        # One entry's state, an adjective: "Open" here is never the verb.
        UNREAD = "unread", pgettext_lazy("inbox status", "Unread")
        OPEN = "open", pgettext_lazy("inbox status", "Open")
        RESOLVED = "resolved", pgettext_lazy("inbox status", "Resolved")
        ARCHIVED = "archived", pgettext_lazy("inbox status", "Archived")

    class Sentiment(models.TextChoices):
        POSITIVE = "positive", _("Positive")
        NEUTRAL = "neutral", _("Neutral")
        NEGATIVE = "negative", _("Negative")

    class SentimentSource(models.TextChoices):
        AUTO = "auto", _("Auto")
        MANUAL = "manual", _("Manual")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="inbox_messages",
    )
    social_account = models.ForeignKey(
        "social_accounts.SocialAccount",
        on_delete=models.CASCADE,
        related_name="inbox_messages",
    )
    platform_message_id = models.CharField(max_length=255, db_index=True)
    message_type = models.CharField(
        max_length=20,
        choices=MessageType.choices,
        default=MessageType.COMMENT,
        db_index=True,
    )
    sender_name = models.CharField(max_length=255)
    sender_handle = models.CharField(max_length=255, blank=True, default="")
    sender_avatar_url = models.URLField(max_length=500, blank=True, default="")
    body = models.TextField(blank=True, default="")
    sentiment = models.CharField(
        max_length=10,
        choices=Sentiment.choices,
        default=Sentiment.NEUTRAL,
        db_index=True,
    )
    sentiment_source = models.CharField(
        max_length=10,
        choices=SentimentSource.choices,
        default=SentimentSource.AUTO,
    )
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.UNREAD,
        db_index=True,
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_inbox_messages",
    )
    parent_message = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="thread_replies",
    )
    related_post = models.ForeignKey(
        "composer.PlatformPost",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="inbox_messages",
    )
    extra = models.JSONField(default=dict, blank=True)
    received_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "inbox_message"
        ordering = ["-received_at"]
        unique_together = [("social_account", "platform_message_id")]
        indexes = [
            models.Index(
                fields=["workspace", "status", "-received_at"],
                name="inbox_msg_ws_status_recv",
            ),
            models.Index(
                fields=["workspace", "assigned_to", "status"],
                name="inbox_msg_ws_assign_status",
            ),
            models.Index(
                fields=["workspace", "social_account", "-received_at"],
                name="inbox_msg_ws_account_recv",
            ),
            # The open inbox polls for its newest row every few seconds.
            models.Index(
                fields=["workspace", "-created_at"],
                name="inbox_msg_ws_created",
            ),
        ]

    @classmethod
    def fit_platform_fields(cls, fields: dict) -> dict:
        """``fields`` with the strings a platform authored cut to their columns.

        The sender's name and handle are whatever the platform sends; one longer
        than its column would fail the insert and, in a poll, every message
        listed after it. An avatar URL that does not fit is dropped: a cut URL
        loads nothing. ``platform_message_id`` is left alone, it is the identity.
        """
        fitted = dict(fields)
        for name in ("sender_name", "sender_handle", "sender_avatar_url"):
            value = fitted.get(name)
            max_length = getattr(cls._meta.get_field(name), "max_length", None)
            if max_length and isinstance(value, str) and len(value) > max_length:
                fitted[name] = "" if name == "sender_avatar_url" else value[:max_length]
        return fitted

    def __str__(self):
        return f"{self.get_message_type_display()} from {self.sender_name}"

    @property
    def spoken_sender_name(self) -> str:
        """The sender's name as a reply may say it: never the platform id a private message is filed under.

        Until the person's profile names the message (``services.fill_sender_name``)
        this is the @handle a poll recorded, or nothing.
        """
        if self.message_type != self.MessageType.DM or (self.sender_name and self.sender_name != self.sender_handle):
            # A comment's author is known by their @handle, which is name and handle at once.
            return self.sender_name
        return str((self.extra or {}).get("sender_username") or "")

    # Why a message has no content any more, as the key set in ``extra``: its
    # sender unsent it on the platform, or the team deleted it from the inbox.
    ERASED_BY_SENDER = "is_deleted"
    ERASED_BY_TEAM = "is_removed"
    ERASED_REASONS = (ERASED_BY_SENDER, ERASED_BY_TEAM)

    @property
    def erased_reason(self) -> str:
        """Which of ``ERASED_REASONS`` emptied this message, or ""."""
        extra = self.extra or {}
        return next((reason for reason in self.ERASED_REASONS if extra.get(reason)), "")

    def erase_content(self, reason: str) -> None:
        """Drop the text and the attachments, in memory; the caller saves ``body`` and ``extra``.

        The row stays: it is the conversation's history, its reply window and
        what stops the next poll from bringing the message back. The webhook's
        own copy of the text and attachments, kept under ``extra["message"]``,
        goes too.
        """
        extra = {**(self.extra or {}), reason: True, "attachments": []}
        raw = extra.get("message")
        if isinstance(raw, dict):
            extra["message"] = {key: value for key, value in raw.items() if key not in ("text", "attachments")}
        self.body = ""
        self.extra = extra

    @property
    def platform(self):
        return self.social_account.platform

    @property
    def attachments(self):
        from providers.meta_messaging import normalize_attachments

        extra = self.extra or {}
        # A Messenger webhook nests the attachments in its ``message`` object;
        # a Facebook comment webhook stores the comment's text under that key.
        nested = extra.get("message")
        nested_attachments = nested.get("attachments", []) if isinstance(nested, dict) else []
        return normalize_attachments(extra.get("attachments", nested_attachments))

    # The kind of post a comment hangs off, as inbox_services.post_preview
    # names it from the post's format or the platform's product type.
    ORIGIN_CHOICES = [
        ("feed", pgettext_lazy("inbox message origin", "Feed")),
        ("story", pgettext_lazy("inbox message origin", "Story")),
        ("reel", pgettext_lazy("inbox message origin", "Reels")),
    ]

    # PlatformPost.format -> origin, for posts published through Connekt Flow.
    FORMAT_ORIGINS = {"default": "feed", "story": "story", "reel": "reel"}

    @property
    def origin(self) -> str:
        """Feed, Story or Reels: from the Connekt Flow post, else what the platform said."""
        if self.related_post_id:
            return self.FORMAT_ORIGINS.get(self.related_post.format, "")
        origin = (self.extra or {}).get("post_origin") or ""
        if not origin and self.message_type == self.MessageType.COMMENT and self.social_account.platform == "facebook":
            # Comments on a Page reach the inbox only from its feed posts.
            origin = "feed"
        return origin

    def get_origin_display(self) -> str:
        return str(dict(self.ORIGIN_CHOICES).get(self.origin, ""))

    @property
    def post_url(self) -> str:
        """The public link of the post the message hangs off, when the platform gave one."""
        extra = self.extra or {}
        for key in ("post_permalink_url", "permalink"):
            url = str(extra.get(key) or "")
            if url.startswith("https://"):
                return url
        if self.social_account.platform == "youtube" and extra.get("video_id"):
            from urllib.parse import quote

            return f"https://www.youtube.com/watch?v={quote(str(extra['video_id']))}"
        return ""


class InboxReply(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        SENT = "sent", _("Sent")
        FAILED = "failed", _("Failed")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    inbox_message = models.ForeignKey(
        InboxMessage,
        on_delete=models.CASCADE,
        related_name="replies",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="inbox_replies",
    )
    body = models.TextField()
    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.DRAFT,
        db_index=True,
    )
    platform_reply_id = models.CharField(max_length=255, blank=True, default="")
    send_error = models.TextField(blank=True, default="")
    # What a chat reply carries besides its text: ``quote`` (the customer's
    # message it answers: ``message_id``, ``platform_id``, ``sender_name``,
    # ``text``, kept as a snapshot so the bubble needs no lookup) and
    # ``customer_reaction`` (the emoji the customer put on it).
    extra = models.JSONField(default=dict, blank=True, db_default=models.Value({}, models.JSONField()))
    # ``sent_at`` is null until the reply is actually delivered to the platform;
    # a row now exists in ``draft``/``failed`` states before any send happens.
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inbox_reply"
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.get_status_display()} reply by {self.author} ({self.created_at:%Y-%m-%d %H:%M})"

    @property
    def is_erased(self) -> bool:
        """Whether the team deleted this reply from the inbox."""
        return bool((self.extra or {}).get(InboxMessage.ERASED_BY_TEAM))

    def erase_content(self) -> None:
        """Drop the text and what the reply quoted, in memory; the caller saves ``body`` and ``extra``."""
        kept = {key: value for key, value in (self.extra or {}).items() if key not in ("quote", "template")}
        self.body = ""
        self.extra = {**kept, InboxMessage.ERASED_BY_TEAM: True}


class ClearedConversation(models.Model):
    """A conversation the team deleted from the inbox, and up to when.

    The messages are gone from Connekt Flow but not from the platform, whose
    polls and late webhooks would file them again. A message of this
    conversation (``inbox.services.thread_key``: account, kind, person and, for
    comments, post) received at or before ``cleared_at`` is not stored; what the
    person writes afterwards starts the conversation anew.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    social_account = models.ForeignKey(
        "social_accounts.SocialAccount",
        on_delete=models.CASCADE,
        related_name="cleared_conversations",
    )
    message_type = models.CharField(max_length=20)
    sender = models.CharField(max_length=255)
    post = models.CharField(max_length=255, blank=True, default="")
    cleared_at = models.DateTimeField()

    class Meta:
        db_table = "inbox_cleared_conversation"
        constraints = [
            models.UniqueConstraint(
                fields=["social_account", "message_type", "sender", "post"], name="uniq_inbox_cleared_conversation"
            )
        ]

    def __str__(self):
        return f"{self.message_type} with {self.sender}, cleared up to {self.cleared_at:%Y-%m-%d %H:%M}"


class InternalNote(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    inbox_message = models.ForeignKey(
        InboxMessage,
        on_delete=models.CASCADE,
        related_name="internal_notes",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="inbox_notes",
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inbox_internal_note"
        ordering = ["created_at"]

    def __str__(self):
        return f"Note by {self.author} on {self.created_at:%Y-%m-%d %H:%M}"


class SavedReply(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="saved_replies",
    )
    title = models.CharField(max_length=255)
    body = models.TextField(
        help_text="Supports variables: {sender_name}, {account_name}, {post_url}",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_saved_replies",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "inbox_saved_reply"
        ordering = ["title"]

    def __str__(self):
        return self.title

    def render(self, context: dict) -> str:
        """Substitute variables in body with context values."""
        text = self.body
        for key, value in context.items():
            text = text.replace(f"{{{key}}}", str(value))
        return text


class InboxSLAConfig(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.OneToOneField(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="inbox_sla_config",
    )
    target_response_minutes = models.PositiveIntegerField(default=120)
    is_active = models.BooleanField(default=False)
    auto_resolve_on_reply = models.BooleanField(
        default=True,
        help_text="Automatically mark messages as resolved when a reply is sent.",
    )

    class Meta:
        db_table = "inbox_sla_config"

    def __str__(self):
        return f"SLA Config for {self.workspace} ({self.target_response_minutes}min)"
