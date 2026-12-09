"""OAuth Authorization Server endpoints for the MCP connector flow.

django-oauth-toolkit supplies /oauth/authorize/ and /oauth/token/. This module
adds the two pieces it does not ship:
  - RFC 7591 Dynamic Client Registration (POST /oauth/register)
  - RFC 8414 / RFC 9728 discovery metadata documents

DCR is intentionally open — any MCP client may register. A registered client
still cannot obtain a token without an Connekt Flow user completing login
and consent, so the exposure is bounded; registration is rate-limited only to
blunt row-spam abuse.
"""

from __future__ import annotations

import json
import logging
import time
from urllib.parse import urlparse

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.decorators import method_decorator
from django.utils.translation import gettext
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods
from oauth2_provider import views as oauth2_views
from oauth2_provider.models import get_application_model

from apps.accounts import impersonation
from apps.onboarding import agent_prompts

from . import services
from .guides import connection_guides
from .metadata import MCP_PATH, authorization_server_metadata, mcp_url, protected_resource_metadata
from .validator import CONSENT_WORKSPACE_ATTR

LOG = logging.getLogger(__name__)

#: Posted by the consent screen that lists the brands, so that a form with no
#: brand ticked is told apart from a form that never offered them.
BRANDS_SHOWN_FIELD = "brands_shown"

_MAX_REDIRECT_URIS = 5
_SUPPORTED_GRANTS = {"authorization_code", "refresh_token"}
# Per-IP cap is the primary defense — one abuser shouldn't be able to block
# legitimate MCP client onboarding. The much-higher server-wide cap stays as
# a backstop against distributed spray that the per-IP limit alone wouldn't
# catch.
_DCR_PER_IP_LIMIT = 10
_DCR_GLOBAL_LIMIT = 1000
_DCR_RATE_WINDOW = 60 * 60  # seconds
_DCR_PER_IP_KEY_PREFIX = "oauth_dcr_ip:"
_DCR_GLOBAL_KEY = "oauth_dcr_registrations_global"


class AuthorizationView(oauth2_views.AuthorizationView):
    """The consent screen, closed to impersonation sessions.

    A grant outlives the browser session that approved it, so one approved
    by an operator inside a customer's account would keep acting as the
    customer after the takeover ended.
    """

    def dispatch(self, request, *args, **kwargs):
        if impersonation.is_impersonating(request):
            raise PermissionDenied("Apps cannot be connected during an impersonation session.")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        """Always ask when the answer goes to a port of the person's computer.

        Elsewhere a person who already approved an app is not asked again. An
        app on the computer cannot be told from any other program there: its
        client id is public and any port is accepted, so a silent approval
        would hand a code to whichever program asked (RFC 8252 section 8.6).
        """
        try:
            loopback = urlparse(request.GET.get("redirect_uri", "")).hostname in LOOPBACK_HOSTS
        except ValueError:
            loopback = False
        if loopback:
            request.GET = request.GET.copy()
            request.GET["approval_prompt"] = "force"
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        """Add ``redirect_host``: where the access will actually go.

        Registration is open and ``client_name`` is whatever the registrant
        typed, so "Claude Desktop" on the screen proves nothing. The host the
        code is sent to is the one fact the person can check.

        Also ``brand_choices``: the person's brands, ticked where their agents
        already work (:class:`~apps.oauth_server.models.AgentAccess`), or the
        brand they have open when they never chose.
        """
        context = super().get_context_data(**kwargs)
        redirect_uri = context.get("redirect_uri")
        form = context.get("form")
        if not redirect_uri and form is not None and "redirect_uri" in form.fields:
            redirect_uri = form["redirect_uri"].value()
        context["redirect_host"] = urlparse(redirect_uri or "").hostname or ""
        context["brand_choices"] = services.brand_choices(self.request.user)
        return context

    def create_authorization_response(self, request, scopes, credentials, allow):
        """Save the brands ticked on the consent screen as the ones the person's agents reach.

        The choice belongs to the person, not to this client: it replaces what
        they had chosen and holds for every app they connected. The grant is
        still bound to one of those brands (``apps.oauth_server.models``),
        which is what decides again if the choice is ever removed.

        A form that does not carry the brand list (one the release replaced
        during a deploy still served) and the automatic re-approval of a
        client that already holds a valid token change no choice: the grant is bound to the brand
        posted, or to the one open now.
        """
        if allow:
            posted = request.POST if request.method == "POST" else {}
            if BRANDS_SHOWN_FIELD in posted:
                # Atomic, so the refusal leaves the person's choice as it was:
                # an empty list saved here would cut off every app they connected.
                with transaction.atomic():
                    if not services.set_agent_brands(request.user, posted.getlist("brands")):
                        raise PermissionDenied(
                            gettext("Choose at least one brand for the app to work on, then authorize again.")
                        )
                chosen = services.agent_memberships(request.user) or []
                open_brand = getattr(request.user, "last_workspace_id", None)
                membership = next((m for m in chosen if m.workspace_id == open_brand), chosen[0])
            else:
                workspace_id = posted.get("workspace") or None
                membership = services.current_membership(request.user, workspace_id=workspace_id)
                if workspace_id and membership is None:
                    raise PermissionDenied(
                        gettext("That brand is no longer available to you. Start the connection again from the app.")
                    )
            if membership is not None:
                credentials[CONSENT_WORKSPACE_ATTR] = membership.workspace_id
        return super().create_authorization_response(request, scopes, credentials, allow)


@login_required
@require_http_methods(["GET", "POST"])
def agent_access(request):
    """The account's "AI agents" page: the brands the person's connected apps may work on.

    One list for every app the person connected (``models.AgentAccess``). It
    offers only the person's own brands, and ``set_agent_brands`` drops any
    other id posted. ``disconnect`` ends every app's access instead.
    """
    if request.method == "POST":
        # What is saved here outlives the session, as a grant does.
        impersonation.refuse_during_takeover(request)
        if request.POST.get("action") == "disconnect":
            services.revoke_user_tokens(request.user)
            messages.success(request, gettext("Every app was disconnected from your account."))
        else:
            kept = services.set_agent_brands(request.user, request.POST.getlist("brands"))
            if kept:
                messages.success(request, gettext("Saved. Your agents now work on the brands you chose."))
            else:
                messages.success(request, gettext("Saved. Your agents no longer reach any brand."))
        return redirect("accounts:agent_access")
    return render(
        request,
        "accounts/agent_access.html",
        {
            "settings_active": "agents",
            "brand_choices": services.brand_choices(request.user),
            "has_chosen": services.agent_memberships(request.user) is not None,
            "has_connected_apps": services.has_connected_apps(request.user),
            "mcp_url": mcp_url(),
            # An agent on the web calls from its own servers: it cannot reach a local address.
            "mcp_url_is_public": mcp_url().startswith("https://"),
            "connection_guides": connection_guides(),
            # Every ready-made request, to be built for any of the person's brands.
            "agent_prompts": agent_prompts.builder(
                agent_prompts.published(),
                [membership.workspace for membership in services.brand_memberships(request.user)],
            ),
        },
    )


def _dcr_error(error: str, description: str, status: int = 400) -> JsonResponse:
    """RFC 7591 section 3.2.2 error response."""
    return JsonResponse(
        {"error": error, "error_description": description},
        status=status,
    )


def _client_ip(request) -> str:
    """Return the client IP used for rate-limiting.

    Uses ``REMOTE_ADDR`` directly. Behind a proxy this is the proxy address —
    accurate per-client attribution would require a vetted ``X-Forwarded-For``
    parsing chain, and we deliberately don't trust an arbitrary forwarded
    header here. The global backstop catches mass spray.
    """
    return request.META.get("REMOTE_ADDR", "unknown") or "unknown"


def _incr_counter(key: str) -> int:
    """Atomic increment with TTL bootstrap."""
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 1, _DCR_RATE_WINDOW)
        return 1


def _dcr_rate_limited(request) -> bool:
    """Best-effort per-IP cap with a server-wide backstop to blunt row-spam.

    Once an IP is over its per-IP cap we short-circuit *before* touching the
    global counter. Otherwise a single abuser would still burn through the
    global budget on every blocked request and would eventually 429 every
    legitimate client — the exact scenario the per-IP design exists to
    prevent.
    """
    per_ip_count = _incr_counter(f"{_DCR_PER_IP_KEY_PREFIX}{_client_ip(request)}")
    if per_ip_count > _DCR_PER_IP_LIMIT:
        return True
    global_count = _incr_counter(_DCR_GLOBAL_KEY)
    return global_count > _DCR_GLOBAL_LIMIT


#: The names of the person's own computer. An app installed there (Claude Code,
#: Cursor) receives the answer of the sign-in on a local port, over ``http``
#: (RFC 8252 section 7.3): nothing leaves the machine, so there is no TLS to ask for.
#: Not ``::1``: a ``form-action`` source cannot name an IPv6 address, so the
#: browser would stop the consent form's redirect to it (``urls.authorize_view``).
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1"})


def _is_allowed_redirect_uri(value) -> bool:
    """Whether a client may register ``value``: ``https`` anywhere, ``http`` only on the loopback."""
    if not isinstance(value, str):
        return False
    try:
        parsed = urlparse(value)
        hostname = parsed.hostname
    except ValueError:
        return False
    if not hostname or parsed.username or parsed.password or parsed.fragment:
        return False
    return parsed.scheme == "https" or (parsed.scheme == "http" and hostname in LOOPBACK_HOSTS)


@method_decorator(csrf_exempt, name="dispatch")
class RegisterView(View):
    """RFC 7591 Dynamic Client Registration.

    Registers a public, authorization-code OAuth client (PKCE — no secret).
    """

    def post(self, request, *args, **kwargs):
        if _dcr_rate_limited(request):
            return _dcr_error(
                "temporarily_unavailable",
                "Registration rate limit reached. Retry later.",
                status=429,
            )

        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return _dcr_error("invalid_client_metadata", "Request body must be JSON.")
        if not isinstance(body, dict):
            return _dcr_error(
                "invalid_client_metadata",
                "Request body must be a JSON object.",
            )

        redirect_uris = body.get("redirect_uris")
        if not isinstance(redirect_uris, list) or not redirect_uris:
            return _dcr_error("invalid_redirect_uri", "redirect_uris is required.")
        if len(redirect_uris) > _MAX_REDIRECT_URIS:
            return _dcr_error("invalid_redirect_uri", "Too many redirect_uris.")
        if not all(_is_allowed_redirect_uri(u) for u in redirect_uris):
            return _dcr_error(
                "invalid_redirect_uri",
                "Each redirect_uri must be an absolute https URL, or an http URL on localhost.",
            )

        grant_types = body.get("grant_types") or ["authorization_code"]
        if not isinstance(grant_types, list) or set(grant_types) - _SUPPORTED_GRANTS:
            return _dcr_error(
                "invalid_client_metadata",
                "Only authorization_code and refresh_token grants are supported.",
            )

        auth_method = body.get("token_endpoint_auth_method", "none")
        if auth_method != "none":
            return _dcr_error(
                "invalid_client_metadata",
                "Only public clients (token_endpoint_auth_method 'none') are supported.",
            )

        client_name = body.get("client_name") or "MCP client"
        if not isinstance(client_name, str):
            return _dcr_error("invalid_client_metadata", "client_name must be a string.")
        client_name = client_name[:255]

        application_model = get_application_model()
        app = application_model.objects.create(
            name=client_name,
            client_type=application_model.CLIENT_PUBLIC,
            authorization_grant_type=application_model.GRANT_AUTHORIZATION_CODE,
            redirect_uris=" ".join(redirect_uris),
            skip_authorization=False,
        )
        LOG.info(
            "OAuth DCR: registered client_id=%s name=%r",
            app.client_id,
            client_name,
        )

        return JsonResponse(
            {
                "client_id": app.client_id,
                "client_id_issued_at": int(time.time()),
                "redirect_uris": redirect_uris,
                "grant_types": sorted(set(grant_types) | {"authorization_code"}),
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "client_name": client_name,
                "scope": "mcp",
            },
            status=201,
        )


@require_GET
def authorization_server_metadata_view(request):
    """RFC 8414 — served at /.well-known/oauth-authorization-server."""
    return JsonResponse(authorization_server_metadata())


@require_GET
def protected_resource_metadata_view(request, mcp_path=MCP_PATH):
    """RFC 9728 — the metadata of the MCP endpoint at ``mcp_path`` (set by the route)."""
    return JsonResponse(protected_resource_metadata(mcp_path))
