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
from apps.media_library.models import MediaAsset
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
_TASK_TAGS = {
    "type": "array",
    "items": {"type": "string"},
    "description": (
        "The tags that file the task, by name: the brand's own, which its ideas and posts share. Use the names "
        "list_tasks gives in tags when one fits, so one subject is not filed under two names; a name the brand "
        "does not have yet is created in its tag list, as an internal tag (it files, it is never published). "
        f"At most {task_services.MAX_TASK_TAGS} are kept."
    ),
}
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
            "media_asset_ids": {
                "type": "array",
                "items": _UUID,
                "minItems": 1,
                "description": (
                    "Arts of this format that are already made: ids of images or videos of the brand's media "
                    "library, one per piece in order, at most count of them. A piece that gets one is delivered "
                    "and ticked; the others wait for the designer."
                ),
            },
        },
        "required": ["format"],
        "additionalProperties": False,
    },
}
_REFERENCES = {
    "type": "array",
    "items": _UUID,
    "maxItems": task_services.MAX_REFERENCES,
    "description": (
        "Reference images for whoever makes the task's arts, shown in the task with its briefing: ids of "
        "images of the brand's media library."
    ),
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
_ITEM_OR_TEXT = {"anyOf": [{"type": "string"}, _CHECKLIST_ITEM]}
_NEW_CHECKLISTS = {
    "type": "array",
    "description": (
        "Named checklists of other to-dos: steps go here, never as a list in the description. "
        "An item is its text, or an object when it has a description, a quantity or asks for a file. "
        "items may be empty: a checklist can start with its title alone, as on the board."
    ),
    "items": {
        "type": "object",
        "properties": {"title": {"type": "string"}, "items": {"type": "array", "items": _ITEM_OR_TEXT}},
        "required": ["items"],
        "additionalProperties": False,
    },
}
_CHECKLIST_CHANGES = {
    "type": "array",
    "description": (
        "Changes to checklists the task has, one entry per checklist, named by its id from get_task: title "
        "renames it, add_items adds items to its end, delete removes it with all its items, ticked ones and "
        "its comments included (a file delivered on an item stays in the media library). delete goes alone."
    ),
    "items": {
        "type": "object",
        "properties": {
            "id": _UUID,
            "title": {"type": "string", "minLength": 1, "maxLength": 120},
            "add_items": {"type": "array", "minItems": 1, "items": _ITEM_OR_TEXT},
            "delete": {"type": "boolean"},
        },
        "required": ["id"],
        "minProperties": 2,
        "additionalProperties": False,
    },
}
_ITEM_CHANGES = {
    "type": "array",
    "description": (
        "Changes to items of the task's checklists, one entry per item, named by its id from get_task; only "
        "the fields sent change. done ticks or unticks it: ticking the first item of a task still in the "
        "board's first column moves it to the next one, the work has started. An item asked for several times "
        'is a set of numbered pieces ("Story 1/3"): text, note and count change the whole set, whichever '
        "piece is named, and lowering count removes the last pieces and renumbers the ones left (use it, not "
        "delete, to ask for fewer). An art keeps its format's name and size, and an item that asks for a file "
        "is ticked by the file delivered on it (media_asset_id), never by done. delete removes the item and goes "
        "alone; a delivered file stays in the media library."
    ),
    "items": {
        "type": "object",
        "properties": {
            "id": _UUID,
            **_ITEM_FIELDS,
            "media_asset_id": {
                "type": ["string", "null"],
                "description": (
                    "The file delivered on an item that asks for one (an art, or accepts_file): the id of an "
                    "image or video of the brand's media library, which ticks the piece named; null takes its "
                    "file off and unticks it."
                ),
            },
            "done": {"type": "boolean"},
            "delete": {"type": "boolean"},
        },
        "required": ["id"],
        "minProperties": 2,
        "additionalProperties": False,
    },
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


def _file(asset) -> dict:
    """A file of the media library as a task names it; get_media has the rest."""
    return {
        "id": str(asset.id),
        "filename": asset.filename,
        "media_type": asset.media_type,
        "width": asset.width,
        "height": asset.height,
    }


def _item(item) -> dict:
    """A checklist item. An art's ``format`` is its key in list_art_formats; ``takes_file`` says the
    item is delivered with a file, of ``width`` × ``height`` pixels when it has a size; ``file`` is the
    one delivered, ``fits_format`` false when its proportions are not the item's and null while the
    file's own size is not known (it is measured when the library processes it)."""
    delivered = None
    if item.media_asset_id:
        asset = item.media_asset
        fits = None
        if asset.width and asset.height:
            fits = creative_formats.ratio_matches(item.width or 0, item.height or 0, asset.width, asset.height)
        delivered = {**_file(asset), "fits_format": fits}
    return {
        "id": str(item.id),
        "text": item.text,
        "is_done": item.is_done,
        "format": item.format_key or None,
        "takes_file": item.takes_file,
        "width": item.width,
        "height": item.height,
        "file": delivered,
    }


def _task_detail(task) -> dict:
    """The whole task: its fields, its reference images, and its checklists with their items (``title``
    is "" for the unnamed one)."""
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
        "references": [_file(asset) for asset in task.references.all()],
        "created_by": _person(task.created_by),
        "checklists": checklists,
        "next_stages": task_services.stage_actions(task),
    }


def _get_task(context: dict[str, Any], task_id: Any) -> Task:
    task = task_services.task_detail_queryset(context["workspace"]).filter(id=_parse_uuid(task_id, "task_id")).first()
    if task is None:
        raise JsonRpcError(INVALID_PARAMS, "Task not found")
    return task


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
    columns = task_services.board_columns(
        workspace, assignee_id=assignee_id, priority=args.get("priority"), tag=args.get("tag") or None
    )
    return _wrap_text(
        {
            "columns": [{**_column(c), "tasks": [_task_summary(t) for t in c.task_list]} for c in columns],
            "members": [_person(user) for user in task_services.assignable_members(workspace)],
            "tags": task_services.tag_suggestions(workspace),
        }
    )


register_tool(
    Tool(
        name="list_tasks",
        description=(
            "The brand's task board: its columns in order with their tasks, the members to assign and the brand's "
            "tags. Call this first to learn the column ids, the member ids and the tag names the other task tools "
            "take."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "assignee_id": {**_UUID, "description": "Only the tasks of this member (an id from members)."},
                "priority": {"type": "string", "enum": Task.Priority.values},
                "tag": {"type": "string", "description": "Only the tasks carrying this tag."},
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
            "One task in full: its fields, its briefing and reference images, its column, its checklists with "
            "their items (an art item has its format and size, and its file once delivered), and next_stages, "
            "the moves the board offers from where it is (start, review, changes, done)."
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
            "with the key the arts of create_task and update_task take, its size in pixels, what it is made of "
            "(image, video, any) and whether it is a carousel. Networks the brand has accounts on come first, "
            "with those accounts. Call this before asking for arts."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        handler=_art_formats,
        read_only=True,
    )
)


def _arts(arts: list, name: str = "arts") -> list[dict]:
    """The arts a task asks for, as the argument ``name`` brings them. An unknown or repeated format is
    refused, not dropped in silence."""
    keys = [art["format"] for art in arts]
    unknown = [key for key in keys if creative_formats.get(key) is None]
    if unknown:
        raise JsonRpcError(
            INVALID_PARAMS, f"{name} has formats that do not exist: {', '.join(unknown)} (see list_art_formats)"
        )
    if len(set(keys)) != len(keys):
        raise JsonRpcError(INVALID_PARAMS, f"{name} names a format twice: ask for it once, with count")
    if len(keys) > creative_formats.MAX_ART_ITEMS:
        raise JsonRpcError(INVALID_PARAMS, f"{name} takes at most {creative_formats.MAX_ART_ITEMS} formats")
    return creative_formats.clean_art_items(arts)


_IMAGES = (MediaAsset.MediaType.IMAGE,)
_ARTS_MADE = (MediaAsset.MediaType.IMAGE, MediaAsset.MediaType.GIF, MediaAsset.MediaType.VIDEO)


def _library_files(context: dict[str, Any], ids: list, name: str, kinds: tuple = _ARTS_MADE) -> list:
    """The files of the brand's own media library that ``ids`` name, in that order, as the task board
    takes them: images for references, images and videos for arts. One that is not there, or is of
    another kind, is refused, not dropped in silence."""
    wanted = [_parse_uuid(raw, name) for raw in ids]
    files = MediaAsset.objects.filter(workspace=context["workspace"], id__in=wanted, media_type__in=kinds)
    found = {asset.id: asset for asset in files}
    missing = [str(asset_id) for asset_id in wanted if asset_id not in found]
    if missing:
        what = "images" if kinds == _IMAGES else "images or videos"
        raise JsonRpcError(
            INVALID_PARAMS,
            f"{name} has ids that are not {what} of this brand's media library: {', '.join(missing)} "
            "(see media_read: search_media)",
        )
    return [found[asset_id] for asset_id in wanted]


def _references(context: dict[str, Any], args: dict) -> list | None:
    """The ids of the images ``reference_ids`` names, or None when it was not sent."""
    if "reference_ids" not in args:
        return None
    return [asset.id for asset in _library_files(context, args["reference_ids"], "reference_ids", _IMAGES)]


def _art_files(context: dict[str, Any], arts: list, name: str) -> dict[str, list]:
    """The files each format of ``arts`` brings in ``media_asset_ids``, by format. More files than pieces is refused."""
    files = {}
    for number, art in enumerate(arts, start=1):
        ids = art.get("media_asset_ids") or []
        if len(ids) > art.get("count", 1):
            raise JsonRpcError(
                INVALID_PARAMS,
                f"{name}[{number}] brings {len(ids)} files for {art.get('count', 1)} piece(s): raise count",
            )
        if ids:
            files[art["format"]] = _library_files(context, ids, f"{name}[{number}].media_asset_ids")
    return files


def _deliver_arts(task, files: dict[str, list], actor) -> None:
    """Deliver ``files`` (_art_files) on the pieces the task asks of each format, in their order."""
    for key, assets in files.items():
        first = task.checklist.filter(format_key=key).first()
        if first:
            # The task the call works on, so the move of the first delivery is seen by the next.
            first.task = task
            task_services.deliver_arts(first, assets, actor)


def _as_posted(items: list) -> list:
    """Checklist items as the new task window posts them: an item's quantity and size
    belong to the file it asks for, so they are left out of one that asks for none."""
    return [
        {name: value for name, value in raw.items() if name in ("text", "note")}
        if isinstance(raw, dict) and not raw.get("accepts_file")
        else raw
        for raw in items
    ]


def _checklists(specs: list) -> list[dict]:
    """New named checklists, cleaned as the new task window's."""
    return task_services.clean_checklists([{**spec, "items": _as_posted(spec.get("items") or [])} for spec in specs])


def _new_task(args: dict, context: dict[str, Any]) -> tuple[dict[str, Any], list[dict], dict[str, list], list | None]:
    """What create_task was asked for, checked and looked up, with nothing saved: the task's fields as
    the services take them, the arts it asks for, the files delivered on them by format, and its
    reference images (None when not sent)."""
    _require_perm(context, _BOARD_PERMISSION)
    title = args["title"].strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    arts = _arts(args.get("arts") or [])
    files = _art_files(context, args.get("arts") or [], "arts")
    references = _references(context, args)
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
        "checklists": _checklists(args.get("checklists") or []),
    }
    return fields, arts, files, references


def _check_new_task(args: dict, context: dict[str, Any]) -> dict:
    """Refuses a task that cannot be created, and says what one gets when the call leaves it out: the
    board's first column, the usual priority and, when it asks for arts, the brand's default designer."""
    fields, arts, _files, _references = _new_task(args, context)
    workspace = context["workspace"]
    filled: dict[str, Any] = {}
    if fields["column"] is None:
        filled["column_id"] = str(task_services.ensure_columns(workspace)[0].id)
    if not args.get("priority"):
        filled["priority"] = Task.Priority.MEDIUM.value
    if arts and not fields["assignees"]:
        designers = task_services.default_art_assignees(workspace)
        if designers:
            filled["assignee_ids"] = [str(user.id) for user in designers]
    return filled


def _create_task(args: dict, context: dict[str, Any]) -> dict:
    fields, arts, files, references = _new_task(args, context)
    workspace = context["workspace"]
    actor = context["api_key"].issued_by
    with transaction.atomic():
        if arts:
            # The task board's own art request: a checklist per network, an item per piece.
            task = task_services.request_arts(
                workspace, actor, format_keys=[art["format"] for art in arts], art_items=arts, **fields
            )
        else:
            task = task_services.create_task(workspace, actor, **fields)
        if references:
            task_services.set_references(task, references)
        _deliver_arts(task, files, actor)
    return _wrap_text(_task_detail(_get_task(context, str(task.id))))


register_tool(
    Tool(
        name="create_task",
        description=(
            "Create a task on the brand's board in one call, with its tags, checklists, items and the arts it "
            "asks for. Without column_id it goes to the board's first column. "
            "The people in assignee_ids are notified. A task that asks for arts (images or videos to post) "
            "takes them in arts, never as plain checklist text: first ask the user which networks and "
            "placements the content will be posted on, unless they already said, then pick the matching "
            "formats from list_art_formats. Each format becomes an item of its network's checklist, with the "
            "format's exact size, where the designer delivers the file. Without assignee_ids, a task with arts "
            "goes to the brand's default designer, when the brand has one set (the table to approve names who "
            "gets it; with no name there, nobody does). A file the user already has is attached by its id in the "
            "brand's media library (media_read's search_media, or an upload through media_write): an art that "
            "is made, in media_asset_ids of its format; an image to guide the work, in reference_ids. Delivering an "
            "art moves the task from the board's first column to the next, as on the board."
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
                "tags": _TASK_TAGS,
                "briefing": _MARKDOWN_BRIEFING,
                "reference_ids": _REFERENCES,
                "arts": _ARTS,
                "checklists": _NEW_CHECKLISTS,
            },
            "required": ["title"],
            "additionalProperties": False,
        },
        handler=_create_task,
        check=_check_new_task,
    )
)


def _changes(args: dict, name: str, owned: set) -> list[tuple[str, Any, dict]]:
    """The entries of ``args[name]`` as ``(where, id, entry)``, each naming one of ``owned``, the ids the
    task has, and each id once. An id of another task or brand is refused: it changes nothing here."""
    changes = []
    for number, entry in enumerate(args.get(name) or [], start=1):
        where = f"{name}[{number}]"
        row_id = _parse_uuid(entry["id"], f"{where}.id")
        if row_id not in owned:
            raise JsonRpcError(INVALID_PARAMS, f"{where}.id is not of this task (see get_task)")
        if entry.get("delete") and len(entry) > 2:
            raise JsonRpcError(INVALID_PARAMS, f"{where}: delete goes alone, with only the id")
        changes.append((where, row_id, entry))
    if len({row_id for _where, row_id, _entry in changes}) != len(changes):
        raise JsonRpcError(INVALID_PARAMS, f"{name} names the same id twice: put its changes in one entry")
    return changes


def _as_left(model, row_id, task, where: str):
    """The checklist or item ``row_id`` as the earlier changes of the same call left it. One they removed
    (its checklist deleted, a lower count) is refused, which undoes the call."""
    row = model.objects.filter(id=row_id, task=task).first()
    if row is None:
        raise JsonRpcError(INVALID_PARAMS, f"{where}: another change of the same call removes it")
    # The task the call works on, so a move made by one change is seen by the next.
    row.task = task
    return row


def _new_items(raw: list, have: int = 0) -> list:
    """Items for a checklist that has ``have``, cleaned as a new task's and refused when it would pass
    what the board allows."""
    items = _checklists([{"title": "-", "items": raw}])[0]["items"]
    if have + len(items) > task_services.MAX_CHECKLIST_ITEMS:
        raise JsonRpcError(INVALID_PARAMS, f"A checklist takes at most {task_services.MAX_CHECKLIST_ITEMS} items")
    return items


def _add_arts(task, raw: list, files: dict[str, list], actor) -> None:
    arts = _arts(raw, "add_arts")
    have = set(task.checklist.exclude(format_key="").values_list("format_key", flat=True))
    again = [art["format"] for art in arts if art["format"] in have]
    if again:
        raise JsonRpcError(
            INVALID_PARAMS, f"The task already asks for {', '.join(again)}: change how many with count, in items"
        )
    task_services.add_arts(task, [art["format"] for art in arts], arts)
    _deliver_arts(task, files, actor)


def _add_checklists(task, raw: list) -> None:
    if TaskChecklist.objects.filter(task=task).count() + len(raw) > task_services.MAX_CHECKLISTS:
        raise JsonRpcError(INVALID_PARAMS, f"A task takes at most {task_services.MAX_CHECKLISTS} checklists")
    for spec in _checklists(raw):
        task_services.add_items(task, task_services.add_checklist(task, spec["title"]), spec["items"])


def _change_checklist(checklist, entry: dict, where: str) -> None:
    if "title" in entry:
        title = entry["title"].strip()
        if not title:
            raise JsonRpcError(INVALID_PARAMS, f"{where}.title must not be blank")
        checklist.title = title[:120]
        checklist.save(update_fields=["title"])
    if entry.get("add_items"):
        task_services.add_items(checklist.task, checklist, _new_items(entry["add_items"], checklist.items.count()))


def _change_item(item, entry: dict, where: str, actor, file=None) -> None:
    settings = [name for name in ("accepts_file", "width", "height") if name in entry]
    if item.is_art and ("text" in entry or settings):
        raise JsonRpcError(
            INVALID_PARAMS, f"{where}: an art keeps its format's name and size, only its note and count can change"
        )
    if "text" in entry and not entry["text"].strip():
        raise JsonRpcError(INVALID_PARAMS, f"{where}.text must not be blank")
    accepts_file = entry.get("accepts_file", item.accepts_file)
    takes_file = item.is_art or accepts_file
    if not takes_file and (entry.get("count", 1) > 1 or "width" in entry or "height" in entry):
        raise JsonRpcError(INVALID_PARAMS, f"{where}: count, width and height belong to an item that asks for a file")
    if "done" in entry and takes_file:
        # Ticking it here would mark as done a piece nobody uploaded.
        raise JsonRpcError(
            INVALID_PARAMS, f"{where}: this item is ticked by the file delivered on it (media_asset_id), not by done"
        )
    if "media_asset_id" in entry and not takes_file:
        raise JsonRpcError(
            INVALID_PARAMS, f"{where}: media_asset_id goes on an item that asks for a file (an art, or accepts_file)"
        )
    if "text" in entry or "note" in entry:
        task_services.describe_item(item, name=entry.get("text"), note=entry.get("note"))
    if settings:
        task_services.configure_item(
            item,
            accepts_file=accepts_file,
            width=entry.get("width", item.width) if accepts_file else None,
            height=entry.get("height", item.height) if accepts_file else None,
        )
    if file is not None:
        task_services.deliver_art(item, file, actor)
    elif "media_asset_id" in entry and item.media_asset_id:
        task_services.remove_art(item)
    if "done" in entry:
        task_services.set_item_done(item, entry["done"], actor)
    if "count" in entry:
        task_services.set_item_count(item, entry["count"])


def _update_task(args: dict, context: dict[str, Any]) -> dict:
    _require_perm(context, _BOARD_PERMISSION)
    task = _get_task(context, args["task_id"])
    actor = context["api_key"].issued_by
    if "title" in args and not args["title"].strip():
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    assignees = _assignees(context, args["assignee_ids"]) if "assignee_ids" in args else None
    checklists = _changes(args, "checklists", {checklist.id for checklist in task.checklists.all()})
    items = _changes(args, "items", {item.id for item in task.checklist.all()})
    references = _references(context, args)
    new_art_files = _art_files(context, args.get("add_arts") or [], "add_arts")
    item_files = {
        row_id: _library_files(context, [entry["media_asset_id"]], f"{where}.media_asset_id")[0]
        for where, row_id, entry in items
        if entry.get("media_asset_id") is not None
    }
    # One transaction: a part refused undoes the parts already written, so the task is
    # either what the user approved or what it was. What is deleted goes first, and each
    # later part is checked against what is left.
    with transaction.atomic():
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
        if references is not None:
            task_services.set_references(task, references)
        for model, entries in ((TaskChecklistItem, items), (TaskChecklist, checklists)):
            gone = [row_id for _where, row_id, entry in entries if entry.get("delete")]
            if gone:
                model.objects.filter(task=task, id__in=gone).delete()
        if args.get("add_arts"):
            _add_arts(task, args["add_arts"], new_art_files, actor)
        if args.get("add_checklists"):
            _add_checklists(task, args["add_checklists"])
        for where, row_id, entry in checklists:
            if not entry.get("delete"):
                _change_checklist(_as_left(TaskChecklist, row_id, task, where), entry, where)
        for where, row_id, entry in items:
            if not entry.get("delete"):
                item = _as_left(TaskChecklistItem, row_id, task, where)
                _change_item(item, entry, where, actor, item_files.get(row_id))
        # Last, because it notifies: nothing after it can be refused.
        if assignees is not None:
            task_services.set_assignees(task, assignees, actor)
    return _wrap_text(_task_detail(_get_task(context, str(task.id))))


register_tool(
    Tool(
        name="update_task",
        description=(
            "Change a task in one call: its fields and tags, its checklists and items, and the arts it asks for. "
            "Only what is sent changes; tags and assignee_ids replace the whole list. Put everything the user "
            "asked to change in the same call, so they approve one table; when a part is refused, nothing of "
            "the call is saved. The ids of its checklists and items come from get_task. Its description and its "
            "arts' briefing are Markdown. A file the user already has is attached by its id in the brand's "
            "media library (media_read's search_media, or an upload through media_write): an art that is made, "
            "in media_asset_id of its item or media_asset_ids of a new format; an image to guide the work, in "
            "reference_ids. To change its column use move_task."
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
                "tags": _TASK_TAGS,
                "reference_ids": {
                    **_REFERENCES,
                    "description": f"{_REFERENCES['description']} Replaces the whole list; [] takes them all off.",
                },
                "add_arts": {
                    **_ARTS,
                    "minItems": 1,
                    "description": (
                        "More arts to ask for, as create_task's arts: each format joins its network's checklist "
                        "(a new one when the task has none). Ask the user where the content will be posted, "
                        "unless they already said, and pick the formats from list_art_formats. A format the "
                        "task already asks for is refused: change how many with count, in items."
                    ),
                },
                "add_checklists": {
                    **_NEW_CHECKLISTS,
                    "minItems": 1,
                    "description": (
                        "Named checklists to add, with their items, as create_task's checklists: to-dos and "
                        "steps go in a checklist, never as a list in the description."
                    ),
                },
                "checklists": _CHECKLIST_CHANGES,
                "items": _ITEM_CHANGES,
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


def _task_to_delete(args: dict, context: dict[str, Any]) -> Task:
    _require_perm(context, _BOARD_PERMISSION)
    return _get_task(context, args["task_id"])


def _check_task_to_delete(args: dict, context: dict[str, Any]) -> None:
    """Refuses a task that cannot be deleted before any of a batch is: one wrong id deletes none of
    them, since a deleted task cannot be brought back."""
    _task_to_delete(args, context)


def _delete_task(args: dict, context: dict[str, Any]) -> dict:
    task = _task_to_delete(args, context)
    gone = {"id": str(task.id), "title": task.title, "deleted": True}
    task.delete()
    return _wrap_text(gone)


register_tool(
    Tool(
        name="delete_task",
        description=(
            "Delete a task from the board, with its checklists, their items and comments. It cannot be undone. "
            "The files attached to it stay in the brand's media library."
        ),
        input_schema={
            "type": "object",
            "properties": {"task_id": {**_UUID, "description": "A task id from list_tasks."}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
        handler=_delete_task,
        check=_check_task_to_delete,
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


def _new_idea(args: dict, context: dict[str, Any]) -> dict[str, Any]:
    """What create_idea was asked for, checked and looked up, as ``create_idea`` takes it: ``group`` is
    the column named or, with none, the board's first."""
    _require_perm(context, _BOARD_PERMISSION)
    title = args["title"].strip()
    if not title:
        raise JsonRpcError(INVALID_PARAMS, "title must not be blank")
    workspace = context["workspace"]
    if args.get("column_id"):
        group = _idea_column(context, args["column_id"])
    else:
        columns = IdeaGroup.objects.for_workspace(workspace.id).order_by("position")
        if not columns.exists():
            # An idea with no column would not show on the board.
            _idea_board(workspace)
        group = columns.first()
    return {
        "title": title,
        "description": (args.get("description") or "").strip(),
        "tags": clean_idea_tags(args.get("tags")),
        "group": group,
        "target_date": _day(args, "target_date"),
    }


def _check_new_idea(args: dict, context: dict[str, Any]) -> dict:
    """Refuses an idea that cannot be saved, and names the column one goes to when the call names none."""
    group = _new_idea(args, context)["group"]
    return {"column_id": str(group.id)} if group is not None and not args.get("column_id") else {}


def _create_idea(args: dict, context: dict[str, Any]) -> dict:
    idea = create_idea(context["workspace"], context["api_key"].issued_by, **_new_idea(args, context))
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
        check=_check_new_idea,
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
