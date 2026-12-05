"""Tests for the OAuth Authorization Server backing the MCP connector flow.

Covers Dynamic Client Registration (RFC 7591), the RFC 8414 / RFC 9728
discovery documents, and the S256-only PKCE enforcement.
"""

from __future__ import annotations

import json

import pytest
from django.test import Client

REGISTER_URL = "/oauth/register"
AS_META_URL = "/.well-known/oauth-authorization-server"
PR_META_URL = "/.well-known/oauth-protected-resource"
PR_META_MCP_URL = "/.well-known/oauth-protected-resource/mcp"
PR_META_MCP_API_URL = "/.well-known/oauth-protected-resource/api/v1/mcp"
CLAUDE_REDIRECT = "https://claude.ai/api/mcp/auth_callback"


@pytest.fixture(autouse=True)
def _clear_dcr_rate_limit():
    """DCR counters live in the shared cache keyed on 127.0.0.1 — reset them."""
    from django.core.cache import cache

    keys = ("oauth_dcr_ip:127.0.0.1", "oauth_dcr_registrations_global")
    for k in keys:
        cache.delete(k)
    yield
    for k in keys:
        cache.delete(k)


def _register(client: Client, body: dict):
    return client.post(REGISTER_URL, data=json.dumps(body), content_type="application/json")


@pytest.mark.django_db
class TestDynamicClientRegistration:
    def test_register_public_client(self):
        r = _register(
            Client(),
            {"client_name": "Claude", "redirect_uris": [CLAUDE_REDIRECT], "token_endpoint_auth_method": "none"},
        )
        assert r.status_code == 201
        data = r.json()
        assert data["client_id"]
        assert data["token_endpoint_auth_method"] == "none"
        assert data["redirect_uris"] == [CLAUDE_REDIRECT]
        assert data["scope"] == "mcp"

        from oauth2_provider.models import get_application_model

        app = get_application_model().objects.get(client_id=data["client_id"])
        assert app.client_type == app.CLIENT_PUBLIC
        assert app.authorization_grant_type == app.GRANT_AUTHORIZATION_CODE

    def test_rejects_http_redirect(self):
        r = _register(Client(), {"redirect_uris": ["http://evil.example.com/cb"]})
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_redirect_uri"

    @pytest.mark.parametrize("uri", ["http://localhost:53124/callback", "http://127.0.0.1:8123/cb"])
    def test_accepts_http_on_the_persons_own_computer(self, uri):
        """An installed app (Claude Code, Cursor) receives the answer on a local port."""
        assert _register(Client(), {"redirect_uris": [uri]}).status_code == 201

    @pytest.mark.parametrize(
        "uri",
        [
            "http://localhost.evil.example.com/cb",
            "http://evil.example.com/localhost",
            "http://user:pw@localhost:9000/cb",
            "http://10.0.0.5:9000/cb",
            "http://[::1]:9000/cb",
            "ftp://localhost/cb",
            "https://claude.ai/cb#fragment",
        ],
    )
    def test_rejects_http_anywhere_else(self, uri):
        r = _register(Client(), {"redirect_uris": [uri]})
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_redirect_uri"

    def test_rejects_missing_redirect(self):
        r = _register(Client(), {"client_name": "x"})
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_redirect_uri"

    def test_rejects_confidential_client(self):
        r = _register(
            Client(),
            {"redirect_uris": [CLAUDE_REDIRECT], "token_endpoint_auth_method": "client_secret_basic"},
        )
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_client_metadata"

    def test_rejects_non_json_body(self):
        r = Client().post(REGISTER_URL, data="not json", content_type="application/json")
        assert r.status_code == 400
        assert r.json()["error"] == "invalid_client_metadata"

    def test_rate_limited_after_per_ip_cap(self):
        c = Client()
        for _ in range(10):  # per-IP cap is 10 → first 10 succeed
            assert _register(c, {"redirect_uris": [CLAUDE_REDIRECT]}).status_code == 201
        r = _register(c, {"redirect_uris": [CLAUDE_REDIRECT]})  # 11th is blocked
        assert r.status_code == 429
        assert r.json()["error"] == "temporarily_unavailable"


@pytest.mark.django_db
class TestDiscoveryMetadata:
    def test_authorization_server_metadata(self):
        data = Client().get(AS_META_URL).json()
        assert data["issuer"]
        assert data["authorization_endpoint"].endswith("/oauth/authorize/")
        assert data["token_endpoint"].endswith("/oauth/token/")
        assert data["registration_endpoint"].endswith("/oauth/register")
        assert data["revocation_endpoint"].endswith("/oauth/revoke_token/")
        assert data["code_challenge_methods_supported"] == ["S256"]
        assert data["token_endpoint_auth_methods_supported"] == ["none"]
        assert data["scopes_supported"] == ["mcp"]

    def test_protected_resource_metadata(self):
        data = Client().get(PR_META_URL).json()
        assert data["resource"].endswith("/mcp") and "/api/" not in data["resource"]
        assert data["scopes_supported"] == ["mcp"]
        assert data["authorization_servers"]

    def test_protected_resource_metadata_path_scoped(self):
        # RFC 9728 path-scoped variant — what the WWW-Authenticate header points at.
        # Each address of the endpoint names itself, or the client refuses it.
        short = Client().get(PR_META_MCP_URL).json()["resource"]
        assert short.endswith("/mcp") and "/api/" not in short
        assert Client().get(PR_META_MCP_API_URL).json()["resource"].endswith("/api/v1/mcp")


class _FakeOAuthRequest:
    """Minimal oauthlib-style request for the validator unit tests.

    Unset attributes read as ``None`` so oauthlib's error constructor — which
    copies ``redirect_uri`` / ``state`` / etc. off the request — doesn't trip.
    """

    def __init__(self, *, code_challenge_method):
        self.code_challenge = "abc123"
        self.code_challenge_method = code_challenge_method

    def __getattr__(self, name):
        return None


class TestS256PkceEnforcement:
    def test_plain_method_rejected(self):
        from oauthlib.oauth2.rfc6749 import errors as oauthlib_errors

        from apps.oauth_server.validator import S256OnlyOAuth2Validator

        with pytest.raises(oauthlib_errors.InvalidRequestError):
            S256OnlyOAuth2Validator().is_pkce_required(
                "client-id",
                _FakeOAuthRequest(code_challenge_method="plain"),
            )

    def test_s256_method_allowed(self):
        from apps.oauth_server.validator import S256OnlyOAuth2Validator

        # Does not raise; defers to the parent's PKCE_REQUIRED decision.
        assert S256OnlyOAuth2Validator().is_pkce_required(
            "client-id",
            _FakeOAuthRequest(code_challenge_method="S256"),
        ) in (True, False)


# ---------------------------------------------------------------------------
# Grant lifetime: a grant ends with the password it was made under, and none
# is made from an impersonation session.
# ---------------------------------------------------------------------------

MCP_URL = "/api/v1/mcp/"
OLD_PASSWORD = "old-password-123"
NEW_PASSWORD = "new-password-456"


class _SecureClient(Client):
    """The OAuth endpoints and the MCP transport are HTTPS-only."""

    def generic(self, method, path, *args, **kwargs):
        kwargs["secure"] = True
        return super().generic(method, path, *args, **kwargs)


def _account(email):
    """A user who owns a workspace, which the MCP bearer check requires."""
    from django.utils import timezone

    from apps.accounts.models import User
    from apps.members.models import WorkspaceMembership
    from apps.workspaces.models import Workspace

    user = User.objects.create_user(email=email, password=OLD_PASSWORD, tos_accepted_at=timezone.now())
    workspace = Workspace.objects.create(name="Grant WS", organization=user.org_memberships.first().organization)
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    user.last_workspace_id = workspace.id
    user.save(update_fields=["last_workspace_id"])
    return user


def _authorize_params(browser, redirect=CLAUDE_REDIRECT):
    """Register a client and build its authorize request. Returns (params, verifier)."""
    import base64
    import hashlib
    import secrets

    registered = _register(browser, {"client_name": "Helper", "redirect_uris": [redirect]})
    assert registered.status_code == 201
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    params = {
        "response_type": "code",
        "client_id": registered.json()["client_id"],
        "redirect_uri": redirect,
        "scope": "mcp",
        "state": "s1",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return params, verifier


def _mint_grant(browser, redirect=CLAUDE_REDIRECT):
    """Consent and code exchange from a logged-in browser. Returns (client_id, access, refresh)."""
    from urllib.parse import parse_qs, urlparse

    params, verifier = _authorize_params(browser, redirect)
    consent = browser.post("/oauth/authorize/", {**params, "allow": "Authorize"})
    assert consent.status_code == 302
    code = parse_qs(urlparse(consent["Location"]).query)["code"][0]
    token = _SecureClient().post(
        "/oauth/token/",
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect,
            "client_id": params["client_id"],
            "code_verifier": verifier,
        },
    )
    assert token.status_code == 200
    return params["client_id"], token.json()["access_token"], token.json()["refresh_token"]


def _bearer_status(access_token):
    return (
        _SecureClient(HTTP_AUTHORIZATION=f"Bearer {access_token}")
        .post(MCP_URL, data=json.dumps({"jsonrpc": "2.0", "method": "ping", "id": 1}), content_type="application/json")
        .status_code
    )


def _refresh_status(client_id, refresh_token):
    return (
        _SecureClient()
        .post("/oauth/token/", {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id})
        .status_code
    )


def _logged_in(user):
    browser = _SecureClient()
    browser.force_login(user)
    return browser


@pytest.fixture
def _clear_auth_rate_limit():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
class TestGrantEndsWithThePassword:
    def test_password_change_revokes_the_grant(self):
        owner = _account("grant-owner@example.com")
        bystander = _account("grant-bystander@example.com")
        client_id, access, refresh = _mint_grant(_logged_in(owner))
        other_client_id, other_access, other_refresh = _mint_grant(_logged_in(bystander))
        assert _bearer_status(access) == 200

        response = _logged_in(owner).post(
            "/accounts/settings/",
            {
                "action": "update_password",
                "current_password": OLD_PASSWORD,
                "password": NEW_PASSWORD,
                "password_confirm": NEW_PASSWORD,
            },
        )

        assert response.status_code == 302
        owner.refresh_from_db()
        assert owner.check_password(NEW_PASSWORD)
        assert _bearer_status(access) == 401
        assert _refresh_status(client_id, refresh) == 400
        # Another account's grant is not touched.
        assert _bearer_status(other_access) == 200
        assert _refresh_status(other_client_id, other_refresh) == 200

    def test_rejected_password_change_keeps_the_grant(self):
        owner = _account("grant-owner@example.com")
        client_id, access, refresh = _mint_grant(_logged_in(owner))

        _logged_in(owner).post(
            "/accounts/settings/",
            {
                "action": "update_password",
                "current_password": "not-the-password",
                "password": NEW_PASSWORD,
                "password_confirm": NEW_PASSWORD,
            },
        )

        owner.refresh_from_db()
        assert owner.check_password(OLD_PASSWORD)
        assert _bearer_status(access) == 200
        assert _refresh_status(client_id, refresh) == 200

    def test_password_reset_by_email_revokes_the_grant(self):
        import re
        from urllib.parse import urlparse

        from django.core import mail

        owner = _account("grant-owner@example.com")
        client_id, access, refresh = _mint_grant(_logged_in(owner))

        anonymous = _SecureClient()
        anonymous.post("/accounts/password/reset/", {"email": owner.email})
        link = re.search(r"https?://[^\s]+/accounts/password/reset/key/[^\s/]+/", mail.outbox[-1].body).group(0)
        page = anonymous.get(urlparse(link).path)
        form_path = page["Location"] if page.status_code == 302 else urlparse(link).path
        anonymous.post(form_path, {"password1": NEW_PASSWORD, "password2": NEW_PASSWORD})

        owner.refresh_from_db()
        assert owner.check_password(NEW_PASSWORD)
        assert _bearer_status(access) == 401
        assert _refresh_status(client_id, refresh) == 400


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
class TestNoGrantFromAnImpersonationSession:
    def test_consent_is_refused_while_impersonating(self):
        from django.utils import timezone
        from oauth2_provider.models import get_access_token_model, get_grant_model

        from apps.accounts.models import User

        customer = _account("grant-customer@example.com")
        operator = User.objects.create_user(
            email="grant-operator@example.com", password=OLD_PASSWORD, is_staff=True, tos_accepted_at=timezone.now()
        )
        browser = _logged_in(operator)
        assert browser.post(f"/accounts/impersonate/{customer.pk}/").status_code == 302
        params, _verifier = _authorize_params(browser)

        assert browser.get("/oauth/authorize/", params).status_code == 403
        assert browser.post("/oauth/authorize/", {**params, "allow": "Authorize"}).status_code == 403
        assert not get_grant_model().objects.filter(user=customer).exists()
        assert not get_access_token_model().objects.filter(user=customer).exists()

    def test_the_account_owner_still_reaches_the_consent_screen(self):
        browser = _logged_in(_account("grant-owner@example.com"))
        params, _verifier = _authorize_params(browser)

        assert browser.get("/oauth/authorize/", params).status_code == 200


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
def test_the_consent_screen_names_where_the_access_goes():
    """Any registrant can call itself "Claude Desktop"; the redirect host is what the person can check."""
    from urllib.parse import urlparse

    browser = _logged_in(_account("grant-host@example.com"))
    params, _verifier = _authorize_params(browser)

    page = browser.get("/oauth/authorize/", params)

    assert f"<strong>{urlparse(CLAUDE_REDIRECT).hostname}</strong>" in page.content.decode()


LOCAL_REDIRECT = "http://localhost:53124/callback"


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
def test_every_agent_with_a_guide_can_come_back_from_the_consent_screen():
    """Chromium stops the redirect after consent unless the agent's return address is allowed."""
    from apps.oauth_server.guides import connection_guides

    browser = _logged_in(_account("guides@example.com"))
    params, _verifier = _authorize_params(browser)
    page = browser.get("/oauth/authorize/", params)
    policy = page.headers.get("Content-Security-Policy") or page.headers["Content-Security-Policy-Report-Only"]
    allowed = policy.split("form-action")[1].split(";")[0]
    returns = {
        "claude": "https://claude.ai",
        "claude_code": "http://localhost:*",
        "chatgpt": "https://chatgpt.com",
        "codex": "http://127.0.0.1:*",
        "gemini": "http://localhost:*",
        "antigravity": "https://antigravity.google",
        "other": "http://localhost:*",
    }

    assert [guide["key"] for guide in connection_guides()] == list(returns)
    for key, source in returns.items():
        assert f" {source}" in allowed, key
    for redirect in (
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "https://antigravity.google/oauth-callback",
        "http://127.0.0.1:41234/callback",
    ):
        assert _register(Client(), {"redirect_uris": [redirect]}).status_code == 201, redirect


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
def test_an_app_on_the_computer_signs_in_on_whichever_port_it_listens():
    """Claude Code registers one port and may listen on another the next time."""
    from urllib.parse import parse_qs, urlparse

    browser = _logged_in(_account("local-app@example.com"))
    params, verifier = _authorize_params(browser, LOCAL_REDIRECT)
    another_port = "http://localhost:61002/callback"
    params["redirect_uri"] = another_port

    page = browser.get("/oauth/authorize/", params)
    assert "<strong>localhost</strong>" in page.content.decode()
    # Chromium applies form-action to the redirect that follows the consent form.
    policy = page.headers.get("Content-Security-Policy") or page.headers["Content-Security-Policy-Report-Only"]
    assert "http://localhost:*" in policy.split("form-action")[1].split(";")[0]

    consent = browser.post("/oauth/authorize/", {**params, "allow": "Authorize"})
    assert consent.status_code == 302 and consent["Location"].startswith(another_port)
    # ChatGPT compares the issuer the answer names with the one it discovered.
    issuer = Client().get(AS_META_URL).json()
    assert issuer["authorization_response_iss_parameter_supported"] is True
    assert parse_qs(urlparse(consent["Location"]).query)["iss"] == [issuer["issuer"]]
    code = parse_qs(urlparse(consent["Location"]).query)["code"][0]
    token = _SecureClient().post(
        "/oauth/token/",
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": another_port,
            "client_id": params["client_id"],
            "code_verifier": verifier,
        },
    )
    assert token.status_code == 200
    assert _bearer_status(token.json()["access_token"]) == 200


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
def test_an_app_on_the_computer_is_asked_every_time():
    """Any program there can use the app's public id, so an earlier approval approves nothing."""
    browser = _logged_in(_account("local-again@example.com"))
    for redirect, asked_again in ((CLAUDE_REDIRECT, False), (LOCAL_REDIRECT, True)):
        client_id, _access, _refresh = _mint_grant(browser, redirect)
        params, _verifier = _authorize_params(browser, redirect)
        params["client_id"] = client_id

        again = browser.get("/oauth/authorize/", params)

        assert (again.status_code == 200) is asked_again, redirect
        assert (again.status_code == 302) is not asked_again, redirect


# ---------------------------------------------------------------------------
# A grant acts on the brand it was approved for, not on whichever brand the
# person opens afterwards.
# ---------------------------------------------------------------------------


def _second_brand(user, name="Other WS"):
    """Another brand ``user`` belongs to, in a different organization (a guest seat)."""
    from apps.members.models import WorkspaceMembership
    from apps.organizations.models import Organization
    from apps.workspaces.models import Workspace

    workspace = Workspace.objects.create(name=name, organization=Organization.objects.create(name=f"Org {name}"))
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.EDITOR
    )
    return workspace


def _open_brand(user, workspace):
    user.last_workspace_id = workspace.id
    user.save(update_fields=["last_workspace_id"])


def _acting_workspace_id(access_token):
    from apps.api.auth import _resolve_oauth_actor

    actor = _resolve_oauth_actor(access_token)
    return actor.workspace_id if actor is not None else None


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
class TestGrantBoundToTheApprovedBrand:
    def test_the_token_keeps_acting_on_the_approved_brand_after_another_is_opened(self):
        owner = _account("bound-owner@example.com")
        approved = owner.last_workspace_id
        other = _second_brand(owner)
        _client_id, access, _refresh = _mint_grant(_logged_in(owner))

        _open_brand(owner, other)

        assert _acting_workspace_id(access) == approved

    def test_the_binding_survives_the_refresh_rotation(self):
        owner = _account("bound-refresh@example.com")
        approved = owner.last_workspace_id
        client_id, _access, refresh = _mint_grant(_logged_in(owner))
        _open_brand(owner, _second_brand(owner))

        rotated = _SecureClient().post(
            "/oauth/token/", {"grant_type": "refresh_token", "refresh_token": refresh, "client_id": client_id}
        )

        assert rotated.status_code == 200
        assert _acting_workspace_id(rotated.json()["access_token"]) == approved

    def test_the_brand_posted_by_the_consent_screen_is_the_one_bound(self):
        """Switching brands in another tab after opening the screen does not change what is approved."""
        from urllib.parse import parse_qs, urlparse

        owner = _account("bound-posted@example.com")
        shown = owner.last_workspace_id
        browser = _logged_in(owner)
        params, verifier = _authorize_params(browser)
        page = browser.get("/oauth/authorize/", params)
        assert "Grant WS" in page.content.decode()
        _open_brand(owner, _second_brand(owner))

        consent = browser.post("/oauth/authorize/", {**params, "workspace": str(shown), "allow": "Authorize"})
        code = parse_qs(urlparse(consent["Location"]).query)["code"][0]
        token = _SecureClient().post(
            "/oauth/token/",
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CLAUDE_REDIRECT,
                "client_id": params["client_id"],
                "code_verifier": verifier,
            },
        )

        assert _acting_workspace_id(token.json()["access_token"]) == shown

    def test_a_brand_the_person_does_not_belong_to_cannot_be_posted(self):
        from oauth2_provider.models import get_grant_model

        owner = _account("bound-intruder@example.com")
        stranger = _account("bound-stranger@example.com")
        browser = _logged_in(owner)
        params, _verifier = _authorize_params(browser)

        consent = browser.post(
            "/oauth/authorize/", {**params, "workspace": str(stranger.last_workspace_id), "allow": "Authorize"}
        )

        assert consent.status_code == 403
        assert not get_grant_model().objects.filter(user=owner).exists()

    def test_a_revoked_membership_refuses_the_token(self):
        from apps.members.models import WorkspaceMembership

        owner = _account("bound-revoked@example.com")
        approved = owner.last_workspace_id
        _client_id, access, _refresh = _mint_grant(_logged_in(owner))
        _open_brand(owner, _second_brand(owner))

        WorkspaceMembership.objects.filter(user=owner, workspace_id=approved).delete()

        assert _acting_workspace_id(access) is None
        assert _bearer_status(access) == 401

    def test_an_archived_brand_refuses_the_token(self):
        from apps.workspaces.models import Workspace

        owner = _account("bound-archived@example.com")
        _client_id, access, _refresh = _mint_grant(_logged_in(owner))

        Workspace.objects.filter(pk=owner.last_workspace_id).update(is_archived=True)

        assert _bearer_status(access) == 401

    def test_a_token_issued_before_the_binding_follows_the_open_brand(self):
        """Tokens minted before deploy have no binding and keep working as they did."""
        from datetime import timedelta

        from django.utils import timezone
        from oauth2_provider.models import get_access_token_model, get_application_model

        owner = _account("bound-legacy@example.com")
        other = _second_brand(owner)
        application_model = get_application_model()
        app = application_model.objects.create(
            name="Legacy",
            client_type=application_model.CLIENT_PUBLIC,
            authorization_grant_type=application_model.GRANT_AUTHORIZATION_CODE,
            redirect_uris=CLAUDE_REDIRECT,
        )
        get_access_token_model().objects.create(
            user=owner,
            application=app,
            token="legacy-unbound",
            scope="mcp",
            expires=timezone.now() + timedelta(hours=1),
        )
        assert _acting_workspace_id("legacy-unbound") == owner.last_workspace_id

        _open_brand(owner, other)

        assert _acting_workspace_id("legacy-unbound") == other.id


def _reached_brands(access_token):
    """The brand ids ``access_token`` reaches, or None when it is refused."""
    from apps.api.auth import _resolve_oauth_actor, reachable_brands

    actor = _resolve_oauth_actor(access_token)
    return {brand.id for brand in reachable_brands(actor)} if actor is not None else None


def _consent(browser, **posted):
    """Post the consent form that lists the brands; returns ``(response, params, verifier)``."""
    params, verifier = _authorize_params(browser)
    response = browser.post("/oauth/authorize/", {**params, "brands_shown": "1", "allow": "Authorize", **posted})
    return response, params, verifier


@pytest.mark.django_db
@pytest.mark.usefixtures("_clear_auth_rate_limit")
class TestAgentBrands:
    """The brands a person ticks are the ones every app connected to their account reaches."""

    def test_the_brands_ticked_on_the_consent_screen_are_the_ones_reached(self):
        owner = _account("agents-consent@example.com")
        second = _second_brand(owner, "Second")
        _second_brand(owner, "Third")
        browser = _SecureClient()
        browser.force_login(owner)
        _client_id, legacy, _refresh = _mint_grant(browser)
        assert _reached_brands(legacy) == {owner.last_workspace_id}

        response, _params, _verifier = _consent(browser, brands=[str(owner.last_workspace_id), str(second.id)])

        assert response.status_code == 302
        # The choice is the person's: the app connected earlier follows it too.
        assert _reached_brands(legacy) == {owner.last_workspace_id, second.id}

    def test_consent_with_no_brand_ticked_is_refused(self):
        owner = _account("agents-none@example.com")
        browser = _SecureClient()
        browser.force_login(owner)
        _client_id, connected, _refresh = _mint_grant(browser)

        response, _params, _verifier = _consent(browser)

        assert response.status_code == 403
        # The refusal saved nothing: the app already connected keeps its brand.
        assert _reached_brands(connected) == {owner.last_workspace_id}

    def test_a_brand_of_someone_else_cannot_be_ticked(self):
        owner = _account("agents-mine@example.com")
        stranger = _account("agents-theirs@example.com")
        browser = _SecureClient()
        browser.force_login(owner)
        _client_id, access, _refresh = _mint_grant(browser)

        page = browser.post(
            "/accounts/settings/agents/", {"brands": [str(owner.last_workspace_id), str(stranger.last_workspace_id)]}
        )

        assert page.status_code == 302
        assert _reached_brands(access) == {owner.last_workspace_id}

    def test_the_page_changes_what_a_connected_app_reaches(self):
        owner = _account("agents-page@example.com")
        second = _second_brand(owner)
        browser = _SecureClient()
        browser.force_login(owner)
        _client_id, access, _refresh = _mint_grant(browser)

        browser.post("/accounts/settings/agents/", {"brands": [str(second.id)]})
        assert _reached_brands(access) == {second.id}

        # Nothing ticked is a person who withdrew the access, not one who never chose.
        browser.post("/accounts/settings/agents/", {})
        assert _reached_brands(access) is None
        assert _bearer_status(access) == 401

    def test_a_brand_the_person_left_or_that_was_archived_drops_out(self):
        from apps.members.models import WorkspaceMembership
        from apps.workspaces.models import Workspace

        owner = _account("agents-left@example.com")
        second = _second_brand(owner, "Second")
        third = _second_brand(owner, "Third")
        browser = _SecureClient()
        browser.force_login(owner)
        _client_id, access, _refresh = _mint_grant(browser)
        browser.post(
            "/accounts/settings/agents/", {"brands": [str(owner.last_workspace_id), str(second.id), str(third.id)]}
        )

        WorkspaceMembership.objects.filter(user=owner, workspace=second).delete()
        Workspace.objects.filter(pk=third.pk).update(is_archived=True)

        assert _reached_brands(access) == {owner.last_workspace_id}

    def test_the_page_is_closed_to_a_visitor_and_lists_only_the_persons_brands(self):
        owner = _account("agents-list@example.com")
        stranger = _account("agents-other@example.com")
        assert _SecureClient().get("/accounts/settings/agents/").status_code == 302
        browser = _SecureClient()
        browser.force_login(owner)

        page = browser.get("/accounts/settings/agents/")

        listed = {choice["workspace"].id for choice in page.context["brand_choices"]}
        assert owner.last_workspace_id in listed
        assert stranger.last_workspace_id not in listed

    def test_disconnecting_ends_every_apps_access(self):
        owner = _account("agents-off@example.com")
        browser = _SecureClient()
        browser.force_login(owner)
        _client_id, access, _refresh = _mint_grant(browser)

        browser.post("/accounts/settings/agents/", {"action": "disconnect"})

        assert _bearer_status(access) == 401

    def test_the_choice_cannot_be_changed_from_a_support_session(self):
        from django.utils import timezone

        from apps.accounts.models import User
        from apps.oauth_server.services import agent_memberships

        customer = _account("agents-customer@example.com")
        operator = User.objects.create_user(
            email="agents-operator@example.com", password=OLD_PASSWORD, is_staff=True, tos_accepted_at=timezone.now()
        )
        browser = _logged_in(operator)
        assert browser.post(f"/accounts/impersonate/{customer.pk}/").status_code == 302

        page = browser.post("/accounts/settings/agents/", {"brands": [str(customer.last_workspace_id)]})

        # Refused by the takeover guard, which sends the operator away with a notice.
        assert page.status_code == 302 and page["Location"] != "/accounts/settings/agents/"
        assert agent_memberships(customer) is None
