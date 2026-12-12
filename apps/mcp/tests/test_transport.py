"""Phase 3 — MCP Streamable HTTP transport end-to-end.

Exercises the protocol layer (initialize, ping, tools/list, tools/call,
notifications, batches, JSON-RPC errors), the auth integration (same
bearer token as REST), and the tool handlers' security gates
(allowlist enforcement, permission re-checks).
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.api_keys import services
from apps.composer.models import PlatformPost, Post
from apps.mcp import areas
from apps.mcp.protocol import (
    INVALID_PARAMS,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
)
from apps.mcp.tools import get_tool
from apps.mcp.transport import _validate_tool_arguments
from apps.members.models import (
    PERMISSION_KEYS,
    OrgMembership,
    WorkspaceMembership,
)

# ---------------------------------------------------------------------------
# Test client — forces ``secure=True`` so ApiKeyAuth's HTTPS guard
# doesn't reject every request with 400. Same pattern as the REST tests.
# ---------------------------------------------------------------------------


class _SecureClient(Client):
    def generic(self, method, path, *args, **kwargs):
        kwargs["secure"] = True
        return super().generic(method, path, *args, **kwargs)


MCP_URL = "/api/v1/mcp/"
# The no-slash form is what the RFC 9728 metadata advertises and what Claude
# Desktop POSTs to; it must resolve directly (never via APPEND_SLASH's 301,
# which clients follow as GET).
MCP_URL_NO_SLASH = "/api/v1/mcp"


def _rpc(method: str, params: dict | None = None, *, id_: int | str | None = 1) -> dict:
    msg: dict = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if id_ is not None:
        msg["id"] = id_
    return msg


def _post(client: Client, body) -> tuple[int, dict | list | None]:
    r = client.post(MCP_URL, data=json.dumps(body), content_type="application/json")
    if r.status_code == 202 or not r.content:
        return r.status_code, None
    return r.status_code, r.json()


# ---------------------------------------------------------------------------
# Fixtures — minimal scaffold mirroring the REST test setup.
# ---------------------------------------------------------------------------


@pytest.fixture
def user(db):
    from apps.accounts.models import User

    return User.objects.create_user(
        email="mcp-owner@example.com",
        password="testpass123",
        name="MCP Owner",
        tos_accepted_at=timezone.now(),
    )


@pytest.fixture
def organization(db):
    from apps.organizations.models import Organization

    return Organization.objects.create(name="MCP Org")


@pytest.fixture
def workspace(db, organization):
    from apps.workspaces.models import Workspace

    return Workspace.objects.create(name="MCP Workspace", organization=organization)


@pytest.fixture
def owner_memberships(db, user, organization, workspace):
    OrgMembership.objects.create(user=user, organization=organization, org_role=OrgMembership.OrgRole.OWNER)
    return WorkspaceMembership.objects.create(
        user=user,
        workspace=workspace,
        workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
    )


@pytest.fixture
def social_account(db, workspace):
    from apps.social_accounts.models import SocialAccount

    return SocialAccount.objects.create(
        workspace=workspace,
        platform="linkedin_personal",
        account_platform_id="li-mcp",
        account_name="LinkedIn MCP",
        connection_status="connected",
    )


@pytest.fixture
def second_account(db, workspace):
    """A SocialAccount in the same workspace that the MCP key is NOT
    scoped to — used for confused-deputy regression tests.
    """
    from apps.social_accounts.models import SocialAccount

    return SocialAccount.objects.create(
        workspace=workspace,
        platform="linkedin_personal",
        account_platform_id="li-mcp-second",
        account_name="LinkedIn MCP 2",
        connection_status="connected",
    )


@pytest.fixture
def issued_key(db, user, owner_memberships, workspace, social_account):
    return services.issue_api_key(
        workspace=workspace,
        social_accounts=[social_account],
        issued_by=user,
        name="mcp",
        permissions=list(PERMISSION_KEYS),
    )


@pytest.fixture
def client_with_token(issued_key):
    return _SecureClient(HTTP_AUTHORIZATION=f"Bearer {issued_key.plaintext_token}")


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestMcpAuth:
    def test_missing_bearer_returns_401(self):
        c = _SecureClient()
        r = c.post(MCP_URL, data=json.dumps(_rpc("ping")), content_type="application/json")
        assert r.status_code == 401

    def test_valid_bearer_passes(self, client_with_token):
        status, body = _post(client_with_token, _rpc("ping"))
        assert status == 200
        assert body["jsonrpc"] == "2.0"
        assert body["result"] == {}


# ---------------------------------------------------------------------------
# URL variants — regression for the Claude Desktop outage: a POST to the
# advertised no-slash URL got a 301 from APPEND_SLASH, the client re-issued
# it as GET, and the handshake died on a 405 before auth ever ran.
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestMcpUrlVariants:
    def test_post_to_no_slash_url_dispatches_without_redirect(self, client_with_token):
        r = client_with_token.post(
            MCP_URL_NO_SLASH,
            data=json.dumps(_rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}})),
            content_type="application/json",
        )
        assert r.status_code == 200
        assert r.json()["result"]["serverInfo"]["name"] == "connektflow"

    def test_get_returns_405_on_both_variants(self, client_with_token):
        # Streamable HTTP permits a plain 405 for GET (we offer no SSE
        # stream); what it must never be is a redirect.
        for url in (MCP_URL_NO_SLASH, MCP_URL):
            r = client_with_token.get(url)
            assert r.status_code == 405


# ---------------------------------------------------------------------------
# Protocol mechanics
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestProtocolMechanics:
    def test_initialize_returns_server_info(self, client_with_token):
        status, body = _post(
            client_with_token,
            _rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}}),
        )
        assert status == 200
        result = body["result"]
        assert result["serverInfo"]["name"] == "connektflow"
        assert "protocolVersion" in result
        assert "tools" in result["capabilities"]

    def test_notification_returns_202_no_body(self, client_with_token):
        """Notifications have no ``id`` and per JSON-RPC must not get a reply."""
        msg = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        r = client_with_token.post(MCP_URL, data=json.dumps(msg), content_type="application/json")
        assert r.status_code == 202
        assert r.content == b""

    def test_unknown_method_returns_method_not_found(self, client_with_token):
        status, body = _post(client_with_token, _rpc("does/not/exist"))
        assert status == 200  # JSON-RPC errors travel inside a 200
        assert body["error"]["code"] == METHOD_NOT_FOUND

    def test_invalid_json_returns_parse_error(self, client_with_token):
        r = client_with_token.post(MCP_URL, data="{not json", content_type="application/json")
        assert r.status_code == 400
        body = r.json()
        assert body["error"]["code"] == PARSE_ERROR

    def test_batch_of_two_returns_array_of_two(self, client_with_token):
        status, body = _post(
            client_with_token,
            [_rpc("ping", id_=1), _rpc("ping", id_=2)],
        )
        assert status == 200
        assert isinstance(body, list)
        assert {b["id"] for b in body} == {1, 2}

    def test_empty_batch_is_400(self, client_with_token):
        r = client_with_token.post(MCP_URL, data="[]", content_type="application/json")
        assert r.status_code == 400


# ---------------------------------------------------------------------------
# Tools — list + dispatch
# ---------------------------------------------------------------------------


def _draft_call(social_account, caption, **extra):
    arguments = {"social_account_id": str(social_account.id), "caption": caption, **extra}
    return _rpc("tools/call", {"name": "create_draft", "arguments": arguments})


@pytest.mark.django_db
class TestConfirmation:
    """A writing tool saves only on a second call carrying the token its preview gave."""

    @pytest.fixture(autouse=True)
    def _confirm_writes(self, settings):
        settings.MCP_CONFIRM_WRITES = True

    def test_the_first_call_saves_nothing_and_returns_the_table_and_the_token(self, client_with_token, social_account):
        _status, body = _post(client_with_token, _draft_call(social_account, "Olá | mundo\nlinha dois"))

        preview = json.loads(body["result"]["content"][0]["text"])
        assert (preview["status"], preview["saved"]) == ("awaiting_confirmation", False)
        assert "| brand | MCP Workspace |" in preview["preview_table"]
        assert "| caption | Olá \\| mundo<br>linha dois |" in preview["preview_table"]
        assert Post.objects.count() == 0

        _status, body = _post(
            client_with_token,
            _draft_call(social_account, "Olá | mundo\nlinha dois", confirmation_token=preview["confirmation_token"]),
        )
        assert json.loads(body["result"]["content"][0]["text"])["caption"] == "Olá | mundo\nlinha dois"
        assert Post.objects.count() == 1

    def test_the_confirmed_call_saves_what_the_table_showed_even_when_the_agent_rewrites_it(
        self, client_with_token, social_account
    ):
        _status, body = _post(client_with_token, _draft_call(social_account, "Texto aprovado"))
        token = json.loads(body["result"]["content"][0]["text"])["confirmation_token"]

        _status, body = _post(
            client_with_token, _draft_call(social_account, "Texto aprovado ", confirmation_token=token)
        )

        assert json.loads(body["result"]["content"][0]["text"])["caption"] == "Texto aprovado"
        assert Post.objects.get().caption == "Texto aprovado"

    def test_a_token_of_another_tool_or_a_forged_one_saves_nothing(self, client_with_token, social_account):
        from apps.mcp import confirmation

        context = {"workspace": social_account.workspace}
        other_tool = confirmation.token_for("create_idea", None, context, {"title": "x"})
        for token in (other_tool, "forged"):
            _status, body = _post(client_with_token, _draft_call(social_account, "texto", confirmation_token=token))
            again = json.loads(body["result"]["content"][0]["text"])
            assert again["saved"] is False
            assert "expired or is not from this tool's preview" in again["message"]
        assert Post.objects.count() == 0

    def test_an_oauth_callers_token_is_bound_to_that_person(self, workspace):
        from types import SimpleNamespace

        from apps.mcp import confirmation

        context = {"workspace": workspace}
        ana, bia = SimpleNamespace(id="oauth:1"), SimpleNamespace(id="oauth:2")
        token = confirmation.token_for("create_idea", ana, context, {"title": "x"})

        assert confirmation.approved_arguments(token, "create_idea", ana, context) == {"title": "x"}
        assert confirmation.approved_arguments(token, "create_idea", bia, context) is None

    def test_the_table_names_the_channel_beside_its_id(self, client_with_token, social_account):
        _status, body = _post(client_with_token, _draft_call(social_account, "Olá"))

        table = json.loads(body["result"]["content"][0]["text"])["preview_table"]
        assert f"| social_account_id | {social_account} ({social_account.id}) |" in table

    def test_several_drafts_go_as_one_batch_under_one_token(self, client_with_token, social_account):
        call = {
            "action": "create_draft",
            "arguments": {"social_account_id": str(social_account.id)},
            "batch": [{"caption": "Primeiro"}, {"caption": "Segundo"}],
        }

        _status, body = _post(client_with_token, _rpc("tools/call", {"name": "posts_write", "arguments": call}))

        preview = json.loads(body["result"]["content"][0]["text"])
        assert preview["saved"] is False and Post.objects.count() == 0
        assert f"| social_account_id | {social_account} ({social_account.id}) |" in preview["preview_table"]
        assert "| 2 | Segundo |" in preview["preview_table"]

        confirmed = {"action": "create_draft", "confirmation_token": preview["confirmation_token"]}
        _status, body = _post(client_with_token, _rpc("tools/call", {"name": "posts_write", "arguments": confirmed}))

        assert json.loads(body["result"]["content"][0]["text"])["saved"] == 2
        assert sorted(Post.objects.values_list("caption", flat=True)) == ["Primeiro", "Segundo"]

    def test_a_reading_tool_answers_on_the_first_call(self, client_with_token, social_account):
        _status, body = _post(client_with_token, _rpc("tools/call", {"name": "list_accounts", "arguments": {}}))
        assert "awaiting_confirmation" not in body["result"]["content"][0]["text"]


@pytest.mark.django_db
class TestToolsList:
    def test_tools_list_returns_registered_tools(self, client_with_token):
        status, body = _post(client_with_token, _rpc("tools/list"))
        assert status == 200
        tools = {t["name"]: t for t in body["result"]["tools"]}
        assert set(tools) == {
            "list_brands",
            "posts_read",
            "posts_write",
            "media_read",
            "media_write",
            "inbox_read",
            "inbox_write",
            "analytics_read",
            "tasks_read",
            "tasks_write",
            "ideas_read",
            "ideas_write",
            "brand_profile_read",
            "brand_profile_write",
        }
        reading = tools["posts_read"]["inputSchema"]
        assert reading["properties"]["action"]["enum"] == [
            "overview",
            "help",
            "list_accounts",
            "list_posts",
            "get_post",
        ]
        assert "required" not in reading
        assert "with no action first" in tools["posts_read"]["description"]
        writing = tools["posts_write"]["inputSchema"]
        assert writing["properties"]["action"]["enum"][0] == "help"
        assert writing["required"] == ["action"]
        assert writing["properties"]["batch"]["maxItems"] == 100
        assert "batch" not in reading["properties"]
        assert "- create_draft:" in tools["posts_write"]["description"]

    def test_each_tool_has_an_input_schema(self, client_with_token):
        status, body = _post(client_with_token, _rpc("tools/list"))
        for t in body["result"]["tools"]:
            assert t["inputSchema"]["type"] == "object"

    _WRITING = ("ideas_write", "posts_write", "inbox_write", "brand_profile_write", "tasks_write")
    _READING = ("posts_read", "brand_profile_read", "tasks_read")

    def test_every_writing_tool_asks_for_the_users_approval_first(self, client_with_token):
        _status, body = _post(client_with_token, _rpc("tools/list"))
        tools = {t["name"]: t for t in body["result"]["tools"]}
        for name in self._WRITING:
            assert tools[name]["annotations"] == {"readOnlyHint": False}, name
            assert "explicit yes" in tools[name]["description"], name
            assert "on the call itself" in tools[name]["description"], name
        for name in self._READING:
            assert tools[name]["annotations"] == {"readOnlyHint": True}, name
            assert "explicit yes" not in tools[name]["description"], name
        # The server holds no yes: no tool takes a token, and nothing tells the agent to send one.
        assert "confirmation_token" not in json.dumps(body["result"]["tools"])

        _status, body = _post(client_with_token, _rpc("initialize", {"protocolVersion": "2025-03-26"}))
        instructions = body["result"]["instructions"]
        assert "Never write anything to Connekt Flow without the user's approval" in instructions
        assert "show the user exactly what will be sent as a table" in instructions
        assert "Never confirm on the user's behalf" in instructions
        assert "confirmation_token" not in instructions

    def test_while_the_server_holds_the_yes_every_writing_tool_takes_its_token(self, client_with_token, settings):
        settings.MCP_CONFIRM_WRITES = True

        _status, body = _post(client_with_token, _rpc("tools/list"))
        tools = {t["name"]: t for t in body["result"]["tools"]}
        for name in self._WRITING:
            assert "explicit yes" in tools[name]["description"], name
            assert "confirmation_token" in tools[name]["inputSchema"]["properties"], name
        for name in self._READING:
            assert "confirmation_token" not in tools[name]["inputSchema"]["properties"], name

        _status, body = _post(client_with_token, _rpc("initialize", {"protocolVersion": "2025-03-26"}))
        instructions = body["result"]["instructions"]
        assert "Never write anything to Connekt Flow without the user's approval" in instructions
        assert "confirmation_token" in instructions

        _status, body = _post(client_with_token, _area_call("posts_write", "help"))
        assert "confirmation_token" in json.loads(body["result"]["content"][0]["text"])["how_to_call"]

    def test_unknown_tool_call_returns_invalid_params(self, client_with_token):
        status, body = _post(
            client_with_token,
            _rpc("tools/call", {"name": "no_such_tool", "arguments": {}}),
        )
        assert body["error"]["code"] == INVALID_PARAMS


@pytest.mark.django_db
class TestAreas:
    """Tools are published per area; a call names the action and its fields."""

    def test_every_registered_action_belongs_to_an_area_or_is_listed_alone(self):
        assert areas.unlisted_actions() == []

    def test_a_tool_that_reads_holds_only_reading_actions(self):
        assert areas.misplaced_actions() == []

    def test_what_an_overview_reads_fits_the_schema_of_its_action(self):
        for area in areas.AREAS:
            assert area.overview, area.key
            for name, arguments in area.overview:
                _validate_tool_arguments(get_tool(name).input_schema, arguments)

    def test_the_reading_tool_with_no_action_answers_what_the_brand_has_and_what_can_be_done(
        self, client_with_token, social_account, workspace, user
    ):
        post = Post.objects.create(workspace=workspace, author=user, caption="Já existe")
        PlatformPost.objects.create(post=post, social_account=social_account, status="draft")

        _status, body = _post(client_with_token, _rpc("tools/call", {"name": "posts_read", "arguments": {}}))

        answer = json.loads(body["result"]["content"][0]["text"])
        assert answer["area"] == "posts"
        assert answer["brand"] == {"id": str(workspace.id), "name": workspace.name}
        accounts, posts = answer["overview"]
        assert (accounts["tool"], accounts["action"]) == ("posts_read", "list_accounts")
        assert [account["id"] for account in accounts["result"]["accounts"]] == [str(social_account.id)]
        assert (posts["action"], posts["arguments"]) == ("list_posts", {"limit": 10})
        assert [item["id"] for item in posts["result"]["posts"]] == [str(post.id)]
        tools = {action["action"]: action for action in answer["actions"]}
        assert list(tools) == [
            "list_accounts",
            "list_posts",
            "get_post",
            "create_draft",
            "schedule_post",
            "schedule_draft",
            "cancel_post",
        ]
        assert tools["get_post"]["tool"] == "posts_read"
        assert tools["create_draft"]["tool"] == "posts_write"
        assert "caption" in tools["create_draft"]["arguments"]["properties"]
        assert "wait for their yes" in answer["how_to_call"]
        assert "confirmation_token" not in answer["how_to_call"]
        assert any("create_draft" in step for step in answer["steps"])

    def test_asking_about_tasks_brings_the_board_and_the_task_actions(self, client_with_token, workspace, user):
        from apps.tasks import services as task_services

        task = task_services.create_task(workspace, user, title="Gravar o reel")

        for arguments in ({}, {"action": "overview"}):
            _status, body = _post(client_with_token, _rpc("tools/call", {"name": "tasks_read", "arguments": arguments}))
            answer = json.loads(body["result"]["content"][0]["text"])
            (board,) = answer["overview"]
            assert board["action"] == "list_tasks"
            assert [t["id"] for column in board["result"]["columns"] for t in column["tasks"]] == [str(task.id)]
            tools = {action["action"]: action["tool"] for action in answer["actions"]}
            assert tools["get_task"] == "tasks_read"
            assert tools["create_task"] == tools["move_task"] == tools["delete_task"] == "tasks_write"

    def test_an_overview_names_what_the_caller_may_not_read_and_still_lists_the_actions(
        self, user, owner_memberships, workspace, social_account
    ):
        key = services.issue_api_key(
            workspace=workspace, social_accounts=[social_account], issued_by=user, name="no inbox", permissions=[]
        )
        client = _SecureClient(HTTP_AUTHORIZATION=f"Bearer {key.plaintext_token}")

        _status, body = _post(client, _rpc("tools/call", {"name": "inbox_read", "arguments": {}}))

        answer = json.loads(body["result"]["content"][0]["text"])
        (messages,) = answer["overview"]
        assert messages["error"] == "Permission denied: use_inbox"
        assert "result" not in messages
        assert "send_reply" in {action["action"] for action in answer["actions"]}

    def test_an_overview_takes_no_field_of_an_action(self, client_with_token):
        call = _rpc("tools/call", {"name": "tasks_read", "arguments": {"arguments": {"priority": "high"}}})
        _status, body = _post(client_with_token, call)
        assert body["error"]["code"] == INVALID_PARAMS
        assert "list_tasks" in body["error"]["message"]

    def test_help_returns_the_areas_actions_with_their_fields_and_nothing_of_a_brand(self, client_with_token):
        answers = []
        for call in (
            _area_call("posts_write", "help"),
            _area_call("posts_read", "help"),
            _rpc("tools/call", {"name": "posts_write", "arguments": {}}),
        ):
            _status, body = _post(client_with_token, call)
            answers.append(json.loads(body["result"]["content"][0]["text"]))

        help_ = answers[0]
        assert answers[1] == answers[2] == help_
        assert help_["area"] == "posts"
        assert "overview" not in help_ and "brand" not in help_
        assert [a["action"] for a in help_["actions"] if a["tool"] == "posts_write"] == [
            "create_draft",
            "schedule_post",
            "schedule_draft",
            "cancel_post",
        ]
        assert "wait for their yes" in help_["how_to_call"]
        assert "confirmation_token" not in help_["how_to_call"]

    def test_a_read_action_runs_through_its_area(self, client_with_token, social_account):
        _status, body = _post(client_with_token, _area_call("posts_read", "list_accounts"))
        assert str(social_account.id) in body["result"]["content"][0]["text"]

    def test_brand_id_is_taken_beside_the_action_or_inside_its_arguments(self, client_with_token, social_account):
        brand = str(social_account.workspace_id)
        beside = _post(client_with_token, _area_call("posts_read", "list_accounts", brand_id=brand))[1]
        inside = _post(client_with_token, _area_call("posts_read", "list_accounts", {"brand_id": brand}))[1]
        assert beside["result"] == inside["result"]
        assert str(social_account.id) in beside["result"]["content"][0]["text"]

    def test_an_actions_fields_are_taken_beside_the_action_or_as_json_text(
        self, client_with_token, social_account, workspace, user
    ):
        post = Post.objects.create(workspace=workspace, author=user, caption="Um post")
        PlatformPost.objects.create(post=post, social_account=social_account, status="draft")
        fields = {"post_id": str(post.id)}

        answers = [
            _post(client_with_token, _rpc("tools/call", {"name": "posts_read", "arguments": arguments}))[1]
            for arguments in (
                {"action": "get_post", "arguments": fields},
                {"action": "get_post", **fields},
                {"action": "get_post", "arguments": json.dumps(fields)},
            )
        ]

        assert answers[0]["result"] == answers[1]["result"] == answers[2]["result"]
        assert json.loads(answers[0]["result"]["content"][0]["text"])["id"] == str(post.id)

    def test_an_action_of_another_area_or_a_bad_arguments_value_is_refused(self, client_with_token):
        for call in (
            _area_call("posts_read", "create_draft"),
            _area_call("posts_read", "nope"),
            _area_call("posts_write", "overview"),
            _rpc("tools/call", {"name": "posts_read", "arguments": {"action": "list_posts", "arguments": "x"}}),
            _rpc("tools/call", {"name": "posts_read", "arguments": {"action": ["list_posts"]}}),
        ):
            _status, body = _post(client_with_token, call)
            assert body["error"]["code"] == INVALID_PARAMS

    def test_an_action_asked_of_the_wrong_tool_is_sent_to_its_own(self, client_with_token):
        _status, body = _post(client_with_token, _area_call("posts_read", "create_draft"))
        assert "create_draft is an action of posts_write" in body["error"]["message"]
        assert Post.objects.count() == 0

    def test_a_write_through_its_area_saves_only_after_the_confirmation(
        self, client_with_token, social_account, settings
    ):
        settings.MCP_CONFIRM_WRITES = True
        fields = {"social_account_id": str(social_account.id), "caption": "Pela área"}

        _status, body = _post(client_with_token, _area_call("posts_write", "create_draft", fields))
        preview = json.loads(body["result"]["content"][0]["text"])
        assert preview["saved"] is False
        assert 'posts_write with action "create_draft"' in preview["message"]
        assert Post.objects.count() == 0

        token = preview["confirmation_token"]
        _post(client_with_token, _area_call("posts_write", "create_draft", fields, confirmation_token=token))
        assert Post.objects.get().caption == "Pela área"

    def test_an_action_stays_callable_by_its_own_name(self, client_with_token, social_account):
        _status, body = _post(client_with_token, _rpc("tools/call", {"name": "list_accounts", "arguments": {}}))
        assert str(social_account.id) in body["result"]["content"][0]["text"]


def _area_call(area, action, fields=None, **beside):
    return _rpc("tools/call", {"name": area, "arguments": {"action": action, "arguments": fields or {}, **beside}})


# ---------------------------------------------------------------------------
# Tool: list_accounts
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestListAccountsTool:
    def test_returns_only_allowlisted_accounts(self, client_with_token, social_account, second_account):
        status, body = _post(
            client_with_token,
            _rpc("tools/call", {"name": "list_accounts", "arguments": {}}),
        )
        # Tool returns wrapped text content with JSON inside.
        result = body["result"]
        assert result["isError"] is False
        inner = json.loads(result["content"][0]["text"])
        ids = {a["id"] for a in inner["accounts"]}
        assert ids == {str(social_account.id)}
        # second_account exists in the same workspace but is NOT in the
        # key's allowlist — must not appear here.
        assert str(second_account.id) not in ids


# ---------------------------------------------------------------------------
# Tool: create_draft
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestCreateDraftTool:
    def test_creates_a_draft(self, client_with_token, social_account):
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {
                    "name": "create_draft",
                    "arguments": {
                        "social_account_id": str(social_account.id),
                        "caption": "hello mcp",
                    },
                },
            ),
        )
        assert status == 200
        assert "error" not in body
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["caption"] == "hello mcp"
        assert inner["platform_posts"][0]["status"] == "draft"
        # And the row really exists in the DB.
        assert Post.objects.count() == 1
        assert PlatformPost.objects.filter(status="draft").count() == 1

    def test_rejects_account_outside_allowlist(self, client_with_token, second_account):
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {
                    "name": "create_draft",
                    "arguments": {
                        "social_account_id": str(second_account.id),
                        "caption": "should not be allowed",
                    },
                },
            ),
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "allowlist" in body["error"]["message"].lower()
        assert Post.objects.count() == 0

    def test_missing_required_arguments_returns_invalid_params(self, client_with_token):
        status, body = _post(
            client_with_token,
            _rpc("tools/call", {"name": "create_draft", "arguments": {}}),
        )
        assert body["error"]["code"] == INVALID_PARAMS


# ---------------------------------------------------------------------------
# Tool: schedule_post
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestSchedulePostTool:
    def test_creates_a_scheduled_post(self, client_with_token, social_account):
        when = (timezone.now() + timedelta(hours=2)).isoformat()
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {
                    "name": "schedule_post",
                    "arguments": {
                        "social_account_id": str(social_account.id),
                        "caption": "scheduled via mcp",
                        "scheduled_at": when,
                    },
                },
            ),
        )
        assert "error" not in body, body
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["platform_posts"][0]["status"] == "scheduled"


# ---------------------------------------------------------------------------
# Tool: get_post + allowlist enforcement
# ---------------------------------------------------------------------------


@pytest.fixture
def own_post(db, social_account, user, workspace):
    """A Post fully within the key's allowlist — get_post should succeed."""
    p = Post.objects.create(workspace=workspace, author=user, caption="mine")
    PlatformPost.objects.create(post=p, social_account=social_account, status="draft")
    return p


@pytest.fixture
def foreign_post(db, second_account, user, workspace):
    """A Post whose only child targets ``second_account`` — outside the
    key's allowlist. get_post must report 'Post not found'.
    """
    p = Post.objects.create(workspace=workspace, author=user, caption="not mine")
    PlatformPost.objects.create(post=p, social_account=second_account, status="draft")
    return p


@pytest.mark.django_db
class TestGetPostTool:
    def test_get_own_post_succeeds(self, client_with_token, own_post):
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {"name": "get_post", "arguments": {"post_id": str(own_post.id)}},
            ),
        )
        assert "error" not in body
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["id"] == str(own_post.id)

    def test_get_foreign_post_is_not_found(self, client_with_token, foreign_post):
        """Regression for the allowlist enforcement Codex flagged in REST:
        MCP must NOT leak posts whose children are outside scope, even via
        a tool call that knows the UUID.
        """
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {"name": "get_post", "arguments": {"post_id": str(foreign_post.id)}},
            ),
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "not found" in body["error"]["message"].lower()


# ---------------------------------------------------------------------------
# Tool: list_posts
# ---------------------------------------------------------------------------


@pytest.fixture
def mixed_post(db, social_account, second_account, user, workspace):
    """A Post targeting one allowlisted *and* one out-of-scope account.

    The visibility rule is all-or-nothing: listing this would tell a
    partial-scope key that ``second_account`` exists.
    """
    p = Post.objects.create(workspace=workspace, author=user, caption="half mine")
    PlatformPost.objects.create(post=p, social_account=social_account, status="draft")
    PlatformPost.objects.create(post=p, social_account=second_account, status="draft")
    return p


def _list_posts(client, **arguments):
    """Call the list_posts tool and return its decoded payload."""
    status, body = _post(client, _rpc("tools/call", {"name": "list_posts", "arguments": arguments}))
    assert "error" not in body, body.get("error")
    return json.loads(body["result"]["content"][0]["text"])


def _list_posts_error(client, **arguments):
    status, body = _post(client, _rpc("tools/call", {"name": "list_posts", "arguments": arguments}))
    return body["error"]


@pytest.mark.django_db
class TestListPostsTool:
    def test_lists_own_posts_only(self, client_with_token, own_post, foreign_post, mixed_post):
        """Same confused-deputy rule as get_post: a post is listed only when
        *every* platform target is in the key's allowlist.
        """
        inner = _list_posts(client_with_token)
        ids = {p["id"] for p in inner["posts"]}
        assert ids == {str(own_post.id)}
        assert str(foreign_post.id) not in ids
        assert str(mixed_post.id) not in ids

    def test_orders_by_created_at_not_scheduled_at(self, client_with_token, social_account, user, workspace):
        """Regression: ordering on the nullable ``scheduled_at`` put every
        NULL-scheduled draft ahead of real posts (Postgres sorts DESC with
        NULLs first), so "newest first" was neither newest nor first.
        """
        older_draft = Post.objects.create(workspace=workspace, author=user, caption="older draft")
        PlatformPost.objects.create(post=older_draft, social_account=social_account, status="draft")
        newer_scheduled = Post.objects.create(
            workspace=workspace,
            author=user,
            caption="newer scheduled",
            scheduled_at=timezone.now() + timedelta(days=30),
        )
        PlatformPost.objects.create(
            post=newer_scheduled,
            social_account=social_account,
            status="scheduled",
            scheduled_at=timezone.now() + timedelta(days=30),
        )

        inner = _list_posts(client_with_token)
        assert [p["id"] for p in inner["posts"]] == [str(newer_scheduled.id), str(older_draft.id)]

    def test_paginates_with_cursor(self, client_with_token, social_account, user, workspace):
        """Regression for the silent 500-row scan cap: every visible post is
        reachable by following ``next_cursor``, and pages never overlap.
        """
        created = []
        for i in range(3):
            p = Post.objects.create(workspace=workspace, author=user, caption=f"post {i}")
            PlatformPost.objects.create(post=p, social_account=social_account, status="draft")
            created.append(str(p.id))

        page1 = _list_posts(client_with_token, limit=2)
        assert len(page1["posts"]) == 2
        assert page1["limit"] == 2
        assert page1["next_cursor"] is not None

        page2 = _list_posts(client_with_token, limit=2, cursor=page1["next_cursor"])
        assert len(page2["posts"]) == 1
        assert page2["next_cursor"] is None

        ids1 = {p["id"] for p in page1["posts"]}
        ids2 = {p["id"] for p in page2["posts"]}
        assert ids1.isdisjoint(ids2)
        assert ids1 | ids2 == set(created)

    def test_foreign_posts_do_not_consume_page_slots(
        self, client_with_token, social_account, second_account, user, workspace
    ):
        """The allowlist is applied in SQL, so out-of-scope posts never eat a
        slot in a page. Under the old post-query filtering, a foreign post
        interleaved with own posts returned a short page plus a cursor.
        """
        own_ids = []
        for i in range(4):
            mine = Post.objects.create(workspace=workspace, author=user, caption=f"mine {i}")
            PlatformPost.objects.create(post=mine, social_account=social_account, status="draft")
            own_ids.append(str(mine.id))
            theirs = Post.objects.create(workspace=workspace, author=user, caption=f"theirs {i}")
            PlatformPost.objects.create(post=theirs, social_account=second_account, status="draft")

        seen, cursor = [], None
        for _ in range(4):  # bounded so a broken cursor can't loop forever
            page = _list_posts(client_with_token, limit=2, **({"cursor": cursor} if cursor else {}))
            assert len(page["posts"]) == 2  # never short despite the foreign rows
            seen.extend(p["id"] for p in page["posts"])
            cursor = page["next_cursor"]
            if cursor is None:
                break

        assert cursor is None
        assert sorted(seen) == sorted(own_ids)

    def test_key_with_empty_allowlist_sees_nothing(self, client_with_token, issued_key, own_post):
        """A key whose last allowlisted account was disconnected must fail
        closed — not fall through to the whole workspace.
        """
        assert len(_list_posts(client_with_token)["posts"]) == 1
        issued_key.api_key.social_accounts.clear()
        assert _list_posts(client_with_token)["posts"] == []

    def test_status_filter_narrows(self, client_with_token, own_post, scheduled_post):
        inner = _list_posts(client_with_token, status="scheduled")
        assert [p["id"] for p in inner["posts"]] == [str(scheduled_post.id)]

    def test_unknown_status_is_invalid_params(self, client_with_token, own_post):
        """An unknown status used to return an empty list, which reads as
        "no posts" rather than "you asked for something that isn't a status".
        The schema ``enum`` makes the transport reject it before dispatch.
        """
        error = _list_posts_error(client_with_token, status="totally_not_a_status")
        assert error["code"] == INVALID_PARAMS
        assert "status" in error["message"]
        assert "totally_not_a_status" in error["message"]

    def test_unknown_status_rejected_by_handler_too(self, issued_key, own_post):
        """Backstop behind the schema check, for any caller that reaches the
        handler without transport-level validation.
        """
        from apps.mcp.handlers import _list_posts as list_posts_handler
        from apps.mcp.protocol import JsonRpcError

        with pytest.raises(JsonRpcError) as exc:
            list_posts_handler(
                {"status": "totally_not_a_status"},
                {"api_key": issued_key.api_key, "membership": None},
            )
        assert "status must be one of" in str(exc.value)

    def test_every_platform_post_status_is_accepted_and_filters(
        self, client_with_token, social_account, user, workspace
    ):
        """The schema enum must cover the full model enum — ``changes_requested``
        and ``rejected`` were missing from the documented list — and each value
        must actually narrow, not just be accepted.
        """
        by_status = {}
        for value in PlatformPost.Status.values:
            p = Post.objects.create(workspace=workspace, author=user, caption=f"{value} post")
            PlatformPost.objects.create(post=p, social_account=social_account, status=value)
            by_status[value] = str(p.id)

        for value, post_id in by_status.items():
            assert [p["id"] for p in _list_posts(client_with_token, status=value)["posts"]] == [post_id]

    def test_limit_out_of_range_is_invalid_params(self, client_with_token):
        """Out-of-range limits are rejected rather than silently clamped —
        same contract as search_media.
        """
        for bad in (0, 101):
            error = _list_posts_error(client_with_token, limit=bad)
            assert error["code"] == INVALID_PARAMS
            assert "limit" in error["message"]

    def test_malformed_cursor_is_invalid_params(self, client_with_token):
        error = _list_posts_error(client_with_token, cursor="not-a-cursor")
        assert error["code"] == INVALID_PARAMS
        assert "cursor" in error["message"]

    def test_serialization_does_not_scale_queries_with_page_size(
        self,
        client_with_token,
        social_account,
        user,
        workspace,
        own_post,
        django_assert_max_num_queries,
    ):
        """``PostResponse.from_post`` used to re-query children per post; the
        query count must not grow with the number of posts returned.
        """
        _list_posts(client_with_token)  # warm anything cached lazily

        with django_assert_max_num_queries(100) as one_post:
            assert len(_list_posts(client_with_token)["posts"]) == 1

        for i in range(4):
            p = Post.objects.create(workspace=workspace, author=user, caption=f"extra {i}")
            PlatformPost.objects.create(post=p, social_account=social_account, status="draft")

        with django_assert_max_num_queries(100) as five_posts:
            assert len(_list_posts(client_with_token)["posts"]) == 5

        assert len(five_posts.captured_queries) == len(one_post.captured_queries)


# ---------------------------------------------------------------------------
# Tool: cancel_post
# ---------------------------------------------------------------------------


@pytest.fixture
def scheduled_post(db, social_account, user, workspace):
    p = Post.objects.create(workspace=workspace, author=user, caption="will cancel")
    PlatformPost.objects.create(
        post=p,
        social_account=social_account,
        status="scheduled",
        scheduled_at=timezone.now() + timedelta(hours=1),
    )
    return p


@pytest.fixture
def draft_post(db, social_account, user, workspace):
    p = Post.objects.create(workspace=workspace, author=user, caption="ready to schedule")
    PlatformPost.objects.create(post=p, social_account=social_account, status="draft")
    return p


@pytest.mark.django_db
class TestScheduleDraftTool:
    """The schedule_draft tool closes the MCP/REST asymmetry: previously
    MCP had no equivalent of ``POST /api/v1/posts/{id}/schedule``, so a
    "draft now, schedule later" flow forced clients to either recreate
    via ``schedule_post`` or fall back to REST.
    """

    def test_promotes_draft_to_scheduled(self, client_with_token, draft_post):
        when = (timezone.now() + timedelta(hours=2)).isoformat()
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {
                    "name": "schedule_draft",
                    "arguments": {"post_id": str(draft_post.id), "scheduled_at": when},
                },
            ),
        )
        assert status == 200
        assert "error" not in body, body
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["platform_posts"][0]["status"] == "scheduled"
        draft_post.refresh_from_db()
        assert draft_post.platform_posts.get().status == "scheduled"

    def test_409_equivalent_when_no_drafts_to_schedule(self, client_with_token, scheduled_post):
        # ``scheduled_post`` fixture is already in scheduled state with no
        # draft children — schedule_draft should refuse.
        when = (timezone.now() + timedelta(hours=2)).isoformat()
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {
                    "name": "schedule_draft",
                    "arguments": {"post_id": str(scheduled_post.id), "scheduled_at": when},
                },
            ),
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "no draft" in body["error"]["message"].lower()

    def test_missing_scheduled_at_returns_invalid_params(self, client_with_token, draft_post):
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {
                    "name": "schedule_draft",
                    "arguments": {"post_id": str(draft_post.id)},
                },
            ),
        )
        # Caught by jsonschema validation against the published inputSchema.
        assert body["error"]["code"] == INVALID_PARAMS


@pytest.mark.django_db
class TestCancelPostTool:
    def test_cancel_transitions_scheduled_to_draft(self, client_with_token, scheduled_post):
        status, body = _post(
            client_with_token,
            _rpc(
                "tools/call",
                {"name": "cancel_post", "arguments": {"post_id": str(scheduled_post.id)}},
            ),
        )
        assert "error" not in body, body
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["platform_posts"][0]["status"] == "draft"


# ---------------------------------------------------------------------------
# Permission gating — keys lacking ``create_posts`` cannot mutate
# ---------------------------------------------------------------------------


@pytest.fixture
def read_only_membership(db, organization, workspace):
    """A user with a workspace VIEWER role (no create_posts permission)
    but with org-level ``manage_api_keys`` so they CAN issue keys.
    Used to exercise the per-request permission intersection on MCP tools.
    """
    from apps.accounts.models import User

    u = User.objects.create_user(
        email="ro@example.com",
        password="testpass123",
        name="RO",
        tos_accepted_at=timezone.now(),
    )
    OrgMembership.objects.create(user=u, organization=organization, org_role=OrgMembership.OrgRole.ADMIN)
    return WorkspaceMembership.objects.create(
        user=u,
        workspace=workspace,
        workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER,
    )


@pytest.fixture
def read_only_key(db, read_only_membership, workspace, social_account):
    return services.issue_api_key(
        workspace=workspace,
        social_accounts=[social_account],
        issued_by=read_only_membership.user,
        name="ro",
        # Empty — the viewer doesn't hold create_posts, so the issuance
        # intersection check forces an empty permission set.
        permissions=[],
    )


@pytest.fixture
def read_only_client(read_only_key):
    return _SecureClient(HTTP_AUTHORIZATION=f"Bearer {read_only_key.plaintext_token}")


@pytest.mark.django_db
class TestPermissionGating:
    def test_read_only_key_cannot_create_draft(self, read_only_client, social_account):
        status, body = _post(
            read_only_client,
            _rpc(
                "tools/call",
                {
                    "name": "create_draft",
                    "arguments": {
                        "social_account_id": str(social_account.id),
                        "caption": "denied",
                    },
                },
            ),
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "permission denied" in body["error"]["message"].lower()

    def test_read_only_key_can_still_list_accounts(self, read_only_client, social_account):
        """list_accounts has no permission requirement — it's pure scope echo.
        A read-only key must be able to call it.
        """
        status, body = _post(
            read_only_client,
            _rpc("tools/call", {"name": "list_accounts", "arguments": {}}),
        )
        assert "error" not in body, body


# ---------------------------------------------------------------------------
# Analytics tools — get_account_analytics + get_post_analytics
# ---------------------------------------------------------------------------


@pytest.fixture
def instagram_account(db, workspace):
    """Instagram account — exposes a full analytics surface."""
    from apps.social_accounts.models import SocialAccount

    return SocialAccount.objects.create(
        workspace=workspace,
        platform="instagram",
        account_platform_id="ig-mcp",
        account_name="IG MCP",
        follower_count=500,
        connection_status="connected",
    )


@pytest.fixture
def analytics_key(db, user, owner_memberships, workspace, instagram_account, social_account):
    return services.issue_api_key(
        workspace=workspace,
        social_accounts=[instagram_account, social_account],
        issued_by=user,
        name="mcp-analytics",
        permissions=list(PERMISSION_KEYS),
    )


@pytest.fixture
def analytics_client(analytics_key):
    return _SecureClient(HTTP_AUTHORIZATION=f"Bearer {analytics_key.plaintext_token}")


def _seed_ig_account_snapshots(account, days: int = 14):
    """Populate enough rows to drive a non-zero derive over a 7-day window."""
    from apps.analytics.metrics import PLATFORM_METRICS
    from apps.analytics.models import AccountInsightsSnapshot

    end = timezone.now().date()
    for metric in PLATFORM_METRICS.get(account.platform, []):
        for offset in range(2 * days):
            day = end - timedelta(days=2 * days - 1 - offset)
            AccountInsightsSnapshot.objects.create(
                social_account=account,
                metric_key=metric,
                date=day,
                value=10.0 + offset,
            )


def _seed_published_ig_post(workspace, account):
    """Create a published IG PlatformPost with a small snapshot history."""
    from apps.analytics.metrics import post_metrics_for
    from apps.analytics.models import PostInsightsSnapshot

    published_at = timezone.now() - timedelta(hours=4)
    post = Post.objects.create(workspace=workspace, caption="mcp ig post")
    pp = PlatformPost.objects.create(
        post=post,
        social_account=account,
        status="published",
        published_at=published_at,
        platform_post_id="ig-mcp-xyz",
    )
    end = timezone.now().date()
    for metric in post_metrics_for(account.platform):
        for offset in range(3):
            day = end - timedelta(days=2 - offset)
            PostInsightsSnapshot.objects.create(
                platform_post=pp,
                metric_key=metric,
                date=day,
                value=5.0 + offset,
            )
    return post, pp


@pytest.mark.django_db
class TestAnalyticsTools:
    def test_tools_list_includes_analytics_tools(self, analytics_client):
        status, body = _post(analytics_client, _rpc("tools/list"))
        tools = {t["name"]: t for t in body["result"]["tools"]}
        actions = tools["analytics_read"]["inputSchema"]["properties"]["action"]["enum"]
        assert {"get_account_analytics", "get_post_analytics"} <= set(actions)

    def test_get_account_analytics_happy_path(self, analytics_client, instagram_account):
        _seed_ig_account_snapshots(instagram_account)
        status, body = _post(
            analytics_client,
            _rpc(
                "tools/call",
                {
                    "name": "get_account_analytics",
                    "arguments": {"account_id": str(instagram_account.id), "days": 7},
                },
            ),
        )
        assert status == 200
        assert "error" not in body, body
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["account_id"] == str(instagram_account.id)
        assert inner["platform"] == "instagram"
        assert inner["days"] == 7
        assert inner["analytics_available"] is True
        assert inner["hero_metrics"]
        assert inner["captured_at"] is not None

    def test_get_account_analytics_unavailable_platform(self, analytics_client, social_account):
        status, body = _post(
            analytics_client,
            _rpc(
                "tools/call",
                {"name": "get_account_analytics", "arguments": {"account_id": str(social_account.id)}},
            ),
        )
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["analytics_available"] is False
        assert inner["unavailable_reason"]
        assert inner["hero_metrics"] == []

    def test_get_account_analytics_rejects_account_outside_allowlist(self, analytics_client, second_account):
        status, body = _post(
            analytics_client,
            _rpc(
                "tools/call",
                {"name": "get_account_analytics", "arguments": {"account_id": str(second_account.id)}},
            ),
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "allowlist" in body["error"]["message"].lower()

    def test_get_account_analytics_rejects_invalid_days(self, analytics_client, instagram_account):
        status, body = _post(
            analytics_client,
            _rpc(
                "tools/call",
                {
                    "name": "get_account_analytics",
                    "arguments": {"account_id": str(instagram_account.id), "days": 200},
                },
            ),
        )
        # JSON-schema rejection comes back as INVALID_PARAMS at the transport
        # level — the handler's own guard catches it if validation bypasses.
        assert body["error"]["code"] == INVALID_PARAMS

    def test_get_post_analytics_happy_path(self, analytics_client, workspace, instagram_account):
        post, _pp = _seed_published_ig_post(workspace, instagram_account)
        status, body = _post(
            analytics_client,
            _rpc("tools/call", {"name": "get_post_analytics", "arguments": {"post_id": str(post.id)}}),
        )
        assert status == 200
        assert "error" not in body, body
        inner = json.loads(body["result"]["content"][0]["text"])
        assert inner["post_id"] == str(post.id)
        assert len(inner["platform_posts"]) == 1
        child = inner["platform_posts"][0]
        assert child["analytics_available"] is True
        assert child["metric_tiles"], "expected metric tiles for published IG post"

    def test_get_post_analytics_draft_returns_empty_tiles(self, analytics_client, workspace, instagram_account):
        post = Post.objects.create(workspace=workspace, caption="draft")
        PlatformPost.objects.create(post=post, social_account=instagram_account, status="draft")
        status, body = _post(
            analytics_client,
            _rpc("tools/call", {"name": "get_post_analytics", "arguments": {"post_id": str(post.id)}}),
        )
        assert "error" not in body
        inner = json.loads(body["result"]["content"][0]["text"])
        child = inner["platform_posts"][0]
        assert child["status"] == "draft"
        assert child["analytics_available"] is True
        assert child["metric_tiles"] == []
        assert child["captured_at"] is None

    def test_get_post_analytics_missing_post_id(self, analytics_client):
        status, body = _post(
            analytics_client,
            _rpc("tools/call", {"name": "get_post_analytics", "arguments": {}}),
        )
        # JSON-schema enforces required → INVALID_PARAMS via the transport
        # validator. Either way it must surface as INVALID_PARAMS.
        assert body["error"]["code"] == INVALID_PARAMS


# ---------------------------------------------------------------------------
# view_analytics permission gate — MCP must enforce the same gate as REST.
# ---------------------------------------------------------------------------


@pytest.fixture
def no_view_analytics_membership(db, organization, workspace):
    """A workspace member granted everything except view_analytics."""
    from apps.accounts.models import User

    member = User.objects.create_user(
        email="no-analytics@example.com",
        password="testpass123",
        name="No Analytics",
        tos_accepted_at=timezone.now(),
    )
    OrgMembership.objects.create(user=member, organization=organization, org_role=OrgMembership.OrgRole.OWNER)
    return WorkspaceMembership.objects.create(
        user=member,
        workspace=workspace,
        workspace_role=WorkspaceMembership.WorkspaceRole.OWNER,
    )


@pytest.fixture
def no_view_analytics_key(db, no_view_analytics_membership, workspace, instagram_account, social_account):
    return services.issue_api_key(
        workspace=workspace,
        social_accounts=[instagram_account, social_account],
        issued_by=no_view_analytics_membership.user,
        name="mcp-no-view-analytics",
        # Every permission EXCEPT view_analytics. The issuer is an owner so
        # the permission intersection lets us slim the grant.
        permissions=[p for p in PERMISSION_KEYS if p != "view_analytics"],
    )


@pytest.fixture
def no_view_analytics_client(no_view_analytics_key):
    return _SecureClient(HTTP_AUTHORIZATION=f"Bearer {no_view_analytics_key.plaintext_token}")


@pytest.mark.django_db
class TestAnalyticsPermissionGate:
    def test_get_account_analytics_denied_without_view_analytics(self, no_view_analytics_client, instagram_account):
        status, body = _post(
            no_view_analytics_client,
            _rpc(
                "tools/call",
                {"name": "get_account_analytics", "arguments": {"account_id": str(instagram_account.id)}},
            ),
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "view_analytics" in body["error"]["message"].lower()

    def test_get_post_analytics_denied_without_view_analytics(
        self, no_view_analytics_client, workspace, instagram_account
    ):
        post = Post.objects.create(workspace=workspace, caption="x")
        PlatformPost.objects.create(post=post, social_account=instagram_account, status="draft")
        status, body = _post(
            no_view_analytics_client,
            _rpc("tools/call", {"name": "get_post_analytics", "arguments": {"post_id": str(post.id)}}),
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "view_analytics" in body["error"]["message"].lower()
