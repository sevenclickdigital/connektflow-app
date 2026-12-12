"""One connection, several brands: which brand each tool call lands on.

The brands come from the person's choice on the "AI agents" page
(``apps.oauth_server.models.AgentAccess``). What matters most here is where a
call must not land: a brand left unticked, another person's brand, a brand
nobody named.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from apps.api_keys.models import ApiKeyUsageHourly
from apps.api_keys.services import issue_api_key
from apps.mcp.protocol import INVALID_PARAMS
from apps.mcp.tests.test_oauth_auth import (
    _make_user_with_workspace,
    _mint_oauth_token,
    _post,
    _rpc,
    _SecureClient,
)
from apps.members.models import PERMISSION_KEYS, WorkspaceMembership
from apps.oauth_server.services import set_agent_brands
from apps.organizations.models import Organization
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace

OWNER = WorkspaceMembership.WorkspaceRole.OWNER
VIEWER = WorkspaceMembership.WorkspaceRole.VIEWER


def _brand(user, name, role=OWNER):
    """Another brand ``user`` is a member of, with one connected account."""
    workspace = Workspace.objects.create(name=name, organization=Organization.objects.create(name=f"Org {name}"))
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=role)
    SocialAccount.objects.create(
        workspace=workspace,
        platform="linkedin_personal",
        account_platform_id=f"li-{name}",
        account_name=f"Account of {name}",
        connection_status="connected",
    )
    return workspace


def _client(user):
    return _SecureClient(HTTP_AUTHORIZATION=f"Bearer {_mint_oauth_token(user)}")


def _call(client, name, arguments=None):
    return _post(client, _rpc("tools/call", {"name": name, "arguments": arguments or {}}))


def _text(body):
    assert "error" not in body, body
    return json.loads(body["result"]["content"][0]["text"])


@pytest.fixture
def person():
    """A person with three brands whose agents reach the first two."""
    user, first, _account = _make_user_with_workspace("brands@example.com", OWNER)
    second = _brand(user, "Second")
    third = _brand(user, "Third")
    set_agent_brands(user, [first.id, second.id])
    return user, first, second, third


@pytest.mark.django_db
def test_list_brands_names_only_the_brands_ticked(person):
    user, first, second, _third = person

    _status, body = _call(_client(user), "list_brands")

    brands = _text(body)["brands"]
    assert {brand["id"] for brand in brands} == {str(first.id), str(second.id)}
    assert all(brand["available"] and "create_posts" in brand["permissions"] for brand in brands)


@pytest.mark.django_db
def test_a_call_lands_on_the_brand_it_names(person):
    user, first, second, _third = person
    client = _client(user)

    for brand in (first, second):
        _status, body = _call(client, "list_accounts", {"brand_id": str(brand.id)})
        answer = _text(body)
        assert answer["workspace"]["id"] == str(brand.id)
        assert {a["id"] for a in answer["accounts"]} == {
            str(pk) for pk in SocialAccount.objects.filter(workspace=brand).values_list("id", flat=True)
        }


@pytest.mark.django_db
def test_with_several_brands_a_call_that_names_none_is_refused(person):
    user, _first, _second, _third = person

    _status, body = _call(_client(user), "list_accounts")

    assert body["error"]["code"] == INVALID_PARAMS
    assert "brand_id is required" in body["error"]["message"]


@pytest.mark.django_db
@pytest.mark.parametrize("which", ["unticked", "stranger", "garbage"])
def test_a_brand_out_of_reach_is_refused(person, which):
    user, _first, _second, third = person
    _other_user, strangers, _account = _make_user_with_workspace("someone-else@example.com", OWNER)
    brand_id = {"unticked": str(third.id), "stranger": str(strangers.id), "garbage": "not-an-id"}[which]

    client = _client(user)

    for tool in ("list_accounts", "list_posts", "list_tasks", "list_ideas"):
        _status, body = _call(client, tool, {"brand_id": brand_id})
        assert body["error"]["code"] == INVALID_PARAMS, tool


@pytest.mark.django_db
def test_each_brand_is_worked_on_with_the_role_held_there(person):
    user, first, _second, _third = person
    watched = _brand(user, "Watched", role=VIEWER)
    set_agent_brands(user, [first.id, watched.id])
    client = _client(user)

    _status, allowed = _call(client, "create_idea", {"brand_id": str(first.id), "title": "Mine"})
    _status, refused = _call(client, "create_idea", {"brand_id": str(watched.id), "title": "Not mine"})

    assert _text(allowed)["title"] == "Mine"
    assert "Permission denied" in refused["error"]["message"]


@pytest.mark.django_db
def test_with_a_single_brand_it_need_not_be_named(person):
    user, first, _second, _third = person
    set_agent_brands(user, [first.id])

    _status, body = _call(_client(user), "list_accounts")

    assert _text(body)["workspace"]["id"] == str(first.id)


@pytest.mark.django_db
def test_an_unpaid_brand_is_refused_while_the_others_keep_working(person):
    user, first, second, _third = person
    client = _client(user)

    with patch("apps.api.auth.is_workspace_locked", side_effect=lambda workspace_id: workspace_id == second.id):
        _status, locked = _call(client, "list_accounts", {"brand_id": str(second.id)})
        _status, open_ = _call(client, "list_accounts", {"brand_id": str(first.id)})

    assert "subscription is not active" in locked["error"]["message"]
    assert _text(open_)["workspace"]["id"] == str(first.id)


@pytest.mark.django_db
def test_a_call_is_counted_under_the_brand_it_worked_on(person):
    user, first, second, _third = person
    user.last_workspace_id = first.id
    user.save(update_fields=["last_workspace_id"])

    _call(_client(user), "list_accounts", {"brand_id": str(second.id)})

    row = ApiKeyUsageHourly.objects.get(action="mcp.tools/call:list_accounts")
    assert row.workspace_id == second.id


@pytest.mark.django_db
def test_in_a_batch_each_call_keeps_its_own_brand(person):
    user, first, second, _third = person
    batch = [
        _rpc("tools/call", {"name": "list_accounts", "arguments": {"brand_id": str(second.id)}}, id_=1),
        _rpc("tools/call", {"name": "list_brands", "arguments": {}}, id_=2),
        _rpc("tools/call", {"name": "list_accounts", "arguments": {"brand_id": str(first.id)}}, id_=3),
    ]

    _status, answers = _post(_client(user), batch)

    by_id = {answer["id"]: answer for answer in answers}
    assert _text(by_id[1])["workspace"]["id"] == str(second.id)
    assert len(_text(by_id[2])["brands"]) == 2
    assert _text(by_id[3])["workspace"]["id"] == str(first.id)


@pytest.mark.django_db
def test_an_api_key_stays_in_its_own_brand(person):
    user, first, second, _third = person
    account = SocialAccount.objects.filter(workspace=first).first()
    key = issue_api_key(
        workspace=first, social_accounts=[account], issued_by=user, name="k", permissions=list(PERMISSION_KEYS)
    )
    client = _SecureClient(HTTP_AUTHORIZATION=f"Bearer {key.plaintext_token}")

    _status, brands = _call(client, "list_brands")
    _status, own = _call(client, "list_accounts", {"brand_id": str(first.id)})
    _status, other = _call(client, "list_accounts", {"brand_id": str(second.id)})

    assert [brand["id"] for brand in _text(brands)["brands"]] == [str(first.id)]
    assert _text(own)["workspace"]["id"] == str(first.id)
    assert other["error"]["code"] == INVALID_PARAMS


@pytest.mark.django_db
def test_every_tool_but_list_brands_takes_a_brand(person):
    user, _first, _second, _third = person

    _status, body = _post(_client(user), _rpc("tools/list"))

    for tool in body["result"]["tools"]:
        assert ("brand_id" in tool["inputSchema"]["properties"]) is (tool["name"] != "list_brands"), tool["name"]


@pytest.mark.django_db
def test_an_areas_overview_reads_only_the_brand_named(person):
    user, first, second, third = person
    client = _client(user)

    answer = _text(_call(client, "posts_read", {"brand_id": str(second.id)})[1])

    assert answer["brand"] == {"id": str(second.id), "name": "Second"}
    accounts = answer["overview"][0]["result"]["accounts"]
    assert [account["account_name"] for account in accounts] == ["Account of Second"]
    for arguments in ({}, {"brand_id": str(third.id)}):
        _status, body = _call(client, "posts_read", arguments)
        assert body["error"]["code"] == INVALID_PARAMS
        assert "brand" in body["error"]["message"]
