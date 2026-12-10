import logging
import re
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic import RedirectView
from django.views.static import serve

from apps.accounts.operators import STAFF_AREA_PREFIX
from apps.accounts.views import health_check
from apps.affiliates import views as affiliate_views
from apps.api.api import api as agent_api
from apps.api.api import mcp_short_address
from apps.blog.api import api as blog_api
from apps.common import legal_views, monitoring_views
from apps.oauth_server import views as oauth_views
from apps.oauth_server.metadata import MCP_API_PATH, MCP_PATH

logger = logging.getLogger(__name__)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("health/", health_check, name="health_check"),
    path("health/queues/", monitoring_views.queue_health, name="queue_health"),
    path("client-errors/", monitoring_views.client_error, name="client_error"),
    path("robots.txt", legal_views.robots_txt, name="robots_txt"),
    # Django's own view: POSTs a language code, stores it on the session and
    # redirects back. The language picker in the sidebar posts here.
    path("i18n/", include("django.conf.urls.i18n")),
    # Public legal pages. Required by Meta App Review, which fetches them
    # anonymously, so they must stay outside any auth-gated include. Privacy
    # and terms redirect to the public site; the English addresses stay because
    # platform app settings and sent emails may still point at them.
    path("privacidade/", legal_views.privacy_policy, name="privacy_policy"),
    path("termos/", legal_views.terms_of_service, name="terms_of_service"),
    path("exclusao-de-dados/", legal_views.data_deletion, name="data_deletion"),
    path("privacy/", legal_views.privacy_policy),
    path("terms/", legal_views.terms_of_service),
    path("data-deletion/", legal_views.data_deletion, name="data_deletion_en"),
    path("accounts/", include("apps.accounts.urls")),
    path("accounts/", include("allauth.urls")),
    path("organizations/", include("apps.organizations.urls")),
    # Org-level Agent API key management (Phase 4 UI). Mounted at
    # /organizations/api-keys/ so the page sits alongside General,
    # Workspaces, Team Members in the settings sidebar.
    path("organizations/api-keys/", include("apps.api_keys.urls")),
    path("organizations/billing/", include("apps.billing.account_urls")),
    path("workspaces/", include("apps.workspaces.urls")),
    path("members/", include("apps.members.urls")),
    path("settings/", include("apps.settings_manager.urls")),
    path("social-accounts/", include("apps.social_accounts.urls")),
    path("ads/", include("apps.ads.callback_urls")),
    # A brand address cut down to its first part goes home, which picks the brand.
    path("workspace/", RedirectView.as_view(pattern_name="dashboard")),
    # Content Pipeline (Stream A)
    path("workspace/<uuid:workspace_id>/", include("apps.composer.urls")),
    path("workspace/<uuid:workspace_id>/calendar/", include("apps.calendar.urls")),
    path("workspace/<uuid:workspace_id>/tasks/", include("apps.tasks.urls")),
    path("workspace/<uuid:workspace_id>/radar/", include("apps.radar.urls")),
    path("workspace/<uuid:workspace_id>/ads/", include("apps.ads.urls")),
    path("workspace/<uuid:workspace_id>/contacts/", include("apps.contacts.urls")),
    path("workspace/<uuid:workspace_id>/funnels/", include("apps.funnels.urls")),
    path("workspace/<uuid:workspace_id>/bio/", include("apps.bio.urls")),
    path("workspace/<uuid:workspace_id>/brand-profile/", include("apps.brand_profile.urls")),
    path("workspace/<uuid:workspace_id>/inbox/", include("apps.inbox.urls")),
    path("workspace/<uuid:workspace_id>/automations/", include("apps.automations.urls")),
    path("workspace/<uuid:workspace_id>/analytics/", include("apps.analytics.urls")),
    path("webhooks/", include("apps.inbox.webhook_urls")),
    path("webhooks/", include("apps.common.webhook_urls")),
    path("webhooks/", include("apps.social_accounts.webhook_urls")),
    # Payment gateway callbacks (Asaas). Public by necessity — Asaas
    # calls it anonymously and authenticates with its own header token.
    path("webhooks/", include("apps.billing.webhook_urls")),
    # Agent API (Phase 2) — programmatic access for external AI agents.
    # Authenticated via scoped bearer tokens issued from the Organization
    # → API Keys page. OpenAPI docs at /api/v1/docs. ``agent_api.urls``
    # is Ninja's (patterns, app_namespace, instance_namespace) tuple,
    # which Django's path() handles natively.
    path("api/v1/", agent_api.urls),
    # The blog the public site reads: open, read-only, no key.
    path("api/blog/v1/", blog_api.urls),
    # OAuth 2.1 Authorization Server for the MCP connector flow (native
    # Claude Desktop login). django-oauth-toolkit serves /oauth/authorize/
    # + /oauth/token/ + /oauth/revoke_token/; apps.oauth_server adds DCR
    # (/oauth/register) and the discovery documents below.
    path("oauth/", include("apps.oauth_server.urls")),
    path(
        ".well-known/oauth-authorization-server",
        oauth_views.authorization_server_metadata_view,
        name="oauth-authorization-server-metadata",
    ),
    path(
        ".well-known/oauth-protected-resource",
        oauth_views.protected_resource_metadata_view,
        name="oauth-protected-resource-metadata",
    ),
    # RFC 9728 inserts the well-known segment before the resource's path, so
    # each address of the MCP endpoint has its metadata at its own URL, the
    # one the WWW-Authenticate challenge of that address points clients at.
    path(
        ".well-known/oauth-protected-resource/mcp",
        oauth_views.protected_resource_metadata_view,
        {"mcp_path": MCP_PATH},
        name="oauth-protected-resource-metadata-mcp",
    ),
    path(
        ".well-known/oauth-protected-resource/api/v1/mcp",
        oauth_views.protected_resource_metadata_view,
        {"mcp_path": MCP_API_PATH},
        name="oauth-protected-resource-metadata-mcp-api",
    ),
    # The MCP endpoint at the address people are given. With and without the
    # slash: a redirect is followed as a GET, which ends the MCP handshake.
    re_path(r"^mcp/?$", mcp_short_address, name="mcp"),
    # Approval Workflow (Stream F)
    path("workspace/<uuid:workspace_id>/", include("apps.approvals.urls")),
    # Client Portal Admin (workspace settings)
    path("workspace/<uuid:workspace_id>/settings/clients/", include("apps.client_portal.urls_admin")),
    # Media Library
    path("workspace/<uuid:workspace_id>/media/", include("apps.media_library.urls")),
    # Per-workspace billing: contracting, subscription status, extra disk.
    path("workspace/<uuid:workspace_id>/billing/", include("apps.billing.urls")),
    # The three audiences of the application each have their own group of
    # routes. The team: the whole administrative area under /staff/
    # (config/staff_urls.py), closed to customers and the only part of the
    # application a team account can open.
    path(STAFF_AREA_PREFIX, include("config.staff_urls")),
    # An affiliate: the public link they share and their own panel.
    path("af/<slug:slug>/", affiliate_views.link, name="affiliate_link"),
    path("affiliate/", include("apps.affiliates.urls")),
    # A customer: everything else in this list.
    # Client Portal (Stream F)
    path("portal/", include("apps.client_portal.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("support/", include("apps.support.urls")),
    path("onboarding/", include("apps.onboarding.urls")),
    path("organizations/media/", include("apps.media_library.urls_org")),
    path("", include("apps.accounts.urls_root")),
]

# ---------------------------------------------------------------------------
# Intelligence integration — mounted only when env vars are set.
# Two prefixes, DIFFERENT namespaces:
#   /orgs/<uuid:org_id>/intelligence/*  — org-scoped surfaces under
#                                          namespace ``intelligence`` (playground,
#                                          subscribe, checkout, tools, …)
#   /intelligence/*                     — non-org-scoped under namespace
#                                          ``intelligence_global`` (Stripe success
#                                          URL + user-scoped finalizing)
#
# Both used to share the namespace ``intelligence`` which caused only the
# first include's names to be reachable via ``reverse()`` — activate,
# finalizing, finalizing-status (in the second include) were orphaned and
# any redirect/url-tag to them blew up with NoReverseMatch.
# ---------------------------------------------------------------------------
if settings.INTELLIGENCE_ENABLED:
    from apps.intelligence import urls as intelligence_urls

    urlpatterns += [
        path(
            "orgs/<uuid:org_id>/intelligence/",
            include((intelligence_urls.org_scoped_patterns, "intelligence")),
        ),
        path(
            "intelligence/",
            include((intelligence_urls.user_scoped_patterns, "intelligence_global")),
        ),
    ]

# ---------------------------------------------------------------------------
# User-uploaded media.
#
# Gated on SERVE_MEDIA, not DEBUG: under config.settings.production with
# STORAGE_BACKEND=local the uploads on disk have no other route, so every
# {{ asset.file.url }} 404s *and* the absolute URLs apps/publisher/engine.py
# hands to Instagram, Threads, Facebook, Pinterest and Google Business (which
# fetch media server-side, with no byte-upload fallback) are unfetchable.
#
# django.conf.urls.static.static() can't express this — it returns [] whenever
# DEBUG is False, which is exactly the case that needs the route.
# ---------------------------------------------------------------------------


# Subtrees of MEDIA_ROOT reachable without authentication. An allowlist, not a
# filter: a new upload_to prefix is private-by-default until it is named here,
# rather than silently world-readable the day it is added.
#
# media_library/ (assets, thumbs/, versions/) has to be public — the platforms
# listed above fetch those URLs server-side as anonymous clients. avatars/ and
# workspaces/icons/ are page chrome in templates/base.html, carry nothing
# confidential, and would cost a permission query per page behind a view.
#
# comment_attachments/ is deliberately absent: PostComment has an "internal"
# visibility that apps/client_portal/views.py filters out for portal clients,
# so a public URL there would hand back precisely what that filter withholds.
# apps.approvals.views.comment_attachment serves those behind the workspace
# membership check instead.
PUBLIC_MEDIA_PREFIXES = (
    "media_library/",
    "avatars/",
    "workspaces/icons/",
    # The blog's covers and pictures: the public site shows them to anyone.
    "blog/",
)


def media_urlpatterns():
    """Route the public subtrees of ``MEDIA_ROOT`` when this process serves media itself."""
    media_url = settings.MEDIA_URL
    document_root = settings.MEDIA_ROOT

    if urlsplit(media_url).netloc:
        # MEDIA_URL points at another host (CDN, object storage). There is
        # nothing local to route, and a pattern built from an absolute URL
        # would compile to a regex no request can ever match. The static()
        # helper this replaced short-circuited on netloc for the same reason.
        return []

    prefix = media_url.lstrip("/")
    if not prefix:
        # An empty prefix compiles to ^(?P<path>.*)$ — a catch-all appended
        # after every real route, serving whatever it matches out of the
        # process CWD. With STORAGE_BACKEND=s3, MEDIA_URL is never assigned and
        # Django normalises the empty default to "/", so this guard is what
        # keeps a misconfigured deployment from handing out the repo it runs
        # from (GET /.env, /requirements.txt, ...).
        return []

    if not document_root:
        # Refusing to build the route is right — serve() would resolve every
        # path against the process CWD — but a silent 404 for every upload is
        # exactly the failure this module exists to stop, so say so out loud.
        logger.warning(
            "SERVE_MEDIA is on but MEDIA_ROOT is empty: %s is not routed, so every "
            "upload will 404 and publishing to the platforms that fetch attachment "
            "URLs server-side will fail.",
            media_url,
        )
        return []

    return [
        re_path(
            rf"^{re.escape(prefix)}(?P<path>{re.escape(subtree)}.*)$",
            serve,
            {"document_root": document_root},
        )
        for subtree in PUBLIC_MEDIA_PREFIXES
    ]


if settings.SERVE_MEDIA:
    urlpatterns += media_urlpatterns()

# The brands' link-in-bio pages, while they have no host of their own. With
# one (BIO_PAGE_HOST), apps.bio.host_urls serves them there and this origin,
# where people are signed in, shows no page a customer wrote.
if not settings.BIO_PAGE_HOST:
    urlpatterns += [path("bio/", include("apps.bio.public_urls"))]


# Error handlers. 400/403/404 render templates/{400,403,404}.html through
# Django's own defaults; the 500 needs a view of its own because Django
# renders that template with an empty context and the page shows a reference
# code. Only consulted when DEBUG is off — with DEBUG on, the technical
# pages take over.
handler500 = "apps.common.error_views.server_error"
