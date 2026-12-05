"""URL routes for the OAuth Authorization Server (MCP connector flow).

``app_name`` is "oauth2_provider" so any internal ``reverse()`` performed by
django-oauth-toolkit resolves against these routes. Only the routes the MCP
flow needs are exposed — DOT's application-management UI is left unmounted.
"""

from csp.decorators import csp_update
from django.urls import path
from oauth2_provider import views as oauth2_views

from . import views

app_name = "oauth2_provider"

# The consent form POSTs to /oauth/authorize/ ('self'), then 302-redirects to the
# client's redirect_uri: the agent's own site (Claude: claude.ai|claude.com/api/mcp/auth_callback)
# or, for an app installed on the person's computer, a local port of that computer.
# Chromium enforces form-action across the whole redirect chain, so the redirect
# target must be allowlisted on the consent page or the flow dies silently there.
# csp_update appends to the global CSP_FORM_ACTION, scoping the relaxation here only.
#: Where the consent screen may send the browser back: the sites of the agents
#: that sign in from the web, and a local port for the ones on the person's computer.
CONSENT_RETURN_SOURCES = (
    "https://claude.ai",
    "https://claude.com",
    "https://chatgpt.com",
    "https://antigravity.google",
    "https://antigravity.google.com",
    "http://localhost:*",
    "http://127.0.0.1:*",
)
authorize_view = csp_update(FORM_ACTION=" ".join(CONSENT_RETURN_SOURCES))(views.AuthorizationView.as_view())

urlpatterns = [
    path("authorize/", authorize_view, name="authorize"),
    path("token/", oauth2_views.TokenView.as_view(), name="token"),
    path("revoke_token/", oauth2_views.RevokeTokenView.as_view(), name="revoke-token"),
    path("register", views.RegisterView.as_view(), name="register"),
]
