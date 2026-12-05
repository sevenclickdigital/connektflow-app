"""OAuth discovery metadata for the Connekt Flow MCP Authorization Server.

An MCP client (e.g. Claude Desktop) discovers the OAuth endpoints by fetching:
  - RFC 8414 authorization-server metadata -> /.well-known/oauth-authorization-server
  - RFC 9728 protected-resource metadata   -> /.well-known/oauth-protected-resource

Studio serves the app, the MCP endpoint and the OAuth Authorization Server
(where users log in) on ONE host, so MCP_PUBLIC_BASE_URL and
MCP_OAUTH_ISSUER_URL are normally the same origin — but they are kept
separate so a split deployment can override either independently.

The MCP endpoint answers at two addresses: :data:`MCP_PATH`, the one people
are given, and :data:`MCP_API_PATH`, where it sits among the API routes. A
client checks that the ``resource`` of the metadata is the address it
connected to, so each address has its own document.
"""

from __future__ import annotations

from django.conf import settings

#: The address people type into an agent.
MCP_PATH = "/mcp"
#: The same endpoint among the API routes.
MCP_API_PATH = "/api/v1/mcp"
MCP_PATHS = (MCP_PATH, MCP_API_PATH)
#: Where RFC 9728 puts the metadata of a resource: this, then the resource's path.
PROTECTED_RESOURCE_WELL_KNOWN = "/.well-known/oauth-protected-resource"


def mcp_url(path: str = MCP_PATH) -> str:
    """The public address of the MCP endpoint at ``path``."""
    return f"{settings.MCP_PUBLIC_BASE_URL}{path}"


def authorization_server_metadata() -> dict:
    """RFC 8414 authorization-server metadata document."""
    issuer = settings.MCP_OAUTH_ISSUER_URL
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/oauth/authorize/",
        "token_endpoint": f"{issuer}/oauth/token/",
        "registration_endpoint": f"{issuer}/oauth/register",
        "revocation_endpoint": f"{issuer}/oauth/revoke_token/",
        "scopes_supported": ["mcp"],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        # RFC 9207: every answer of the sign-in names this issuer. ChatGPT asks
        # for it before it uses its one fixed return address.
        "authorization_response_iss_parameter_supported": True,
        "service_documentation": f"{settings.MCP_PUBLIC_BASE_URL}/api/v1/docs",
    }


def protected_resource_metadata(path: str = MCP_PATH) -> dict:
    """RFC 9728 protected-resource metadata for the MCP endpoint at ``path``."""
    return {
        "resource": mcp_url(path),
        "authorization_servers": [settings.MCP_OAUTH_ISSUER_URL],
        "scopes_supported": ["mcp"],
        "resource_name": "Connekt Flow MCP",
        "resource_documentation": f"{settings.MCP_PUBLIC_BASE_URL}/api/v1/docs",
    }
