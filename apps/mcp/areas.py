"""The MCP's tools as an agent sees them: two per area of the app, not one per action.

Every tool registered in ``tools`` is an *action*. ``tools/list`` does not
publish them one by one: their descriptions and schemas would reach the model
on every turn, around 17 thousand tokens, whatever the user asked. It
publishes ``list_brands`` and, per area of the app (``AREAS``), one tool that
reads (``tasks_read``) and one that writes (``tasks_write``), each naming its
actions with a line on what they do.

The tool that reads is where an agent enters an area. Called with no action
it answers with the area's overview: what the brand has there now (the task
board, the newest posts…), every action of the area with its fields, the
writing ones included, and the steps of the area's usual requests. One call
tells the agent what there is and what it can do next, and only the areas a
conversation uses reach the model in full. Action ``help`` answers with the
actions and the steps alone, from either tool and without a brand.

Reading and writing are separate tools because clients ask the user before a
tool that is not read-only (``readOnlyHint``); one tool per area would make
them ask before every read.

A call ``{"action": ..., "arguments": {...}}`` to an area's tool is unwrapped
by the transport into the action's own call (``unwrap``), which then goes the
usual way: brand, schema and permissions, and the confirmation of what is
written while the server holds it (``apps.mcp.confirmation``).
Actions stay callable by their own names too, for clients and requests written
for them; they are only left out of the list.

The tool that writes also takes ``batch``: the same action several times in
one call, each entry with its own fields over the ones in ``arguments``, which
the user approves as one table. Twenty tasks are then one call, not twenty
(two, with the server holding the confirmation).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from apps.mcp import confirmation
from apps.mcp.confirmation import BATCH_ARGUMENT, BATCH_LIMIT, CONFIRMATION_ARGUMENT
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError, text_result
from apps.mcp.tools import BRAND_ARGUMENT, Tool, all_tools, get_tool

HELP = "help"
OVERVIEW = "overview"


@dataclass(frozen=True)
class Area:
    """One part of the app and the actions that belong to it."""

    key: str
    #: What the area holds: the lead of the tool that reads.
    about: str
    reads: tuple[str, ...]
    #: What can be changed there: the lead of the tool that writes.
    changes: str = ""
    writes: tuple[str, ...] = ()
    #: What the overview reads for the brand: reading actions with their arguments, run in order.
    overview: tuple[tuple[str, dict[str, Any]], ...] = ()
    #: The area's usual requests, each as the actions it takes in order.
    steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class AreaTool:
    """One of the two tools an area is published as."""

    area: Area
    read_only: bool

    @property
    def name(self) -> str:
        return f"{self.area.key}_{'read' if self.read_only else 'write'}"

    @property
    def actions(self) -> tuple[str, ...]:
        return self.area.reads if self.read_only else self.area.writes

    @property
    def accepts(self) -> tuple[str, ...]:
        """What ``action`` may be on this tool; only the one that reads has an overview."""
        return ((OVERVIEW,) if self.read_only else ()) + (HELP, *self.actions)


_READ_PROFILE_FIRST = (
    'Before writing for the brand, read how it writes: brand_profile_read with action "get_brand_profile".'
)

AREAS: tuple[Area, ...] = (
    Area(
        key="posts",
        about="The brand's posts and the channels they go to.",
        reads=("list_accounts", "list_posts", "get_post"),
        changes="Create, schedule and cancel the brand's posts.",
        writes=("create_draft", "schedule_post", "schedule_draft", "cancel_post"),
        overview=(("list_accounts", {}), ("list_posts", {"limit": 10})),
        steps=(
            _READ_PROFILE_FIRST,
            "To create or schedule a post: social_account_id comes from list_accounts, which also says what each "
            "channel takes (char_limit, requires_media, requires_video); its images and videos are media ids from "
            "media_read (search_media) or from an upload (media_write). Then create_draft (saved, not published), "
            "schedule_post (created and scheduled at once) or schedule_draft (a draft that exists).",
            "To take a scheduled post back to draft: cancel_post, with a post id from list_posts.",
        ),
    ),
    Area(
        key="media",
        about="The brand's media library: images and videos already uploaded.",
        reads=("search_media", "get_media"),
        changes="Upload images and videos to the brand's media library.",
        writes=("upload_media", "request_media_upload", "finalize_media_upload"),
        overview=(("search_media", {"limit": 10}),),
        steps=(
            "To find a file: search_media (by text, type, tags or folder); get_media for one file by its id.",
            "To upload a file: request_media_upload with its name, its kind and what is saved with it (title, "
            "alt_text, tags, folder_id), which is the table the user approves; send the file to the address it "
            "returns, as its instructions say (a multipart POST, with curl -F), then finalize_media_upload with "
            "the upload_id, which asks for no confirmation and answers with the file and its id. upload_media "
            "takes the whole file written inside the call as base64, so it only suits a file of a few kilobytes. "
            "A new file is ready for a post once get_media shows processing_status completed; a task takes it "
            "right away.",
        ),
    ),
    Area(
        key="inbox",
        about="Comments, mentions, direct messages and reviews the brand received.",
        reads=("list_inbox_messages", "get_inbox_message"),
        changes="Reply to the brand's inbox: draft, change, discard and send replies.",
        writes=("create_reply_draft", "update_reply_draft", "discard_reply_draft", "send_reply"),
        overview=(("list_inbox_messages", {"limit": 10}),),
        steps=(
            "To read: list_inbox_messages (by status, message_type or social_account_id); get_inbox_message for "
            "one message with its whole thread.",
            "To answer a message: create_reply_draft saves a reply without sending it (update_reply_draft changes "
            "it, discard_reply_draft drops it); send_reply delivers it to the platform, a draft by its reply_id "
            "or a new text with message_id and body.",
        ),
    ),
    Area(
        key="analytics",
        about="The numbers of the brand's channels and posts.",
        reads=("get_account_analytics", "get_post_analytics"),
        overview=(("list_accounts", {}),),
        steps=(
            "A channel's numbers: get_account_analytics with the id of one of the channels the overview lists.",
            "A post's numbers: get_post_analytics with a post id from posts_read (list_posts).",
        ),
    ),
    Area(
        key="tasks",
        about="The brand's task board.",
        reads=("list_tasks", "get_task", "list_art_formats"),
        changes="Create, change and delete the tasks of the brand's board, their tags, checklists, items and arts.",
        writes=("create_task", "update_task", "move_task", "delete_task"),
        overview=(("list_tasks", {}),),
        steps=(
            "To see or find tasks: list_tasks, which also gives the column ids, the member ids and the brand's "
            "tags, and takes a tag to list only the tasks filed under it; get_task for one task with its "
            "checklists and their item ids.",
            "To create a task: one create_task, with column_id and assignee_ids from list_tasks and its tags, "
            "checklists and arts in the same call. When it asks for arts, first ask the user where the content "
            "will be posted and pick the formats from list_art_formats.",
            "To attach a file to a task: it comes from the brand's media library, by its id (media_read's "
            "search_media for one that is there, media_write to upload one first). An art that is already made "
            "goes on its format: media_asset_ids in create_task's arts, or media_asset_id of its item in update_task. An "
            "image that only guides the work goes in reference_ids.",
            "To file a task under tags: tags in create_task or update_task, with the brand's names from "
            "list_tasks when one fits; a new name creates the tag in the brand's list, so say which ones are new "
            "when showing the table.",
            "To change a task: one update_task with everything that changes, its fields, new checklists and arts, "
            "and the checklists and items it has (rename, add items, tick, delete) by their ids from get_task. "
            "move_task changes its column.",
            "To delete tasks: delete_task with the task's id from list_tasks, several of them as one batch. It "
            "cannot be undone, so name each task to the user in the table and wait for their yes.",
        ),
    ),
    Area(
        key="ideas",
        about="The brand's idea board.",
        reads=("list_ideas", "get_idea"),
        changes="Save, change and move ideas on the brand's idea board.",
        writes=("create_idea", "update_idea", "move_idea"),
        overview=(("list_ideas", {}),),
        steps=(
            _READ_PROFILE_FIRST,
            "To see ideas: list_ideas, which also gives the column ids and the brand's tags; get_idea for one idea.",
            "To save an idea: create_idea (without column_id it goes to the board's first column); update_idea "
            "changes its fields and move_idea its column.",
        ),
    ),
    Area(
        key="brand_profile",
        about="What the brand is and how it writes and looks: read it before writing or creating art for the brand.",
        reads=("get_brand_profile",),
        changes="Propose changes to the brand's profile and its mascot; each waits for someone of the brand to accept it.",
        writes=("suggest_brand_profile", "suggest_mascot"),
        overview=(("get_brand_profile", {}),),
        steps=(
            "To propose a change: suggest_brand_profile, one section per call, or suggest_mascot for the whole "
            "mascot at once. Nothing is written: each suggestion waits on the brand profile page until an owner "
            "or manager accepts it, so tell the user it is waiting there.",
        ),
    ),
)

#: Actions published on their own: what every conversation starts with.
STANDALONE = ("list_brands",)


def _tools_of(area: Area) -> list[AreaTool]:
    return [AreaTool(area, True)] + ([AreaTool(area, False)] if area.writes else [])


_PUBLISHED = [entry for area in AREAS for entry in _tools_of(area)]
_BY_NAME = {entry.name: entry for entry in _PUBLISHED}


def published(name: Any) -> AreaTool | None:
    """The area tool called ``name``, when it is one."""
    return _BY_NAME.get(name) if isinstance(name, str) else None


def _home(action: Any) -> AreaTool | None:
    """The area tool that runs ``action``."""
    return next((entry for entry in _PUBLISHED if action in entry.actions), None)


def _summary(description: str, limit: int = 110) -> str:
    """The first sentence of an action's description, kept short for the tool's list."""
    first = description.strip().split("\n")[0].split(". ")[0].rstrip(".")
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def _area_tool(entry: AreaTool) -> Tool:
    area = entry.area
    lines = [f"- {name}: {_summary(tool.description)}" for name in entry.actions if (tool := get_tool(name))]
    action: dict[str, Any] = {"type": "string", "enum": list(entry.accepts)}
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "action": action,
            "arguments": {"type": "object", "description": "The fields of the action named."},
        },
        "additionalProperties": False,
    }
    if entry.read_only:
        read = " and ".join(name for name, _arguments in area.overview)
        lead = (
            f"{area.about} Call it with no action first: the answer brings the result of {read} for the brand, "
            "every action of the area with its fields"
            + (f", those of {area.key}_write included," if area.writes else "")
            + " and the steps of its usual requests."
        )
        action["description"] = (
            f'Leave it out (or "{OVERVIEW}") for the area as it is now with every action\'s fields; '
            f'"{HELP}" for the actions and their fields alone.'
        )
    else:
        lead = (
            f"{area.changes} Each action's fields come in the answer of {area.key}_read called with no action, "
            f'or of action "{HELP}" here. One action several times goes in a single call, in {BATCH_ARGUMENT}, '
            "never one call per item."
        )
        schema["required"] = ["action"]
        schema["properties"][BATCH_ARGUMENT] = {
            "type": "array",
            "items": {"type": "object"},
            "maxItems": BATCH_LIMIT,
            "description": (
                "The action several times under one approval: one object per time, with its fields. A field "
                "written in arguments holds for all of them. "
                + (
                    f"The answer is one table and one {CONFIRMATION_ARGUMENT}; the confirming call takes the "
                    "action and that token alone."
                    if confirmation.enforced()
                    else "The answer gives the id of what each one saved, or its error."
                )
            ),
        }
    description = f"{lead} Actions:\n" + "\n".join(lines)
    return Tool(
        name=entry.name, description=description, input_schema=schema, handler=_unused, read_only=entry.read_only
    )


def _unused(args: dict, context: dict[str, Any]) -> dict:  # pragma: no cover - areas are unwrapped by the transport
    raise JsonRpcError(INVALID_PARAMS, "An area is called through its actions.")


def listed_tools() -> list[Tool]:
    """What ``tools/list`` publishes: the standalone actions, then the tools of each area."""
    standalone = [tool for name in STANDALONE if (tool := get_tool(name))]
    return standalone + [_area_tool(entry) for entry in _PUBLISHED]


def unlisted_actions() -> list[str]:
    """Registered actions that no area and no standalone entry publishes: each must belong somewhere."""
    placed = {name for entry in _PUBLISHED for name in entry.actions} | set(STANDALONE)
    return sorted(tool.name for tool in all_tools() if tool.name not in placed)


def misplaced_actions() -> list[str]:
    """Names in ``AREAS`` that are not what their place says: an action under ``reads`` or in an
    overview that is not a registered reading one, or one under ``writes`` that is not a writing one.
    A tool that reads must never run an action that writes."""
    wrong = []
    for area in AREAS:
        reading = [*area.reads, *(name for name, _arguments in area.overview)]
        for name, read_only in [*((name, True) for name in reading), *((name, False) for name in area.writes)]:
            tool = get_tool(name)
            if tool is None or tool.read_only is not read_only:
                wrong.append(f"{area.key}: {name}")
    return wrong


def _guide(area: Area) -> dict:
    """How to work in ``area``: each action in full with the tool that runs it, and the steps of the usual requests."""
    actions = [
        {"action": name, "tool": entry.name, "description": tool.description, "arguments": tool.input_schema}
        for entry in _tools_of(area)
        for name in entry.actions
        if (tool := get_tool(name))
    ]
    how = (
        'Call the tool named beside an action with "action" set to it and its fields in "arguments". '
        f"{BRAND_ARGUMENT} goes beside action, not inside arguments."
    )
    if area.writes:
        held = confirmation.enforced()
        if held:
            how += (
                f" An action of {area.key}_write saves nothing on its first call: it returns a table to show the "
                f"user; after their yes, call again with the same action and arguments plus {CONFIRMATION_ARGUMENT}."
            )
        else:
            how += (
                f" An action of {area.key}_write saves on the call itself: before calling it, show the user a "
                "table of what it will save and wait for their yes."
            )
        at_once = [name for name in area.writes if (tool := get_tool(name)) and not tool.asks_first]
        if at_once:
            how += f" Not {', '.join(at_once)}, which completes what the user already approved" + (
                " and runs at once." if held else " and needs no table of its own."
            )
        how += (
            " To do one action several times (twenty tasks, ten ideas), make one call, not one per item: "
            f'"{BATCH_ARGUMENT}" beside action is a list with one object per item holding its fields, and a field '
            f'written in "arguments" holds for all of them (at most {BATCH_LIMIT} items).'
        )
        if held:
            how += (
                f" It returns one table for the user to approve and one {CONFIRMATION_ARGUMENT}; after their yes, "
                "call again with the action and the token alone."
            )
        how += " The answer gives each item's id, or its error when it was not saved."
    return {"how_to_call": how, "steps": list(area.steps), "actions": actions}


def help_result(area: Area) -> dict:
    """The actions of ``area`` in full and the steps of its usual requests, with nothing of a brand."""
    return text_result({"area": area.key, **_guide(area)})


def overview_result(area: Area, context: dict[str, Any]) -> dict:
    """What the brand of ``context`` has in ``area`` now, followed by what ``help_result`` answers.

    Each reading of ``area.overview`` comes with the tool, action and arguments
    that made it, so the agent knows what to call for more or with a filter. A
    reading the caller may not make (a permission it lacks) carries its error
    in place of the result: the actions the caller can use are still answered.
    """
    readings = []
    for name, arguments in area.overview:
        tool = get_tool(name)
        home = _home(name)
        if tool is None or home is None:
            continue
        reading: dict[str, Any] = {"tool": home.name, "action": name, "arguments": arguments}
        try:
            reading["result"] = json.loads(tool.handler(dict(arguments), context)["content"][0]["text"])
        except JsonRpcError as error:
            reading["error"] = error.message
        readings.append(reading)
    workspace = context.get("workspace")
    brand = {"id": str(getattr(workspace, "id", "")), "name": getattr(workspace, "name", "")}
    return text_result({"area": area.key, "brand": brand, "overview": readings, **_guide(area)})


def _named(entry: AreaTool, action: Any) -> Any:
    """The action a call means: with none named, the overview of a tool that reads and the help of one that writes."""
    if action is None or action == "":
        return OVERVIEW if entry.read_only else HELP
    return action


def _batch(entry: AreaTool, action: Any, raw: Any) -> list[dict] | None:
    """The entries a call lists in ``batch`` (a list, or the JSON text of one); None for a call that runs once."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, RecursionError):
            raw = raw.strip() or None
    if raw is None or raw == [] or action == HELP:
        return None
    if entry.read_only:
        raise JsonRpcError(INVALID_PARAMS, f"{entry.name}: {BATCH_ARGUMENT} is only taken by the tools that write.")
    if not isinstance(raw, list) or not all(isinstance(own, dict) for own in raw):
        raise JsonRpcError(
            INVALID_PARAMS,
            f"{entry.name}: {BATCH_ARGUMENT} must be a list of objects, one per run of {action}, each with its fields.",
        )
    if len(raw) > BATCH_LIMIT:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"{entry.name}: {BATCH_ARGUMENT} takes at most {BATCH_LIMIT} entries and this one has {len(raw)}. "
            "Send them as more than one batch.",
        )
    return raw


def unwrap(entry: AreaTool, arguments: dict) -> tuple[str, dict, list[dict] | None]:
    """The action a call to an area's tool names, the arguments it runs with and, for a batch, the
    entries it runs once for each (None otherwise).

    The action's fields are taken from ``arguments`` (an object, or the JSON
    text of one, as some clients send it) and from beside ``action``, where
    agents also write them, as they do ``brand_id`` and
    ``confirmation_token``; what comes beside wins. In a batch those fields
    hold for every entry, under the entry's own.
    """
    action = _named(entry, arguments.get("action"))
    if action not in entry.accepts:
        home = _home(action)
        elsewhere = f" {action} is an action of {home.name}: call that tool." if home else ""
        raise JsonRpcError(
            INVALID_PARAMS, f"{entry.name}: action must be one of {', '.join(entry.accepts)}.{elsewhere}"
        )
    inner = arguments.get("arguments") or {}
    if isinstance(inner, str):
        try:
            inner = json.loads(inner)
        except (ValueError, RecursionError):
            inner = None
    if not isinstance(inner, dict):
        raise JsonRpcError(INVALID_PARAMS, f"{entry.name}: arguments must be an object with the action's fields.")
    batch = _batch(entry, action, arguments.get(BATCH_ARGUMENT))
    beside = {key: value for key, value in arguments.items() if key not in ("action", "arguments", BATCH_ARGUMENT)}
    fields = {**inner, **beside}
    if action == OVERVIEW and set(fields) - {BRAND_ARGUMENT}:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"{entry.name}: with no action only {BRAND_ARGUMENT} is taken. To filter, or to read one item, "
            f"name the action: {', '.join(entry.actions)}.",
        )
    return action, fields, batch


def audit_name(name: Any, arguments: Any) -> str | None:
    """The name a ``tools/call`` is counted and audited under: the action an area tool runs, or
    ``<tool>:overview`` / ``<tool>:help``; None for a name that is neither an action nor an area tool."""
    entry = published(name)
    if entry is None:
        return name if isinstance(name, str) and get_tool(name) else None
    action = _named(entry, arguments.get("action") if isinstance(arguments, dict) else None)
    if action in entry.actions:
        return action
    return f"{entry.name}:{OVERVIEW if action == OVERVIEW and entry.read_only else HELP}"
