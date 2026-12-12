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
def test_an_offer_a_persona_and_a_proof_land_in_their_own_fields(two_brands):
    """Each is an item with its fields, not text in a card: what the agent names is what the page shows."""
    from apps.accounts.models import User
    from apps.brand_profile import suggestions

    client, first, _second = two_brands
    proposed = {
        "offering": {
            "kind": "service",
            "name": "Plano Agência",
            "audience": "Agências",
            "problem": "Planilhas espalhadas",
            "price_policy": "range",
            "price_text": "R$ 99 a R$ 499",
            "objection_1": "É caro",
            "answer_1": "Substitui três ferramentas",
        },
        "persona": {
            "name": "Dona de agência",
            "knowledge": "advanced",
            "channels": ["Instagram", "LinkedIn"],
            "pains": ["Aprovação lenta", "Retrabalho"],
            "desires": ["Escalar sem contratar"],
        },
        "proof": {"kind": "testimonial", "text": "Metade do retrabalho.", "author": "Ana", "can_cite": True},
    }
    user = User.objects.get(email="profile@example.com")
    for section, values in proposed.items():
        answer = _text(_call(client, "suggest_brand_profile", _in(first, section=section, values=values))[1])
        assert suggestions.accept(BrandProfileSuggestion.objects.get(pk=answer["suggestion_id"]), user).is_valid()

    profile = services.profile_for(first)
    offer, persona, proof = profile.offers.get(), profile.personas.get(), profile.proofs.get()
    assert (offer.kind, offer.name, offer.audience, offer.problem) == (
        "service",
        "Plano Agência",
        "Agências",
        "Planilhas espalhadas",
    )
    assert (offer.price_policy, offer.price_text) == ("range", "R$ 99 a R$ 499")
    assert offer.objections == [{"objection": "É caro", "answer": "Substitui três ferramentas"}]
    assert (persona.name, persona.knowledge) == ("Dona de agência", "advanced")
    assert (persona.channels, persona.pains, persona.desires) == (
        ["Instagram", "LinkedIn"],
        ["Aprovação lenta", "Retrabalho"],
        ["Escalar sem contratar"],
    )
    assert (proof.kind, proof.text, proof.author, proof.can_cite) == (
        "testimonial",
        "Metade do retrabalho.",
        "Ana",
        True,
    )
    assert (profile.offer_summary, profile.audience_summary) == ("", "")
    read = _text(_call(client, "get_brand_profile", _in(first))[1])
    assert read["offers"][0]["name"] == "Plano Agência"
    assert read["personas"][0]["pains"] == ["Aprovação lenta", "Retrabalho"]
    assert read["proofs"][0]["author"] == "Ana"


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


@pytest.mark.django_db
def test_an_agent_creates_the_mascot_section_by_section_and_reads_it_back(two_brands):
    from apps.accounts.models import User
    from apps.brand_profile import suggestions

    client, first, _second = two_brands
    proposals = {
        "mascot": {"name": "Moti", "tagline": "O curioso oficial", "concept": "Curioso por natureza."},
        "mascot_traits": {
            "traits": [
                {"name": "Curioso", "description": "Quer saber tudo", "example": "Mas por quê?"},
                {"name": "Irônico", "description": "Percebe contradições", "example": "Interessante conceito."},
            ]
        },
    }
    user = User.objects.get(email="profile@example.com")
    for section, values in proposals.items():
        answer = _text(_call(client, "suggest_brand_profile", _in(first, section=section, values=values))[1])
        assert suggestions.accept(BrandProfileSuggestion.objects.get(pk=answer["suggestion_id"]), user).is_valid()

    mascot = _text(_call(client, "get_brand_profile", _in(first))[1])["mascot"]

    assert (mascot["name"], mascot["tagline"]) == ("Moti", "O curioso oficial")
    assert [trait["name"] for trait in mascot["traits"]] == ["Curioso", "Irônico"]
    assert mascot["how_to_use"]


@pytest.mark.django_db
def test_an_agent_loads_a_whole_mascot_in_one_call_one_suggestion_per_part(two_brands):
    from apps.accounts.models import User
    from apps.brand_profile import suggestions

    client, first, second = two_brands
    character = {
        "name": "Moti",
        "concept": "Curioso por natureza,\nirônico por vocação.",
        "traits": [{"name": "Curioso", "description": "Quer saber tudo", "example": "Mas por quê?"}],
        "humor_avoid": ["Humor agressivo"],
        "signature_phrase": "Só estou perguntando...",
        "series": [{"name": "Só perguntando", "examples": ["Por que reunião?", "Por que planilha?"]}],
        "reason": "Do manual de personalidade.",
    }

    answer = _text(_call(client, "suggest_mascot", _in(first, **character))[1])

    assert [item["section"] for item in answer["suggestions"]] == [
        "mascot",
        "mascot_traits",
        "mascot_humor",
        "mascot_voice",
        "mascot_series",
    ]
    assert not BrandProfileSuggestion.objects.filter(profile__workspace=second).exists()
    user = User.objects.get(email="profile@example.com")
    for item in answer["suggestions"]:
        assert suggestions.accept(BrandProfileSuggestion.objects.get(pk=item["suggestion_id"]), user).is_valid()
    mascot = _text(_call(client, "get_brand_profile", _in(first))[1])["mascot"]
    assert (mascot["name"], mascot["signature_phrase"]) == ("Moti", "Só estou perguntando...")
    assert mascot["concept"] == "Curioso por natureza,\nirônico por vocação."
    assert mascot["series"][0]["examples"] == ["Por que reunião?", "Por que planilha?"]


@pytest.mark.django_db
def test_a_mascot_part_refused_leaves_no_other_part_waiting(two_brands):
    client, first, _second = two_brands
    too_long = "\n".join(["Linha"] * 31)

    status, body = _call(client, "suggest_mascot", _in(first, name="Moti", concept=too_long))

    assert body["error"]["code"] == INVALID_PARAMS
    assert body["error"]["message"].startswith("mascot:")
    assert not BrandProfileSuggestion.objects.exists()
