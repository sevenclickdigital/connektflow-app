"""MCP tools for a brand's profile: reading it, and proposing changes to it.

An agent reads the whole profile before writing for the brand and never writes
to it: ``suggest_brand_profile`` (and ``suggest_mascot``, for the whole mascot
at once) leaves a suggestion that an owner or manager
accepts, changes or dismisses on the profile page
(``apps.brand_profile.suggestions``).

Every tool here asks for ``create_posts``, the permission of whoever writes the
brand's content; the role the profile is closed to (client) does not have it.
Every handler gets a context already narrowed to one brand by the transport
(``apps.mcp.transport._brand_context``).
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import translation

from apps.brand_profile import services, suggestions
from apps.brand_profile.forms import CARD_FORMS, ITEM_FORMS, MASCOT_FORMS, Column, MascotListForm, TagsInput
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
            "To create or complete the brand's mascot or character, or to load a personality manual, prefer "
            "suggest_mascot, which takes the whole character in one call; here, propose its sections one by one "
            "(get_brand_profile lists them under mascot.how_to_fill): mascot (who it "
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


# --- The mascot ----------------------------------------------------------------
#
# The mascot can be proposed through suggest_brand_profile too, one section per
# call, but agents look for a tool by its name and its fields: suggest_mascot
# takes the whole character at once, with every field declared, and leaves one
# suggestion per section it fills. Its schema is read from the mascot's forms,
# so its fields and limits are the edit window's.


def _mascot_field_schema(field) -> dict:
    widget = field.widget
    if isinstance(widget, TagsInput):
        item: dict[str, Any] = {"type": "string", "maxLength": widget.tag_length}
        schema: dict[str, Any] = {"type": "array", "items": item, "description": str(field.label)}
        if widget.tag_limit:
            schema["maxItems"] = widget.tag_limit
        return schema
    schema = {"type": "string"}
    if getattr(field, "max_length", None):
        schema["maxLength"] = field.max_length
    lines = getattr(widget, "max_lines", 0)
    details = " ".join(part for part in (str(field.help_text or ""), f"Up to {lines} lines." if lines else "") if part)
    description = f"{field.label}: {details}" if details else str(field.label or "")
    if description:
        schema["description"] = description
    return schema


def _mascot_column_schema(column: Column) -> dict:
    if column.image:
        return {"type": "string", "description": "media_id of one of the mascot's images (get_brand_profile), or empty"}
    if column.lines:
        return {
            "type": "array",
            "items": {"type": "string"},
            "maxItems": column.lines,
            "description": f"Up to {column.lines} sentences, {column.max_length} characters in all.",
        }
    return {"type": "string", "maxLength": column.max_length, "description": str(column.label)}


def _mascot_schema() -> dict:
    """The tool's input schema, written in English like the other tools' whatever language is active."""
    with translation.override("en"):
        return _mascot_properties()


def _mascot_properties() -> dict:
    properties: dict[str, Any] = {}
    for form_class in MASCOT_FORMS.values():
        for name, field in form_class.base_fields.items():
            properties[name] = _mascot_field_schema(field)
        if issubclass(form_class, MascotListForm):
            columns = {column.key: _mascot_column_schema(column) for column in form_class.columns}
            first = form_class.columns[0].key
            properties[form_class.list_field] = {
                "type": "array",
                "maxItems": form_class.limit,
                "description": f"{form_class.list_label}: the whole list, it replaces the current one.",
                "items": {"type": "object", "properties": columns, "required": [first], "additionalProperties": False},
            }
    properties["reason"] = {
        "type": "string",
        "maxLength": 500,
        "description": "Why, in one or two sentences, in the user's language. Shown with the suggestions.",
    }
    return {"type": "object", "properties": properties, "minProperties": 1, "additionalProperties": False}


def _suggest_mascot(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _PROFILE_PERMISSION)
    profile = services.profile_for(context["workspace"])
    source = getattr(context["api_key"], "name", "")
    created = []
    try:
        # One section refused leaves none of the others waiting: the character is proposed whole or not at all.
        with transaction.atomic():
            for section, form_class in MASCOT_FORMS.items():
                names = [*form_class.base_fields]
                if issubclass(form_class, MascotListForm):
                    names.append(form_class.list_field)
                values = {name: args[name] for name in names if name in args}
                if not values:
                    continue
                try:
                    suggestion = suggestions.propose(
                        profile, section, values, reason=args.get("reason", ""), source=source
                    )
                except services.ProfileError as error:
                    raise services.ProfileError(f"{section}: {error}") from error
                created.append({"section": section, "suggestion_id": str(suggestion.id)})
    except services.ProfileError as error:
        raise JsonRpcError(INVALID_PARAMS, str(error)) from error
    if not created:
        raise JsonRpcError(INVALID_PARAMS, "Send at least one of the mascot's fields.")
    return _wrap_text(
        {
            "suggestions": created,
            "status": "pending",
            "note": "Waiting for an owner or manager of the brand to accept them on the brand profile page "
            "(Visual identity tab).",
        }
    )


register_tool(
    Tool(
        name="suggest_mascot",
        description=(
            "Create or change the brand's mascot (its character): who it is, personality traits, flaws, humour, "
            "how it talks, expressions and poses, and the content series it leads. Use it to load a mascot's "
            "personality manual: split the document across these fields, keep its wording, and leave out what "
            "has no field. Send only the fields to change; each list (traits, flaws, humor, phrases, expressions, "
            "series) is sent whole and replaces the current one, so include the items get_brand_profile already "
            "lists under mascot that should stay. Nothing is written: one suggestion per part waits on the brand "
            "profile page until an owner or manager accepts it. Never put the mascot in guidelines or reference."
        ),
        input_schema=_mascot_schema(),
        handler=_suggest_mascot,
    )
)
