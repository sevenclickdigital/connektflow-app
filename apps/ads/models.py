import uuid
from datetime import timedelta

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.common.encryption import EncryptedTextField
from apps.common.managers import WorkspaceScopedModel

# How long before the token's expiry the screens start asking to sign in again.
TOKEN_WARNING_DAYS = 7


class AdsConnection(WorkspaceScopedModel):
    """A workspace's link to one ad account of one ad platform (Meta or Pinterest).

    A workspace has at most one per platform. The Meta one also keeps the Pixel
    and the Page its ads use; those fields stay blank for Pinterest.

    Kept apart from ``SocialAccount`` on purpose: a social account is a publish
    target that the composer, publisher, inbox and analytics all iterate, and an
    ad account is none of those. Its campaigns and their numbers are copied to
    ``AdsCampaign`` every hour (``campaign_store``), so the screens read the
    database; the account's own totals for the same periods are kept here, in
    ``overview_numbers``.

    Meta's token is the user's long-lived token (about 60 days). It has no
    refresh: when it lapses the connection turns ``error`` and the person signs
    in again. Pinterest's lasts 30 days and is renewed with ``refresh_token``.
    """

    class Platform(models.TextChoices):
        META = "meta", "Meta Ads"
        PINTEREST = "pinterest", "Pinterest Ads"

    class Status(models.TextChoices):
        PENDING = "pending", _("Choosing the ad account")
        CONNECTED = "connected", _("Connected")
        ERROR = "error", _("Needs attention")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    platform = models.CharField(
        max_length=20, choices=Platform.choices, default=Platform.META, db_default=Platform.META
    )
    access_token = EncryptedTextField()
    refresh_token = EncryptedTextField(null=True, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    # What the platform granted at sign-in, as it answered (Pinterest: "ads:read,pins:write,…").
    # A connection made before a scope was asked for lacks it until it signs in again.
    scopes = models.CharField(max_length=500, blank=True, default="", db_default="")
    # The user who signed in (on Facebook or Pinterest), shown so the team knows whose access it is.
    meta_user_id = models.CharField(max_length=64, blank=True, default="")
    meta_user_name = models.CharField(max_length=255, blank=True, default="")
    # Meta: "act_<number>", as every Marketing API edge takes it. Pinterest: the number.
    ad_account_id = models.CharField(max_length=64, blank=True, default="")
    ad_account_name = models.CharField(max_length=255, blank=True, default="")
    currency = models.CharField(max_length=3, blank=True, default="")
    account_timezone = models.CharField(max_length=64, blank=True, default="")
    pixel_id = models.CharField(max_length=64, blank=True, default="")
    pixel_name = models.CharField(max_length=255, blank=True, default="")
    # The Facebook Page ads are published as.
    page_id = models.CharField(max_length=64, blank=True, default="")
    page_name = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    last_error = models.TextField(blank=True, default="")
    connected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ads_connections",
    )
    # The ad account's totals and daily series for each preset period, as
    # campaign_store.sync last read them, with the ad account they belong to.
    overview_numbers = models.JSONField(null=True, blank=True, encoder=DjangoJSONEncoder)
    campaigns_synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ads_connection"
        constraints = [
            models.UniqueConstraint(fields=["workspace", "platform"], name="ads_one_connection_per_platform"),
        ]

    def __str__(self):
        return f"{self.get_platform_display()} ({self.ad_account_name or self.ad_account_id or 'pending'})"

    @property
    def is_ready(self) -> bool:
        """An ad account is chosen and the token was last seen working."""
        return self.status == self.Status.CONNECTED and bool(self.ad_account_id)

    def has_scope(self, scope: str) -> bool:
        """Whether the sign-in granted ``scope``; the list is kept as the platform wrote it."""
        return scope in {part.strip() for part in self.scopes.replace(",", " ").split()}

    @property
    def token_expired(self) -> bool:
        return bool(self.token_expires_at and self.token_expires_at <= timezone.now())

    @property
    def token_expiring_soon(self) -> bool:
        """Within a week of the date Meta gave, while it still works: time to sign in again."""
        if not self.token_expires_at or self.token_expired:
            return False
        return self.token_expires_at - timezone.now() <= timedelta(days=TOKEN_WARNING_DAYS)


class AdsCampaign(WorkspaceScopedModel):
    """One campaign of a connection's ad account, Meta or Pinterest, as last synced.

    ``data`` is the campaign as the platform answered it, so each platform's own
    reader turns it into the ``Campaign`` the screens show (labels are translated
    on reading). ``numbers`` holds its insights for each preset period,
    ``{"30": {"current": {...}, "previous": {...} | null}}``, and under
    ``"daily"`` its spend, impressions and clicks per day of the longest one.
    Written only by ``campaign_store``.
    """

    connection = models.ForeignKey(AdsConnection, on_delete=models.CASCADE, related_name="campaigns")
    campaign_id = models.CharField(max_length=64)
    name = models.CharField(max_length=255, blank=True, default="")
    data = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    numbers = models.JSONField(default=dict, encoder=DjangoJSONEncoder)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ads_campaign"
        constraints = [
            models.UniqueConstraint(fields=["connection", "campaign_id"], name="ads_one_row_per_campaign"),
        ]

    def __str__(self):
        return self.name or self.campaign_id
