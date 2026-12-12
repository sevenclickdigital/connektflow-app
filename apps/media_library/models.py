"""Media Library models (F-6.1) - media asset storage and management."""

import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from .managers import MediaAssetManager

UNSPLASH_SITE = "https://unsplash.com/"
# Unsplash's guidelines ask every link back to them to carry the app name as utm_source.
UNSPLASH_REFERRAL_QUERY = "utm_source=connekt_flow&utm_medium=referral"


def unsplash_referral_url(url: str) -> str:
    """``url`` with Unsplash's referral parameters, or "" when it isn't an unsplash.com page."""
    if not url.startswith(UNSPLASH_SITE):
        return ""
    return f"{url}{'&' if '?' in url else '?'}{UNSPLASH_REFERRAL_QUERY}"


class MediaFolder(models.Model):
    """Folder for organizing media assets. Max 3 levels of nesting."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.CASCADE,
        related_name="media_folders",
    )
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="media_folders",
        null=True,
        blank=True,
    )
    parent_folder = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="subfolders",
    )
    name = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "media_library_folder"
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "parent_folder", "name"],
                name="unique_folder_name_per_parent",
            ),
        ]
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.parent_folder:
            depth = 1
            current = self.parent_folder
            while current.parent_folder:
                depth += 1
                current = current.parent_folder
                if depth >= 3:
                    raise ValidationError("Folders cannot be nested more than 3 levels deep.")

    @property
    def depth(self):
        d = 0
        current = self.parent_folder
        while current:
            d += 1
            current = current.parent_folder
        return d


class MediaAsset(models.Model):
    """A media file (image, video, GIF) uploaded to a workspace's media library.

    Stores the original file plus processed variants for different platforms.
    When workspace is null, the asset belongs to the shared org-wide library.
    """

    class MediaType(models.TextChoices):
        IMAGE = "image", _("Image")
        VIDEO = "video", _("Video")
        GIF = "gif", "GIF"
        DOCUMENT = "document", _("Document")
        AUDIO = "audio", _("Audio")

    class ProcessingStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.CASCADE,
        related_name="media_assets",
        null=True,
        blank=True,
    )
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="media_assets",
        null=True,
        blank=True,
    )
    folder = models.ForeignKey(
        MediaFolder,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assets",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_media",
    )

    # File info
    file = models.FileField(upload_to="media_library/%Y/%m/")
    filename = models.CharField(max_length=255)
    media_type = models.CharField(max_length=20, choices=MediaType.choices)
    mime_type = models.CharField(max_length=100, blank=True, default="")
    file_size = models.PositiveBigIntegerField(default=0, help_text="File size in bytes.")

    # Image/video dimensions
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    duration = models.FloatField(default=0, help_text="Video duration in seconds.")

    # Thumbnail for videos and large images
    thumbnail = models.ImageField(upload_to="media_library/thumbs/%Y/%m/", blank=True)

    # Metadata
    alt_text = models.TextField(blank=True, default="")
    title = models.CharField(max_length=255, blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    is_starred = models.BooleanField(default=False)

    # Attribution for stock media
    source = models.CharField(max_length=50, blank=True, default="", help_text="e.g., 'upload', 'unsplash', 'pexels'")
    source_url = models.URLField(blank=True, default="")
    attribution = models.TextField(blank=True, default="")
    # Who made a stock photo and their profile page, for the credit the stock
    # site requires ("Photo by <author> on Unsplash", both linked).
    author_name = models.CharField(max_length=255, blank=True, default="", db_default="")
    author_url = models.URLField(blank=True, default="", db_default="")

    # Processing
    processing_status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.COMPLETED,
    )
    # Why a FAILED asset failed, as a code ``services.processing_error_message``
    # turns into the sentence shown; "" when nothing recorded one.
    processing_error = models.CharField(max_length=40, blank=True, default="", db_default="")
    # How far a background job on the file has got, 0-100, while it is
    # ``processing``; the video trim reports it (``tasks.trim_video_copy``).
    processing_progress = models.PositiveSmallIntegerField(default=0, db_default=0)
    processed_variants = models.JSONField(
        default=dict,
        blank=True,
        help_text="Dict of platform-specific processed versions: {'instagram': {'file': 'path', 'width': 1080}}",
    )

    # Version tracking
    current_version = models.ForeignKey(
        "MediaAssetVersion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    # The asset this one was cut from by the composer's crop. A post format
    # that publishes its own crop (PlatformPost.platform_specific_media) uses it
    # in place of the attachment holding this source.
    derived_from = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="derivatives",
    )
    # The first file of this one's versions: every crop or edit is a copy that
    # points at it, and the original itself is never changed. Null on an
    # original. The library shows one card per original and its versions in
    # the detail view (``version_group_ids``).
    original = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="versions_of",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MediaAssetManager()

    class Meta:
        db_table = "media_library_media_asset"
        indexes = [
            models.Index(fields=["organization", "workspace", "media_type", "created_at"]),
            models.Index(fields=["organization", "workspace", "is_starred"]),
            models.Index(fields=["folder"]),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return self.filename

    @property
    def is_image(self):
        return self.media_type == self.MediaType.IMAGE

    @property
    def is_video(self):
        return self.media_type == self.MediaType.VIDEO

    @property
    def is_shared(self):
        return self.workspace_id is None

    @property
    def original_id_or_self(self):
        """The id of the original this asset's versions hang from (its own when it is the original)."""
        return self.original_id or self.pk

    @property
    def aspect_ratio(self):
        if self.width and self.height:
            return round(self.width / self.height, 2)
        return None

    @property
    def file_extension(self):
        if "." in self.filename:
            return self.filename.rsplit(".", 1)[-1].lower()
        return ""

    @property
    def file_size_display(self):
        """Human-readable file size."""
        size = self.file_size
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"

    # Aliases for template compatibility
    @property
    def original_filename(self):
        return self.filename

    @property
    def file_type(self):
        return self.media_type

    @property
    def human_file_size(self):
        return self.file_size_display

    @property
    def file_size_bytes(self):
        return self.file_size

    @property
    def duration_seconds(self):
        return self.duration if self.duration else None

    @property
    def duration_display(self):
        """Video length as ``m:ss`` (``h:mm:ss`` from an hour), or "" without one."""
        if not self.duration:
            return ""
        minutes, seconds = divmod(round(self.duration), 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"

    @property
    def unsplash_credit(self):
        """Links for the Unsplash credit line, or None for an asset that didn't come from Unsplash."""
        if self.source != "unsplash" or not self.author_name:
            return None
        return {
            "author": self.author_name,
            "author_link": unsplash_referral_url(self.author_url),
            "unsplash_link": unsplash_referral_url(UNSPLASH_SITE),
        }


class MediaAssetVersion(models.Model):
    """Version history for edited media assets. Each edit creates a new version."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    media_asset = models.ForeignKey(
        MediaAsset,
        on_delete=models.CASCADE,
        related_name="versions",
    )
    version_number = models.PositiveIntegerField()
    file = models.FileField(upload_to="media_library/versions/%Y/%m/")
    thumbnail = models.ImageField(upload_to="media_library/thumbs/%Y/%m/", blank=True, default="")
    change_description = models.CharField(max_length=500, blank=True, default="")
    file_size = models.PositiveBigIntegerField(default=0)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    duration = models.FloatField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="media_versions",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "media_library_asset_version"
        unique_together = [("media_asset", "version_number")]
        ordering = ["-version_number"]

    def __str__(self):
        return f"{self.media_asset.filename} v{self.version_number}"

    @property
    def file_size_bytes(self):
        return self.file_size

    @property
    def duration_seconds(self):
        return self.duration


class PendingUpload(models.Model):
    """An upload whose bytes travel outside the call that asked for it, awaiting finalization.

    Created by the MCP ``request_media_upload`` tool and consumed by
    ``finalize_media_upload``. The bytes go to ``storage_key`` straight into the
    bucket through a presigned POST, or through the app's own upload address
    (``services.upload_ticket``) when the storage has no presigned POST. The row
    binds the server-chosen key to one workspace + user so a finalize call can't
    register an arbitrary or cross-tenant object, and it carries the idempotency
    state (``finalized_at`` + ``media_asset``) that a rowless OAuth caller can't
    get from the REST ``IdempotencyRecord`` path.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(
        "organizations.Organization",
        on_delete=models.CASCADE,
        related_name="pending_uploads",
    )
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="pending_uploads",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pending_uploads",
    )
    # The exact key we presigned. Unique so a key is issued — and finalized — once.
    storage_key = models.CharField(max_length=1024, unique=True)
    declared_content_type = models.CharField(max_length=100, blank=True, default="")
    declared_filename = models.CharField(max_length=255)
    # Edge size cap baked into the presigned POST; NOT trusted for the asset —
    # finalize re-derives the real size from the stored object.
    max_bytes = models.PositiveBigIntegerField()
    # What the user approved for the file besides its bytes, saved with the asset
    # at finalize: title, alt_text, tags, folder_id. Null on a row that has none.
    details = models.JSONField(null=True, blank=True)
    expires_at = models.DateTimeField()
    finalized_at = models.DateTimeField(null=True, blank=True)
    media_asset = models.ForeignKey(
        MediaAsset,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "media_library_pending_upload"
        indexes = [
            models.Index(fields=["expires_at", "finalized_at"]),
        ]

    def __str__(self):
        return f"PendingUpload {self.id} -> {self.storage_key}"
