"""MCP tools for a brand's profile: reading it, and proposing changes to it.

An agent reads the whole profile before writing for the brand and never writes
to it: ``suggest_brand_profile`` leaves a suggestion that an owner or manager
accepts, changes or dismisses on the profile page
(``apps.brand_profile.suggestions``).

Both tools ask for ``create_posts``, the permission of whoever writes the
brand's content; the role the profile is closed to (client) does not have it.
Every handler gets a context already narrowed to one brand by the transport
(``apps.mcp.transport._brand_context``).
"""

from __future__ import annotations

from typing import Any

from apps.brand_profile import services, suggestions
from apps.brand_profile.forms import CARD_FORMS, ITEM_FORMS
from apps.mcp.handlers import _require_perm, _wrap_text
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool

_PROFILE_PERMISSION = "create_posts"


def _get_brand_profile(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _PROFILE_PERMISSION)
    return _wrap_text(services.profile_for_agents(services.profile_for(context["workspace"])))


register_tool(
    Tool(
        name="get_brand_profile",
        description=(
            "What the brand is and how it writes: what it sells and to whom, its objective and the focus of the "
            "moment, tone of voice, words to use and to avoid, default link and call to action, the brand's other "
            "links with when to use each (link_choice says how to pick one), reference texts, "
            "offers, proofs it may cite, personas (with their photo), content strategy and visual identity: colours, "
            "typefaces, image style, usage guidelines, the logo's versions (light and dark backgrounds, icon) and "
            "variations, reference images and the mascot as a full character (concept, story, traits, flaws, humour, "
            "phrases, poses with their images and the content series it leads, with mascot.how_to_use). "
            "Every image comes with its media_id and a url to download it (visual.images_note). Read it before "
            "writing or creating any art for the brand. missing_essentials lists what the brand has not filled in yet."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=_get_brand_profile,
        read_only=True,
    )
)


def _suggest_brand_profile(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _PROFILE_PERMISSION)
    profile = services.profile_for(context["workspace"])
    try:
        suggestion = suggestions.propose(
            profile,
            args["section"],
            args["values"],
            reason=args.get("reason", ""),
            # A key carries the name its owner gave it; a connection signed in with OAuth has none.
            source=getattr(context["api_key"], "name", ""),
        )
    except services.ProfileError as error:
        raise JsonRpcError(INVALID_PARAMS, str(error)) from error
    return _wrap_text(
        {
            "suggestion_id": str(suggestion.id),
            "status": suggestion.status,
            "note": "Waiting for an owner or manager of the brand to accept it on the brand profile page.",
        }
    )


register_tool(
    Tool(
        name="suggest_brand_profile",
        description=(
            "Propose a change to the brand's profile. Nothing is written: the suggestion waits on the brand "
            "profile page until an owner or manager accepts, changes or dismisses it, so tell the user it is "
            "waiting there. One call per section. For a card, send only the fields to change (the others keep "
            "their value); for a list, the call proposes one new item. Lists of words or lines are arrays of "
            "strings. Each product or service is an item of offering, each buyer profile an item of persona, "
            "each case, testimonial, client or certification an item of proof, every one with its own fields: "
            "never write them into the offer, audience or differentiator cards, which hold one short paragraph "
            "each. An item can only be added: do not propose one get_brand_profile already lists. "
            "To create or complete the brand's mascot or character, or to load a personality manual, propose its "
            "sections one by one (get_brand_profile lists them under mascot.how_to_fill): mascot (who it "
            "is), mascot_traits, mascot_flaws, mascot_humor, mascot_voice (signature phrase and phrases by situation), "
            "mascot_looks (how it appears and the pose of each expression) and mascot_series; each list is sent whole "
            "and replaces the current one, so include the items get_brand_profile already lists that should stay. "
            "Never write the mascot into guidelines or reference: those are for the brand's own usage rules and "
            "texts. "
            "Each field's limit is in brackets: a value past it is refused, never cut, so write within it and "
            "keep to what the field is for. Sections and their fields:\n" + suggestions.sections_reference()
        ),
        input_schema={
            "type": "object",
            "properties": {
                "section": {"type": "string", "enum": [*CARD_FORMS, *ITEM_FORMS]},
                "values": {
                    "type": "object",
                    "description": "The section's fields and their proposed values.",
                    "minProperties": 1,
                },
                "reason": {
                    "type": "string",
                    "maxLength": 500,
                    "description": "Why, in one or two sentences, in the user's language. Shown with the suggestion.",
                },
            },
            "required": ["section", "values"],
            "additionalProperties": False,
        },
        handler=_suggest_brand_profile,
    )
)
