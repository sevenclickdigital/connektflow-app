"""The brand profile through MCP: an agent reads it and proposes changes, and never writes to it."""

from __future__ import annotations

import pytest

from apps.brand_profile import services
from apps.brand_profile.models import BrandProfileSuggestion
from apps.mcp.protocol import INVALID_PARAMS
from apps.mcp.tests.test_brands import _brand, _call, _client, _text
from apps.mcp.tests.test_oauth_auth import _make_user_with_workspace
from apps.members.models import WorkspaceMembership
from apps.oauth_server.services import set_agent_brands

OWNER = WorkspaceMembership.WorkspaceRole.OWNER
CLIENT = WorkspaceMembership.WorkspaceRole.CLIENT


@pytest.fixture
def two_brands():
    user, first, _account = _make_user_with_workspace("profile@example.com", OWNER)
    second = _brand(user, "Second")
    set_agent_brands(user, [first.id, second.id])
    return _client(user), first, second


def _in(brand, **arguments):
    return {"brand_id": str(brand.id), **arguments}


@pytest.mark.django_db
def test_the_profile_read_is_the_named_brands(two_brands):
    client, first, second = two_brands
    profile = services.profile_for(first)
    profile.offer_summary = "Pães artesanais"
    profile.save()

    mine = _text(_call(client, "get_brand_profile", _in(first))[1])
    theirs = _text(_call(client, "get_brand_profile", _in(second))[1])

    assert mine["offer_summary"] == "Pães artesanais"
    assert mine["brand"]["name"] == first.name
    assert theirs["offer_summary"] == ""
    assert "offer" in theirs["missing_essentials"]


@pytest.mark.django_db
def test_a_suggestion_waits_on_its_brand_and_writes_nothing(two_brands):
    client, first, second = two_brands

    answer = _text(
        _call(
            client,
            "suggest_brand_profile",
            _in(first, section="tone", values={"words_use": ["quentinho"]}, reason="From the website"),
        )[1]
    )

    suggestion = BrandProfileSuggestion.objects.get(pk=answer["suggestion_id"])
    assert suggestion.profile.workspace_id == first.id
    assert (suggestion.status, suggestion.values, suggestion.reason) == (
        "pending",
        {"words_use": ["quentinho"]},
        "From the website",
    )
    assert services.profile_for(first).words_use == []
    assert not BrandProfileSuggestion.objects.filter(profile__workspace=second).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "arguments",
    [
        {"section": "link", "values": {"default_link": "javascript:alert(1)"}},
        {"section": "offer", "values": {"nothing_of_this_section": "x"}},
        {"section": "objective", "values": {"objective": "world_domination"}},
    ],
)
def test_a_suggestion_the_page_would_refuse_is_refused(two_brands, arguments):
    client, first, _second = two_brands

    _status, body = _call(client, "suggest_brand_profile", _in(first, **arguments))

    assert body["error"]["code"] == INVALID_PARAMS
    assert not BrandProfileSuggestion.objects.exists()


@pytest.mark.django_db
def test_a_client_of_the_brand_neither_reads_nor_suggests():
    user, brand, _account = _make_user_with_workspace("portal@example.com", CLIENT)
    set_agent_brands(user, [brand.id])
    client = _client(user)

    for tool, arguments in (
        ("get_brand_profile", {}),
        ("suggest_brand_profile", {"section": "offer", "values": {"offer_summary": "x"}}),
    ):
        _status, body = _call(client, tool, _in(brand, **arguments))
        assert "error" in body, tool
    assert not BrandProfileSuggestion.objects.exists()
