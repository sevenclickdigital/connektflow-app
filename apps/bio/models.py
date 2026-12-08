"""A brand's link-in-bio page: its address, its look, its blocks and its visits."""

import uuid

from django.db import models

from apps.common.managers import WorkspaceScopedManager


class BioPage(models.Model):
    """The public page of one brand, served at ``<BIO_PAGE_URL>/<slug>``."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.OneToOneField(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="bio_page",
    )
    # Lower case, unique across every brand: it is the page's public address.
    slug = models.CharField(max_length=30, unique=True)
    is_published = models.BooleanField(default=False)
    # Empty title and picture fall back to the brand's own name and logo.
    title = models.CharField(max_length=80, blank=True, default="")
    headline = models.CharField(max_length=160, blank=True, default="")
    # A file of the brand's gallery; deleted there, the logo shows again.
    avatar = models.ForeignKey(
        "media_library.MediaAsset", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    template = models.CharField(max_length=20, default="classic")
    # Only what the brand changed on top of the template (``themes.THEME_FIELDS``).
    theme = models.JSONField(default=dict, blank=True)
    # How the top of the page is drawn, and whether it is (``themes.clean_header``).
    # Apart from the look, so choosing another template keeps it.
    header = models.JSONField(default=dict, blank=True)
    # How the page presents itself outside: in the browser's tab, to a search engine and where
    # its link is shared (``themes.clean_seo``). Empty values fall back to the page's own.
    seo = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "bio_page"

    def __str__(self):
        return self.slug


class BioBlock(models.Model):
    """One piece of the page, drawn in ``position`` order."""

    class Type(models.TextChoices):
        LINK = "link", "Link"
        SOCIAL = "social", "Social"
        HEADING = "heading", "Heading"
        TEXT = "text", "Text"
        IMAGE = "image", "Image"
        FEATURE = "feature", "Feature"
        GALLERY = "gallery", "Gallery"
        VIDEO = "video", "Video"
        MUSIC = "music", "Music"
        WHATSAPP = "whatsapp", "WhatsApp"
        MAP = "map", "Map"
        PRODUCT = "product", "Product"
        FAQ = "faq", "FAQ"
        COUNTDOWN = "countdown", "Countdown"
        POSTS = "posts", "Posts"
        FORM = "form", "Form"
        DIVIDER = "divider", "Divider"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    page = models.ForeignKey(BioPage, on_delete=models.CASCADE, related_name="blocks")
    type = models.CharField(max_length=20, choices=Type.choices)
    position = models.PositiveIntegerField(default=0)
    is_enabled = models.BooleanField(default=True)
    # Shape per type: ``services.clean_block_settings``.
    settings = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "bio_block"
        ordering = ["position", "created_at"]
        indexes = [models.Index(fields=["page", "position"])]

    def __str__(self):
        return f"{self.type} #{self.position}"


class BioEvent(models.Model):
    """A visit to the page or a click on one of its links."""

    class Type(models.TextChoices):
        VIEW = "view", "View"
        CLICK = "click", "Click"

    page = models.ForeignKey(BioPage, on_delete=models.CASCADE, related_name="events")
    # Kept when the block is deleted, so the page's totals do not shrink.
    block = models.ForeignKey(BioBlock, null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    type = models.CharField(max_length=10, choices=Type.choices)
    # What was clicked: the block's type, or "social:<network>".
    target = models.CharField(max_length=40, blank=True, default="")
    # Address and browser hashed with the day: counts people without storing who they are.
    visitor_hash = models.CharField(max_length=32, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "bio_event"
        indexes = [models.Index(fields=["page", "type", "created_at"])]
