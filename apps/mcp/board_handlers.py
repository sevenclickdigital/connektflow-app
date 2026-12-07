"""MCP tools for the two boards of a brand: the task board and the idea board.

Each tool delegates to what the web boards use (``apps.tasks.services``,
``apps.composer.services``), so a card made here is the card the team sees.
Both boards ask for ``create_posts``, reads included: it is the permission
every board action takes on the web, and the role the task board is closed
to (client) does not have it.

Every handler gets a context already narrowed to one brand by the transport
(``apps.mcp.transport._brand_context``); every lookup here is scoped to
``context["workspace"]``.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils.dateparse import parse_date

from apps.composer.models import Idea, IdeaGroup
from apps.composer.services import clean_idea_tags, create_idea, update_idea
from apps.mcp.handlers import _parse_uuid, _require_perm, _wrap_text
from apps.mcp.protocol import INVALID_PARAMS, JsonRpcError
from apps.mcp.tools import Tool, register_tool
from apps.tasks import creative_formats
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskChecklist, TaskChecklistItem, TaskColumn

_BOARD_PERMISSION = "create_posts"

_UUID = {"type": "string", "format": "uuid"}
_DAY = {"type": ["string", "null"], "description": "A day as YYYY-MM-DD, or null for none."}
_START_DATE = {
    **_DAY,
    "description": (
        "The first day of the work, as YYYY-MM-DD, or null for none: with due_date, the days the task takes "
        "on the board's calendar. One after due_date is brought back to it."
    ),
}
_TAGS = {"type": "array", "items": {"type": "string"}, "description": "At most 5 are kept."}
_POSITION = {
    "type": "integer",
    "minimum": 0,
    "description": "Place in the column, 0 being the top. Left out, the card goes to the end.",
}


_MARKDOWN_DESCRIPTION = {
    "type": "string",
    "description": (
        "What needs to be done. Markdown, shown formatted in the task (headings, lists, bold, links, quotes, "
        "code); the card on the board shows it as plain text."
    ),
}
_ARTS = {
    "type": "array",
    "description": "The arts to ask for, one entry per format.",
    "items": {
        "type": "object",
        "properties": {
            "format": {"type": "string", "description": "A format key from list_art_formats."},
            "count": {
                "type": "integer",
                "minimum": 1,
                "maximum": creative_formats.MAX_ART_COUNT,
                "description": "How many pieces: a carousel's slides, several stories. 1 when left out.",
            },
            "note": {
                "type": "string",
                "maxLength": creative_formats.MAX_ART_NOTE,
                "description": "What each piece shows.",
            },
        },
        "required": ["format"],
        "additionalProperties": False,
    },
}
_MARKDOWN_BRIEFING = {
    "type": "string",
    "description": (
        "The briefing for creating the arts: how they should be made, what they say and show. Markdown, shown "
        "formatted in the task: headings, lists, bold and links help the designer read it."
    ),
}
_ITEM_FIELDS: dict[str, Any] = {
    "text": {"type": "string", "minLength": 1, "maxLength": 255},
    "note": {
        "type": "string",
        "maxLength": task_services.MAX_ITEM_NOTE,
        "description": "What the item should be, shown under its text.",
    },
    "accepts_file": {"type": "boolean", "description": "The item is delivered with a file."},
    "count": {
        "type": "integer",
        "minimum": 1,
        "maximum": creative_formats.MAX_ART_COUNT,
        "description": "How many files, each a numbered piece. Only with accepts_file.",
    },
    "width": {"type": "integer", "minimum": 1, "description": "The file's width in pixels, with height."},
    "height": {"type": "integer", "minimum": 1},
}
_CHECKLIST_ITEM = {
    "type": "object",
    "properties": _ITEM_FIELDS,
    "required": ["text"],
    "additionalProperties": False,
}


def _day(args: dict, name: str):
    """``args[name]`` as a date, or None when it is null or blank. A value that is not a day is refused."""
    value = args.get(name)
    if not value:
        return None
    try:
        day = parse_date(str(value))
    except ValueError:
        day = None
    if day is None:
        raise JsonRpcError(INVALID_PARAMS, f"{name} must be a day as YYYY-MM-DD")
    return day


def _person(user) -> dict | None:
    return {"id": str(user.id), "name": user.display_name} if user is not None else None


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------


def _column(column) -> dict:
    return {
        "id": str(column.id),
        "name": column.display_name,
        "is_review": column.is_review,
        "is_changes_requested": column.is_changes_requested,
        "is_done": column.is_done,
    }


def _task_summary(task) -> dict:
    return {
        "id": str(task.id),
        "title": task.title,
        "description": task.description,
        "priority": task.priority,
        "start_date": task.start_date,
        "due_date": task.due_date,
        "tags": task.tags or [],
        "column_id": str(task.column_id),
        "position": task.position,
        "assignees": [_person(user) for user in task.assignees.all()],
        "idea_id": str(task.idea_id) if task.idea_id else None,
        "post_id": str(task.post_id) if task.post_id else None,
        "completed_at": task.completed_at,
    }


def _item(item) -> dict:
    """A checklist item. An art's ``format`` is its key in list_art_formats; ``takes_file`` says the
    item is delivered with a file, of ``width`` × ``height`` pixels when it has a size."""
    return {
        "id": str(item.id),
        "text": item.text,
        "is_done": item.is_done,
        "format": item.format_key or None,
        "takes_file": item.takes_file,
        "width": item.width,
        "height": item.height,
    }


def _task_detail(task) -> dict:
    """The whole task: its fields, and its checklists with their items (``title`` is "" for the unnamed one)."""
    items = list(task.checklist.all())
    checklists = [
        {
            "id": str(checklist.id),
            "title": checklist.title,
            "items": [_item(item) for item in items if item.checklist_id == checklist.id],
        }
        for checklist in task.checklists.all()
    ]
    loose = [_item(item) for item in items if item.checklist_id is None]
    if loose:
        checklists.insert(0, {"id": None, "title": "", "items": loose})
    return {
        **_task_summary(task),
        "column": _column(task.column),
        "briefing": task.briefing,
        "created_by": _person(task.created_by),
        "checklists": checklists,
        "next_stages": task_services.stage_actions(task),
    }


def _get_task(context: dict[str, Any], task_id: Any) -> Task:
    task = task_services.task_detail_queryset(context["workspace"]).filter(id=_parse_uuid(task_id, "task_id")).first()
    if task is None:
        raise JsonRpcError(INVALID_PARAMS, "Task not found")
    return task


def _get_checklist(context: dict[str, Any], checklist_id: Any) -> TaskChecklist:
    checklist = (
        TaskChecklist.objects.select_related("task")
        .filter(id=_parse_uuid(checklist_id, "checklist_id"), task__workspace=context["workspace"])
        .first()
    )
    if checklist is None:
        raise JsonRpcError(INVALID_PARAMS, "Checklist not found")
    return checklist


def _get_item(context: dict[str, Any], item_id: Any) -> TaskChecklistItem:
    item = (
        TaskChecklistItem.objects.select_related("task")
        .filter(id=_parse_uuid(item_id, "item_id"), task__workspace=context["workspace"])
        .first()
    )
    if item is None:
        raise JsonRpcError(INVALID_PARAMS, "Checklist item not found")
    return item


def _task_column(context: dict[str, Any], column_id: Any) -> TaskColumn:
    column = TaskColumn.objects.for_workspace(context["workspace"].id).filter(id=_parse_uuid(column_id, "column_id"))
    column = column.first()
    if column is None:
        raise JsonRpcError(INVALID_PARAMS, "column_id is not a column of this brand's task board (see list_tasks)")
    return column


def _assignees(context: dict[str, Any], raw_ids: list) -> list:
    """The members ``raw_ids`` name. One that cannot be given a task here is refused, not dropped in silence."""
    users = task_services.resolve_assignees(context["workspace"], raw_ids)
    if len(users) != len(set(raw_ids)):
        raise JsonRpcError(
            INVALID_PARAMS, "assignee_ids has someone who cannot be given tasks in this brand (see members)"
        )
    return users


def _list_tasks(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    workspace = context["workspace"]
    assignee_id = _parse_uuid(args["assignee_id"], "assignee_id") if args.get("assignee_id") else None
    columns = task_services.board_columns(workspace, assignee_id=assignee_id, priority=args.get("priority"))
    return _wrap_text(
        {
            "columns": [{**_column(c), "tasks": [_task_summary(t) for t in c.task_list]} for c in columns],
            "members": [_person(user) for user in task_services.assignable_members(workspace)],
        }
    )


register_tool(
    Tool(
        name="list_tasks",
        description=(
            "The brand's task board: its columns in order, each with its tasks, and the members a task can be "
            "assigned to. Call this first to learn the column ids and member ids the other task tools take."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "assignee_id": {**_UUID, "description": "Only the tasks of this member (an id from members)."},
                "priority": {"type": "string", "enum": Task.Priority.values},
            },
            "additionalProperties": False,
        },
        handler=_list_tasks,
        read_only=True,
    )
)


def _get_task_tool(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    return _wrap_text(_task_detail(_get_task(context, args["task_id"])))


register_tool(
    Tool(
        name="get_task",
        description=(
            "One task in full: its fields, its briefing, its column, its checklists with their items (an art "
            "item has its format and size), and next_stages, the moves the board offers from where it is "
            "(start, review, changes, done)."
        ),
        input_schema={
            "type": "object",
            "properties": {"task_id": _UUID},
            "required": ["task_id"],
            "additionalProperties": False,
        },
        handler=_get_task_tool,
        read_only=True,
    )
)


def _art_formats(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    return _wrap_text(
        {
            "networks": [
                {
                    "key": group["network"].key,
                    "name": str(group["network"].label),
                    "accounts": [account.display_label for account in group["accounts"]],
                    "formats": [
                        {
                            "format": fmt.key,
                            "name": str(fmt.label),
                            "width": fmt.width,
                            "height": fmt.height,
                            "ratio": fmt.ratio_label,
                            "media": fmt.media,
                            "carousel": fmt.carousel,
                        }
                        for fmt in group["formats"]
                    ],
                }
                for group in task_services.art_catalogue(context["workspace"])
            ]
        }
    )


register_tool(
    Tool(
        name="list_art_formats",
        description=(
            "The art formats a task can ask the designer for, by network, as the task board offers them: each "
            "with the key create_task's arts take, its size in pixels, what it is made of (image, video, any) "
            "and whether it is a carousel. Networks the brand has accounts on come first, with those accounts. "
            "Call this before asking for arts in create_task."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=_art_formats,
        read_only=True,
    )
)


def _arts(args: dict) -> list[dict]:
    """``arts`` as create_task takes them. An unknown or repeated format is refused, not dropped in silence."""
    arts = args.get("arts") or []
    keys = [art["format"] for art in arts]
    unknown = [key for key in keys if creative_formats.get(key) is None]
    if unknown:
        raise JsonRpcError(
            INVALID_PARAMS, f"arts has formats that do not exist: {', '.join(unknown)} (see list_art_formats)"
        )
    if len(set(keys)) != len(keys):
        raise JsonRpcError(INVALID_PARAMS, "arts names a format twice: ask for it once, with count")
    if len(keys) > creative_formats.MAX_ART_ITEMS:
        raise JsonRpcError(INVALID_PARAMS, f"arts takes at most {creative_formats.MAX_ART_ITEMS} formats")
    return creative_formats.clean_art_items(arts)


def _as_posted(items: list) -> list:
    """Checklist items as the new task window posts them: an item's quantity and size
    belong to the file it asks for, so they are left out of one that asks for none."""
    return [
        {name: value for name, value in raw.items() if name in ("text", "note")}
        if isinstance(raw, dict) and not raw.get("accepts_file")
        else raw
        for raw in items
    ]


def _checklists(args: dict) -> list[dict]:
    return [{**spec, "items": _as_posted(spec.get("items") or [])} for spec in args.get("checklists") or []]


def _create_task(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    workspace = context["workspace"]
    title = args["title"].strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    arts = _arts(args)
    fields: dict[str, Any] = {
        "title": title,
        "column": _task_column(context, args["column_id"]) if args.get("column_id") else None,
        "description": (args.get("description") or "").strip(),
        "briefing": (args.get("briefing") or "").strip(),
        "priority": args.get("priority") or Task.Priority.MEDIUM,
        "start_date": _day(args, "start_date"),
        "due_date": _day(args, "due_date"),
        "assignees": _assignees(context, args.get("assignee_ids") or []),
        "tags": args.get("tags") or [],
        "checklists": task_services.clean_checklists(_checklists(args)),
    }
    actor = context["api_key"].issued_by
    if arts:
        # The task board's own art request: a checklist per network, an item per piece.
        task = task_services.request_arts(
            workspace, actor, format_keys=[art["format"] for art in arts], art_items=arts, **fields
        )
    else:
        task = task_services.create_task(workspace, actor, **fields)
    return _wrap_text(_task_detail(_get_task(context, str(task.id))))


register_tool(
    Tool(
        name="create_task",
        description=(
            "Create a task on the brand's board. Without column_id it goes to the board's first column. "
            "The people in assignee_ids are notified. A task that asks for arts (images or videos to post) "
            "takes them in arts, never as plain checklist text: first ask the user which networks and "
            "placements the content will be posted on, unless they already said, then pick the matching "
            "formats from list_art_formats. Each format becomes an item of its network's checklist, with the "
            "format's exact size, where the designer delivers the file. Without assignee_ids, a task with arts "
            "goes to the brand's default designer."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 255},
                "description": _MARKDOWN_DESCRIPTION,
                "column_id": {**_UUID, "description": "A column id from list_tasks."},
                "priority": {"type": "string", "enum": Task.Priority.values},
                "start_date": _START_DATE,
                "due_date": _DAY,
                "assignee_ids": {"type": "array", "items": _UUID, "description": "Member ids from list_tasks."},
                "tags": _TAGS,
                "briefing": _MARKDOWN_BRIEFING,
                "arts": _ARTS,
                "checklists": {
                    "type": "array",
                    "description": (
                        "Named checklists of other to-dos: steps go here, never as a list in the description. "
                        "An item is its text, or an object when it has a description, a quantity or asks for "
                        "a file."
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "items": {"type": "array", "items": {"anyOf": [{"type": "string"}, _CHECKLIST_ITEM]}},
                        },
                        "required": ["items"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["title"],
            "additionalProperties": False,
        },
        handler=_create_task,
    )
)


def _update_task(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    task = _get_task(context, args["task_id"])
    if "title" in args and not args["title"].strip():
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    # Everything is checked before anything is written.
    assignees = _assignees(context, args["assignee_ids"]) if "assignee_ids" in args else None
    changed = task_services.apply_fields(
        task,
        title=args.get("title"),
        description=args.get("description"),
        briefing=args.get("briefing"),
        priority=args.get("priority"),
        start_date=_day(args, "start_date") if "start_date" in args else task_services.KEEP,
        due_date=_day(args, "due_date") if "due_date" in args else task_services.KEEP,
    )
    if changed:
        task.save(update_fields=[*changed, "updated_at"])
    if "tags" in args:
        task_services.set_tags(task, args["tags"])
    if assignees is not None:
        task_services.set_assignees(task, assignees, context["api_key"].issued_by)
    return _wrap_text(_task_detail(_get_task(context, str(task.id))))


register_tool(
    Tool(
        name="update_task",
        description=(
            "Change a task's fields, its description and its arts' briefing included (both Markdown). Only the "
            "fields sent change; tags and assignee_ids replace the whole list. "
            "To change its column use move_task."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _UUID,
                "title": {"type": "string", "minLength": 1, "maxLength": 255},
                "description": _MARKDOWN_DESCRIPTION,
                "briefing": _MARKDOWN_BRIEFING,
                "priority": {"type": "string", "enum": Task.Priority.values},
                "start_date": _START_DATE,
                "due_date": _DAY,
                "assignee_ids": {"type": "array", "items": _UUID, "description": "Member ids from list_tasks."},
                "tags": _TAGS,
            },
            "required": ["task_id"],
            "additionalProperties": False,
        },
        handler=_update_task,
    )
)


def _move_task(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    task = _get_task(context, args["task_id"])
    column = _task_column(context, args["column_id"])
    position = args.get("position")
    if position is None:
        position = Task.objects.filter(column=column).exclude(id=task.id).count()
    task_services.move_task(task, column, position, context["api_key"].issued_by)
    return _wrap_text(_task_detail(_get_task(context, str(task.id))))


register_tool(
    Tool(
        name="move_task",
        description=(
            "Move a task to a column of the board, or to another place in its own. Moving it into the column "
            "marked is_done completes it; moving it out reopens it."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _UUID,
                "column_id": {**_UUID, "description": "A column id from list_tasks."},
                "position": _POSITION,
            },
            "required": ["task_id", "column_id"],
            "additionalProperties": False,
        },
        handler=_move_task,
    )
)


def _set_task_item_done(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    item = _get_item(context, args["item_id"])
    if item.takes_file:
        # An art is delivered with its file, on the board: ticking it here
        # would mark as done a piece nobody uploaded.
        raise JsonRpcError(INVALID_PARAMS, "This item is an art to deliver with its file, on the task board")
    task_services.set_item_done(item, args["done"], context["api_key"].issued_by)
    return _wrap_text(_task_detail(_get_task(context, str(item.task_id))))


register_tool(
    Tool(
        name="set_task_item_done",
        description=(
            "Tick or untick one item of a task's checklist (an item id from get_task). Ticking the first item "
            "of a task still in the board's first column moves it to the next one: the work has started."
        ),
        input_schema={
            "type": "object",
            "properties": {"item_id": _UUID, "done": {"type": "boolean"}},
            "required": ["item_id", "done"],
            "additionalProperties": False,
        },
        handler=_set_task_item_done,
    )
)


_CHECKLIST_ITEMS = {
    "type": "array",
    "description": "An item is its text, or an object when it has a description, a quantity or asks for a file.",
    "items": {"anyOf": [{"type": "string"}, _CHECKLIST_ITEM]},
}


def _new_items(args: dict, task, checklist=None) -> list:
    """``items`` cleaned as a new task's, refused when the checklist would pass what the board allows."""
    items = task_services.clean_checklists([{"title": "-", "items": _as_posted(args.get("items") or [])}])[0]["items"]
    have = checklist.items.count() if checklist is not None else 0
    if have + len(items) > task_services.MAX_CHECKLIST_ITEMS:
        raise JsonRpcError(INVALID_PARAMS, f"A checklist takes at most {task_services.MAX_CHECKLIST_ITEMS} items")
    return items


def _add_task_checklist(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    task = _get_task(context, args["task_id"])
    title = args["title"].strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    if task.checklists.count() >= task_services.MAX_CHECKLISTS:
        raise JsonRpcError(INVALID_PARAMS, f"A task takes at most {task_services.MAX_CHECKLISTS} checklists")
    items = _new_items(args, task)
    with transaction.atomic():
        checklist = task_services.add_checklist(task, title)
        task_services.add_items(task, checklist, items)
    return _wrap_text(_task_detail(_get_task(context, str(task.id))))


register_tool(
    Tool(
        name="add_task_checklist",
        description=(
            "Add a named checklist to a task, with its items. To-dos and steps go in a checklist, never as a "
            "list in the task's description. For arts to deliver use add_task_arts."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "task_id": _UUID,
                "title": {"type": "string", "minLength": 1, "maxLength": 120},
                "items": _CHECKLIST_ITEMS,
            },
            "required": ["task_id", "title"],
            "additionalProperties": False,
        },
        handler=_add_task_checklist,
    )
)


def _update_task_checklist(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    checklist = _get_checklist(context, args["checklist_id"])
    title = args["title"].strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    checklist.title = title[:120]
    checklist.save(update_fields=["title"])
    return _wrap_text(_task_detail(_get_task(context, str(checklist.task_id))))


register_tool(
    Tool(
        name="update_task_checklist",
        description="Rename a checklist of a task (a checklist id from get_task).",
        input_schema={
            "type": "object",
            "properties": {"checklist_id": _UUID, "title": {"type": "string", "minLength": 1, "maxLength": 120}},
            "required": ["checklist_id", "title"],
            "additionalProperties": False,
        },
        handler=_update_task_checklist,
    )
)


def _delete_task_checklist(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    checklist = _get_checklist(context, args["checklist_id"])
    task_id = checklist.task_id
    checklist.delete()
    return _wrap_text(_task_detail(_get_task(context, str(task_id))))


register_tool(
    Tool(
        name="delete_task_checklist",
        description=(
            "Delete a checklist of a task with all its items, ticked ones and its comments included. A file "
            "delivered on an item stays in the media library."
        ),
        input_schema={
            "type": "object",
            "properties": {"checklist_id": _UUID},
            "required": ["checklist_id"],
            "additionalProperties": False,
        },
        handler=_delete_task_checklist,
    )
)


def _add_task_items(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    checklist = _get_checklist(context, args["checklist_id"])
    task_services.add_items(checklist.task, checklist, _new_items(args, checklist.task, checklist))
    return _wrap_text(_task_detail(_get_task(context, str(checklist.task_id))))


register_tool(
    Tool(
        name="add_task_items",
        description="Add items to the end of a checklist of a task (a checklist id from get_task).",
        input_schema={
            "type": "object",
            "properties": {"checklist_id": _UUID, "items": {**_CHECKLIST_ITEMS, "minItems": 1}},
            "required": ["checklist_id", "items"],
            "additionalProperties": False,
        },
        handler=_add_task_items,
    )
)


def _update_task_item(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    item = _get_item(context, args["item_id"])
    settings = [name for name in ("accepts_file", "width", "height") if name in args]
    # Everything is checked before anything is written.
    if item.is_art and ("text" in args or settings):
        raise JsonRpcError(
            INVALID_PARAMS, "An art keeps its format's name and size: only its note and count can change"
        )
    if "text" in args and not args["text"].strip():
        raise JsonRpcError(INVALID_PARAMS, "text must not be blank")
    accepts_file = args.get("accepts_file", item.accepts_file)
    if not (item.is_art or accepts_file) and (args.get("count", 1) > 1 or "width" in args or "height" in args):
        raise JsonRpcError(INVALID_PARAMS, "count, width and height belong to an item that asks for a file")
    with transaction.atomic():
        if "text" in args or "note" in args:
            task_services.describe_item(item, name=args.get("text"), note=args.get("note"))
        if settings:
            sized = accepts_file
            task_services.configure_item(
                item,
                accepts_file=accepts_file,
                width=args.get("width", item.width) if sized else None,
                height=args.get("height", item.height) if sized else None,
            )
        if "count" in args:
            task_services.set_item_count(item, args["count"])
    return _wrap_text(_task_detail(_get_task(context, str(item.task_id))))


register_tool(
    Tool(
        name="update_task_item",
        description=(
            "Change one item of a task's checklist (an item id from get_task): its text, its note (the "
            "description under it), whether it asks for a file and that file's size, and how many pieces it "
            "asks for. Only the fields sent change. An item asked for several times is a set of numbered "
            'pieces ("Story 1/3"): text, note and count change the whole set, whichever piece is named, and '
            "lowering count removes the last pieces. An art keeps its format's name and size."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "item_id": _UUID,
                **_ITEM_FIELDS,
            },
            "required": ["item_id"],
            "additionalProperties": False,
        },
        handler=_update_task_item,
    )
)


def _delete_task_item(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    item = _get_item(context, args["item_id"])
    task_id = item.task_id
    item.delete()
    return _wrap_text(_task_detail(_get_task(context, str(task_id))))


register_tool(
    Tool(
        name="delete_task_item",
        description=(
            "Delete one item of a task's checklist. To ask for fewer pieces of a numbered set, lower its count "
            "with update_task_item instead, which renumbers the ones left. A delivered file stays in the media "
            "library."
        ),
        input_schema={
            "type": "object",
            "properties": {"item_id": _UUID},
            "required": ["item_id"],
            "additionalProperties": False,
        },
        handler=_delete_task_item,
    )
)


def _add_task_arts(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    task = _get_task(context, args["task_id"])
    arts = _arts(args)
    have = {item.format_key for item in task.checklist.all() if item.format_key}
    again = [art["format"] for art in arts if art["format"] in have]
    if again:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"The task already asks for {', '.join(again)}: change how many with update_task_item's count",
        )
    task_services.add_arts(task, [art["format"] for art in arts], arts)
    return _wrap_text(_task_detail(_get_task(context, str(task.id))))


register_tool(
    Tool(
        name="add_task_arts",
        description=(
            "Ask for more arts on a task that exists: each format joins its network's checklist (a new one "
            "when the task has none), as in create_task. Ask the user where the content will be posted, "
            "unless they already said, and pick the formats from list_art_formats."
        ),
        input_schema={
            "type": "object",
            "properties": {"task_id": _UUID, "arts": {**_ARTS, "minItems": 1}},
            "required": ["task_id", "arts"],
            "additionalProperties": False,
        },
        handler=_add_task_arts,
    )
)


# ---------------------------------------------------------------------------
# Ideas
# ---------------------------------------------------------------------------


def _idea(idea) -> dict:
    return {
        "id": str(idea.id),
        "title": idea.title,
        "description": idea.description,
        "tags": idea.tags or [],
        "column_id": str(idea.group_id) if idea.group_id else None,
        "position": idea.position,
        "target_date": idea.target_date,
        "briefing": idea.briefing,
        "author": _person(idea.author),
        "post_id": str(idea.post_id) if idea.post_id else None,
        "created_at": idea.created_at,
    }


def _get_idea(context: dict[str, Any], idea_id: Any) -> Idea:
    idea = (
        Idea.objects.for_workspace(context["workspace"].id)
        .select_related("author")
        .filter(id=_parse_uuid(idea_id, "idea_id"))
        .first()
    )
    if idea is None:
        raise JsonRpcError(INVALID_PARAMS, "Idea not found")
    return idea


def _idea_column(context: dict[str, Any], column_id: Any) -> IdeaGroup:
    group = IdeaGroup.objects.for_workspace(context["workspace"].id).filter(id=_parse_uuid(column_id, "column_id"))
    group = group.first()
    if group is None:
        raise JsonRpcError(INVALID_PARAMS, "column_id is not a column of this brand's idea board (see list_ideas)")
    return group


def _idea_board(workspace, tag=None):
    """The idea board as the web page reads it: ``(columns, tags)``.

    The page's own reader, because it is also what gives a brand that never
    opened the board the columns it starts with.
    """
    from apps.composer.views import _idea_columns

    return _idea_columns(workspace, tag)


def _list_ideas(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    columns, tags = _idea_board(context["workspace"], args.get("tag") or None)
    return _wrap_text(
        {
            "columns": [
                {"id": column["id"], "name": str(column["label"]), "ideas": [_idea(idea) for idea in column["ideas"]]}
                for column in columns
            ],
            "tags": tags,
        }
    )


register_tool(
    Tool(
        name="list_ideas",
        description=(
            "The brand's idea board: its columns in order, each with its ideas, and the brand's tags. "
            "Call this first to learn the column ids the other idea tools take."
        ),
        input_schema={
            "type": "object",
            "properties": {"tag": {"type": "string", "description": "Only the ideas carrying this tag."}},
            "additionalProperties": False,
        },
        handler=_list_ideas,
        read_only=True,
    )
)


def _get_idea_tool(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    return _wrap_text(_idea(_get_idea(context, args["idea_id"])))


register_tool(
    Tool(
        name="get_idea",
        description="One idea of the brand's idea board.",
        input_schema={
            "type": "object",
            "properties": {"idea_id": _UUID},
            "required": ["idea_id"],
            "additionalProperties": False,
        },
        handler=_get_idea_tool,
        read_only=True,
    )
)


def _create_idea(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    title = args["title"].strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    workspace = context["workspace"]
    if not args.get("column_id") and not IdeaGroup.objects.for_workspace(workspace.id).exists():
        # An idea with no column would not show on the board.
        _idea_board(workspace)
    idea = create_idea(
        workspace,
        context["api_key"].issued_by,
        title=title,
        description=(args.get("description") or "").strip(),
        tags=clean_idea_tags(args.get("tags")),
        group=_idea_column(context, args["column_id"]) if args.get("column_id") else None,
        target_date=_day(args, "target_date"),
    )
    return _wrap_text(_idea(_get_idea(context, str(idea.id))))


register_tool(
    Tool(
        name="create_idea",
        description=(
            "Save an idea on the brand's idea board. Without column_id it goes to the board's first column. "
            "target_date is the day the content is meant for."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 255},
                "description": {"type": "string"},
                "column_id": {**_UUID, "description": "A column id from list_ideas."},
                "tags": _TAGS,
                "target_date": _DAY,
            },
            "required": ["title"],
            "additionalProperties": False,
        },
        handler=_create_idea,
    )
)


def _update_idea(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    idea = _get_idea(context, args["idea_id"])
    if "title" in args and not args["title"].strip():
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    changes: dict[str, Any] = {name: args[name] for name in ("title", "description") if name in args}
    if "tags" in args:
        changes["tags"] = clean_idea_tags(args["tags"])
    if "target_date" in args:
        changes["target_date"] = _day(args, "target_date")
    update_idea(idea, **changes)
    return _wrap_text(_idea(_get_idea(context, str(idea.id))))


register_tool(
    Tool(
        name="update_idea",
        description=(
            "Change an idea's fields. Only the fields sent change; tags replace the whole list. "
            "To change its column use move_idea."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "idea_id": _UUID,
                "title": {"type": "string", "minLength": 1, "maxLength": 255},
                "description": {"type": "string"},
                "tags": _TAGS,
                "target_date": _DAY,
            },
            "required": ["idea_id"],
            "additionalProperties": False,
        },
        handler=_update_idea,
    )
)


def _move_idea(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    idea = _get_idea(context, args["idea_id"])
    group = _idea_column(context, args["column_id"])
    position = args.get("position")
    if position is None:
        position = Idea.objects.filter(group=group).exclude(id=idea.id).count()
    update_idea(idea, group=group, position=position)
    return _wrap_text(_idea(_get_idea(context, str(idea.id))))


register_tool(
    Tool(
        name="move_idea",
        description="Move an idea to a column of the idea board, or to another place in its own.",
        input_schema={
            "type": "object",
            "properties": {
                "idea_id": _UUID,
                "column_id": {**_UUID, "description": "A column id from list_ideas."},
                "position": _POSITION,
            },
            "required": ["idea_id", "column_id"],
            "additionalProperties": False,
        },
        handler=_move_idea,
    )
)
