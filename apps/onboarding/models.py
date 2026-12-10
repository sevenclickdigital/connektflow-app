import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from apps.common.managers import WorkspaceScopedManager


def _generate_connection_token():
    return secrets.token_urlsafe(32)


class ConnectionLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="connection_links",
    )
    token = models.CharField(
        max_length=255,
        unique=True,
        db_index=True,
        default=_generate_connection_token,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_connection_links",
    )
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = WorkspaceScopedManager()

    class Meta:
        db_table = "onboarding_connection_link"

    def __str__(self):
        return f"ConnectionLink for {self.workspace.name} (expires {self.expires_at})"

    @property
    def is_expired(self):
        return timezone.now() > self.expires_at

    @property
    def is_revoked(self):
        return self.revoked_at is not None

    @property
    def is_active(self):
        return not self.is_expired and not self.is_revoked


class ConnectionLinkUsage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    connection_link = models.ForeignKey(
        ConnectionLink,
        on_delete=models.CASCADE,
        related_name="usages",
    )
    social_account = models.ForeignKey(
        "social_accounts.SocialAccount",
        on_delete=models.CASCADE,
        related_name="connection_link_usages",
    )
    connected_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "onboarding_connection_link_usage"
        unique_together = [("connection_link", "social_account")]

    def __str__(self):
        return f"{self.social_account} via {self.connection_link}"


class OnboardingChecklist(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="onboarding_checklists",
    )
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.CASCADE,
        related_name="onboarding_checklists",
    )
    is_dismissed = models.BooleanField(default=False)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "onboarding_checklist"
        unique_together = [("user", "workspace")]

    def __str__(self):
        status = "dismissed" if self.is_dismissed else "active"
        return f"Checklist for {self.user} in {self.workspace} ({status})"


class PageHelpVideo(models.Model):
    """A page's tutorial: the YouTube video behind its banner's "See how it
    works" button, and a text that goes with it in the help centre.

    Product-wide, not per workspace: the operator sets them per page in the
    administrative area (onboarding.staff_views) and every brand sees them.
    A page without a row, or with an empty ``video_url``, has no video, and
    its banner shows no button. The help centre (apps.support) lists every
    page with a video or a text as a tutorial.
    """

    class Page(models.TextChoices):
        DASHBOARD = "dashboard", pgettext_lazy("menu", "Dashboard")
        CALENDAR = "calendar", _("Calendar")
        TASKS = "tasks", _("Task board")
        IDEAS = "ideas", _("Ideas")
        TEMPLATES = "templates", _("Templates")
        DATES = "dates", _("Special dates")
        INBOX = "inbox", pgettext_lazy("menu", "Inbox")
        AUTOMATIONS = "automations", pgettext_lazy("menu", "Automation")
        AUTOMATION_ACTIVITY = "automation_activity", pgettext_lazy("tab", "Automations' activity")
        CONTACTS = "contacts", pgettext_lazy("menu", "Contacts")
        ANALYTICS = "analytics", _("Reports")
        ADS = "ads", _("Ads")
        ACCOUNTS = "accounts", _("Social Accounts")
        BRAND_PROFILE = "brand_profile", pgettext_lazy("menu", "Brand profile")
        MEDIA = "media", _("Gallery")
        BIO = "bio", _("Link in bio")
        RADAR = "radar", _("Radar")
        SHOPEE = "shopee", _("Shopee Affiliates")
        INSTAGRAM_RESEARCH = "instagram_research", _("Instagram research")

    page = models.CharField(max_length=20, choices=Page.choices, unique=True)
    video_url = models.URLField(max_length=300, blank=True)
    # Markdown, shown under the video in the help centre (apps.common.rich_text).
    tutorial_markdown = models.TextField(blank=True, default="", db_default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "onboarding_page_help_video"

    def __str__(self):
        return f"{self.page}: {self.video_url}"


class AgentPrompt(models.Model):
    """A ready-made request a customer copies and hands to their AI agent
    (the one connected through the MCP server), e.g. "ideas for next week".

    Product-wide, written by the operator in the administrative area
    (onboarding.staff_views) and shown to every brand: behind "Ask the agent"
    on the banner of each of its ``pages``, and all together on the account's
    "AI agents" page. A request without a page shows only there.

    ``body`` is the text the customer copies, with blanks they fill in before
    copying; the syntax of the blanks is in ``agent_prompts``.
    """

    # Values of PageHelpVideo.Page: the pages whose banner offers the request.
    pages = models.JSONField(default=list, blank=True)
    # The heading it is listed under ("Planning", "Arts", "Copy"); free text.
    category = models.CharField(max_length=60)
    title = models.CharField(max_length=120)
    description = models.CharField(max_length=200, blank=True, default="", db_default="")
    body = models.TextField()
    position = models.PositiveIntegerField(default=0, db_default=0)
    is_published = models.BooleanField(default=True, db_default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "onboarding_agent_prompt"
        ordering = ["position", "id"]

    def __str__(self):
        return self.title

    @property
    def page_labels(self) -> list:
        """The names of its pages, in the order of the pages' menu."""
        return [label for value, label in PageHelpVideo.Page.choices if value in self.pages]
