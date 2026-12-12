"""Business rules of the task board. Views parse input and call these."""

from __future__ import annotations

import calendar
import re
import uuid
from datetime import date

from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, Max, Prefetch, Q
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import override

from apps.members.models import WorkspaceMembership

from . import creative_formats
from .models import DEFAULT_COLUMN_NAMES, Task, TaskChecklist, TaskChecklistItem, TaskColumn, TaskComment


def ensure_columns(workspace) -> list[TaskColumn]:
    """The board's columns, seeding the default five the first time.

    Column names are data (users rename them), so they are written once, in
    the site's language rather than that of whoever happens to open the board
    first, which would leave a Portuguese team with English columns.
    """
    columns = list(TaskColumn.objects.for_workspace(workspace.id))
    if columns:
        return columns
    tone = TaskColumn.Tone
    with override(settings.LANGUAGE_CODE):
        defaults = [
            (str(name), colour, review, changes, done)
            for name, (colour, review, changes, done) in zip(
                DEFAULT_COLUMN_NAMES,
                [
                    (tone.BRAND, False, False, False),
                    (tone.INFO, False, False, False),
                    (tone.WARNING, True, False, False),
                    (tone.ERROR, False, True, False),
                    (tone.SUCCESS, False, False, True),
                ],
                strict=True,
            )
        ]
    return [
        TaskColumn.objects.create(
            workspace=workspace,
            name=name,
            tone=colour,
            position=pos,
            is_review=review,
            is_changes_requested=changes,
            is_done=done,
        )
        for pos, (name, colour, review, changes, done) in enumerate(defaults)
    ]


def create_column(workspace, name, *, after=None) -> TaskColumn:
    """A new column named ``name``, right after ``after`` (a column of this board), or at the end.

    The columns to its right move one place along so the order stays a plain 0..n sequence.
    """
    columns = ensure_columns(workspace)
    index = next((i + 1 for i, c in enumerate(columns) if after is not None and c.pk == after.pk), len(columns))
    with transaction.atomic():
        column = TaskColumn(workspace=workspace, name=name[:100])
        columns.insert(index, column)
        for position, item in enumerate(columns):
            item.position = position
        column.save()
        TaskColumn.objects.bulk_update([c for c in columns if c.pk != column.pk], ["position"])
    return column


def media_folder(workspace):
    """The media library folder the task board files its uploads in ("Tasks")."""
    from apps.media_library.services import system_folder

    return system_folder(workspace, "tasks")


def delete_column(column, actor) -> TaskColumn | None:
    """Delete ``column``; its tasks go, in order, to the end of the column beside it.

    The neighbour is the column on its left, or on its right when it is the
    first. Returns that column, or None when the column was the board's only
    one (nothing is deleted then: the board needs a column).
    """
    columns = list(TaskColumn.objects.for_workspace(column.workspace_id))
    others = [c for c in columns if c.pk != column.pk]
    if not others:
        return None
    index = next(i for i, c in enumerate(columns) if c.pk == column.pk)
    target = columns[index - 1] if index > 0 else others[0]
    with transaction.atomic():
        for task in Task.objects.filter(column=column).order_by("position", "-created_at"):
            move_task(task, target, _next_position(target), actor)
        column.delete()
    return target


def assignable_members(workspace):
    """Users who can be made responsible for a task: members who can create content."""
    memberships = (
        WorkspaceMembership.objects.filter(workspace=workspace, user__is_active=True)
        .select_related("user", "custom_role")
        .order_by("user__name", "user__email")
    )
    return [m.user for m in memberships if m.effective_permissions.get("create_posts")]


MAX_TASK_TAGS = 5  # networks ignore hashtags past about five (as composer.services.MAX_IDEA_TAGS)
MAX_TAG_LENGTH = 50


def clean_tags(raw) -> list[str]:
    """Tag names as typed: trimmed, without a leading "#", no blanks or repeats, at most MAX_TASK_TAGS."""
    tags: list[str] = []
    for value in raw:
        name = str(value).strip().lstrip("#").strip()[:MAX_TAG_LENGTH]
        if name and name not in tags:
            tags.append(name)
    return tags[:MAX_TASK_TAGS]


def tag_suggestions(workspace) -> list[str]:
    """The brand's saved tags (shared with ideas and posts), by name."""
    from apps.composer.models import Tag

    return list(Tag.objects.for_workspace(workspace.id).order_by("name").values_list("name", flat=True))


def set_tags(task, raw) -> None:
    """Replace the task's tags, saving new names in the brand's tag list."""
    from apps.composer.services import ensure_tags

    task.tags = clean_tags(raw)
    task.save(update_fields=["tags", "updated_at"])
    ensure_tags(task.workspace, task.tags)


MAX_CHECKLISTS = 10
MAX_CHECKLIST_ITEMS = 50
MAX_ITEM_NOTE = 200


def clean_checklists(raw) -> list[dict]:
    """Named checklists as posted (a list of ``{"title", "items"}``), trimmed and capped.

    An item is its text, or ``{"text", "note", "count", "accepts_file", "width", "height"}``
    when it has a note, a count or settings (the new task window's gear; the size cleaned by
    clean_item_size). A count above one becomes that many numbered items, "Text 1/3", as an
    art asked for several times (_art_checklists), sharing the item's settings; a note (what
    the item should be, up to MAX_ITEM_NOTE) ends the item's text, "Text 1/3 — note", as an
    art's does.
    A checklist without a title keeps a numbered "Checklist N"; one without items is kept
    (the team fills it later). Anything that isn't that shape is dropped.
    """
    checklists: list[dict] = []
    for spec in raw if isinstance(raw, list) else []:
        if not isinstance(spec, dict):
            continue
        items = [item for raw_item in spec.get("items") or [] for item in _clean_items(raw_item)]
        title = str(spec.get("title") or "").strip()[:120] or _("Checklist %(number)s") % {
            "number": len(checklists) + 1
        }
        checklists.append({"title": title, "items": items[:MAX_CHECKLIST_ITEMS]})
    return checklists[:MAX_CHECKLISTS]


def _clean_items(raw) -> list:
    """One posted item as the items it becomes: none when blank, ``count`` numbered copies
    when it asks for more than one (capped at creative_formats.MAX_ART_COUNT), each ending
    with the item's note when it has one."""
    item = _clean_item(raw)
    if not item:
        return []
    note = ""
    try:
        count = int(raw.get("count", 1)) if isinstance(raw, dict) else 1
    except (TypeError, ValueError):
        count = 1
    if isinstance(raw, dict):
        note = " ".join(str(raw.get("note") or "").split())[:MAX_ITEM_NOTE]
    count = max(1, min(creative_formats.MAX_ART_COUNT, count))
    name = item["text"] if isinstance(item, dict) else item
    copies = []
    for number in range(1, count + 1):
        base = name if count == 1 else f"{name} {number}/{count}"
        text = (f"{base} — {note}" if note else base)[:255]
        copies.append({**item, "text": text} if isinstance(item, dict) else text)
    return copies


def _clean_item(raw):
    """One posted checklist item (clean_checklists): its text, or a dict with its settings."""
    if isinstance(raw, str | int):
        return str(raw).strip()[:255]
    if not isinstance(raw, dict):
        return ""
    text = str(raw.get("text") or "").strip()[:255]
    if not text:
        return ""
    width, height = clean_item_size(raw.get("width"), raw.get("height"))
    accepts_file = bool(raw.get("accepts_file"))
    if not (accepts_file or width):
        return text
    return {"text": text, "accepts_file": accepts_file, "width": width, "height": height}


def add_checklist(task, title) -> TaskChecklist:
    top = task.checklists.aggregate(top=Max("position"))["top"]
    return TaskChecklist.objects.create(task=task, title=title.strip()[:120], position=0 if top is None else top + 1)


def add_item(task, text, checklist=None) -> TaskChecklistItem:
    """A to-do at the end of the task's items, in ``checklist`` (one of the task's) or outside any."""
    top = task.checklist.aggregate(top=Max("position"))["top"]
    return TaskChecklistItem.objects.create(
        task=task, checklist=checklist, text=text.strip()[:255], position=0 if top is None else top + 1
    )


def add_items(task, checklist, items) -> int:
    """Several to-dos at the end of the task's items, in ``checklist`` (one of the task's):
    each its text, or a dict of ``TaskChecklistItem`` fields (what clean_checklists and
    _art_checklists make). Returns how many."""
    top = task.checklist.aggregate(top=Max("position"))["top"]
    start = 0 if top is None else top + 1
    rows = TaskChecklistItem.objects.bulk_create(
        TaskChecklistItem(
            task=task,
            checklist=checklist,
            position=start + offset,
            **(item if isinstance(item, dict) else {"text": item}),
        )
        for offset, item in enumerate(items)
    )
    return len(rows)


def checklist_groups(task, items) -> list[dict]:
    """The task's items for its window: the untitled ones first (when there are any or no
    named checklist), then each named checklist with its own, each with how many are done.
    A set (_art_runs) also names its first piece still waiting for a file (``free``, None
    when every piece has one): where a delivery of several files starts (deliver_arts).
    """
    named = list(task.checklists.all())
    loose = [i for i in items if i.checklist_id is None]
    groups: list[dict] = []
    if loose or not named:
        groups.append({"checklist": None, "items": loose})
    for checklist in named:
        groups.append({"checklist": checklist, "items": [i for i in items if i.checklist_id == checklist.pk]})
    for group in groups:
        group["done"] = sum(1 for i in group["items"] if i.is_done)
        group["rows"] = _art_runs(group["items"])
        for row in group["rows"]:
            if "set" in row:
                pieces = (entry["item"] for entry in row["set"]["entries"])
                row["set"]["free"] = next((p for p in pieces if p.takes_file and not p.media_asset_id), None)
    return groups


_NUMBERED = re.compile(r"^(?P<name>.+) (?P<number>\d+)/(?P<total>\d+)$")


def _run_key(item):
    """What makes ``item`` part of a set (_art_runs): its art format, or for a plain item the
    name and total of a numbered copy ("Text 2/3", or "Text 2/3 — note"; clean_checklists);
    None when neither."""
    if item.format_key:
        return ("format", item.format_key)
    match = _NUMBERED.match(item.text.partition(" — ")[0])
    return ("copy", match["name"], match["total"]) if match else None


def _art_runs(items) -> list[dict]:
    """A checklist's items as its window lists them: a run of two or more items of the
    same art format in a row (a format asked for n times, ``_art_checklists``: "Portrait
    post 1/6 — note", …), or numbered copies of one plain item ("Text 1/3", …), as one set,
    ``{"set": {"label", "note", "width", "height", "done", "entries": [{"item", "label"}]}}``,
    its name and note shown once and each item by its number; any other item alone,
    ``{"item", "name", "note"}`` (its text split at " — "). An item renamed since keeps its
    text."""
    rows: list[dict] = []
    run: list = []

    def flush():
        if len(run) > 1:
            key = _run_key(run[0])
            if key and key[0] == "copy":
                name = key[1]
            else:
                fmt = creative_formats.get(run[0].format_key)
                name = str(fmt.label) if fmt else ""
            notes = {item.text.partition(" — ")[2] for item in run}
            note = notes.pop() if len(notes) == 1 else ""
            entries = []
            for item in run:
                short = item.text
                if note and short.endswith(f" — {note}"):
                    short = short[: -len(f" — {note}")]
                if name and short.startswith(f"{name} "):
                    short = short[len(name) + 1 :]
                entries.append({"item": item, "label": short})
            rows.append(
                {
                    "set": {
                        "label": name,
                        "note": note,
                        "width": run[0].width,
                        "height": run[0].height,
                        "done": sum(1 for item in run if item.is_done),
                        "entries": entries,
                    }
                }
            )
        else:
            for item in run:
                name, _sep, note = item.text.partition(" — ")
                rows.append({"item": item, "name": name, "note": note})
        run.clear()

    for item in items:
        key = _run_key(item)
        if run and key is not None and key == _run_key(run[-1]):
            run.append(item)
            continue
        flush()
        run.append(item)
    flush()
    return rows


MAX_ITEM_SIDE = 10000


def clean_item_size(width, height) -> tuple[int | None, int | None]:
    """An item's file size as typed: both sides positive whole pixels up to MAX_ITEM_SIDE,
    or (None, None) when either side is missing or isn't one."""

    def side(value):
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            return None
        return number if 0 < number <= MAX_ITEM_SIDE else None

    width, height = side(width), side(height)
    return (width, height) if width and height else (None, None)


def configure_item(item, *, accepts_file, width, height) -> None:
    """The item's settings: whether it asks for a file, and the size that file should have."""
    item.accepts_file = bool(accepts_file)
    item.width, item.height = clean_item_size(width, height)
    item.save(update_fields=["accepts_file", "width", "height"])


def _item_run(item) -> tuple[list, str, str]:
    """The set ``item`` belongs to in its checklist (_art_runs: a format asked for several
    times, or numbered copies "Text 1/3"; the item alone otherwise), with the name and the
    note its items share."""
    siblings = list(item.task.checklist.filter(checklist_id=item.checklist_id))
    for row in _art_runs(siblings):
        if "set" in row and any(entry["item"].pk == item.pk for entry in row["set"]["entries"]):
            run = [entry["item"] for entry in row["set"]["entries"]]
            return run, row["set"]["label"] or run[0].text, row["set"]["note"]
    name, _sep, note = item.text.partition(" — ")
    if not item.format_key and (match := _NUMBERED.match(name)):
        name = match["name"]
    return [item], name, note


@transaction.atomic
def describe_item(item, *, name=None, note=None) -> None:
    """The item's title and description (typed in place while editing), for every item of the set it belongs to (_item_run): the
    description ends each text, "Text 1/3 — note". None keeps what the item has; an art item
    keeps its format's name, and so does a blank ``name``."""
    run, old_name, old_note = _item_run(item)
    name = " ".join(str(name or "").split())[:255]
    note = old_note if note is None else " ".join(str(note).split())[:MAX_ITEM_NOTE]
    renamed = bool(name) and not item.format_key and name != old_name
    for number, piece in enumerate(run, start=1):
        base = piece.text.partition(" — ")[0]
        if renamed:
            base = name if len(run) == 1 else f"{name} {number}/{len(run)}"
        text = (f"{base} — {note}" if note else base)[:255]
        if piece.text != text:
            piece.text = text
            piece.save(update_fields=["text"])


@transaction.atomic
def set_item_count(item, count) -> None:
    """Ask for ``count`` of ``item`` (1 to creative_formats.MAX_ART_COUNT), as the new task
    window's "× n" does: the set it belongs to (_art_runs: the item alone, a format asked for
    several times, or numbered copies "Text 1/3") is renumbered, new copies sharing its
    settings join right after it and the last ones go (a delivered file stays in the media
    library)."""
    try:
        count = int(count)
    except (TypeError, ValueError):
        return
    count = max(1, min(creative_formats.MAX_ART_COUNT, count))
    run, name, note = _item_run(item)
    if count == len(run) and len(run) > 1:
        return

    def text(number):
        base = name if count == 1 else f"{name} {number}/{count}"
        return (f"{base} — {note}" if note else base)[:255]

    for gone in run[count:]:
        gone.delete()
    kept = run[:count]
    for number, piece in enumerate(kept, start=1):
        if piece.text != text(number):
            piece.text = text(number)
            piece.save(update_fields=["text"])
    extra = count - len(kept)
    if extra:
        last = kept[-1]
        item.task.checklist.filter(position__gt=last.position).update(position=F("position") + extra)
        TaskChecklistItem.objects.bulk_create(
            TaskChecklistItem(
                task=last.task,
                checklist=last.checklist,
                text=text(len(kept) + offset),
                position=last.position + offset,
                format_key=last.format_key,
                accepts_file=last.accepts_file,
                width=last.width,
                height=last.height,
            )
            for offset in range(1, extra + 1)
        )


@transaction.atomic
def reorder_set(item, ordered_ids) -> bool:
    """Put the pieces of the set ``item`` belongs to (_item_run) in the order of
    ``ordered_ids`` (the id of every piece, once): each takes the place another had among the
    task's items, with all it carries (its file, its tick, its own size), and the numbers in
    their texts follow ("Portrait post 2/7"). False, changing nothing, when the ids are not
    exactly the set's."""
    run = _item_run(item)[0]
    pieces = {str(piece.pk): piece for piece in run}
    wanted = [str(value) for value in ordered_ids]
    if len(run) < 2 or len(wanted) != len(run) or set(wanted) != set(pieces):
        return False
    for number, key in enumerate(wanted, start=1):
        piece = pieces[key]
        base, separator, note = piece.text.partition(" — ")
        if match := _NUMBERED.match(base):
            piece.text = f"{match['name']} {number}/{len(run)}{separator}{note}"[:255]
    # Every item of the task is numbered again rather than the set's own places shuffled:
    # items made with the same position would keep their order by id whatever the set asks.
    moved = iter(pieces[key] for key in wanted)
    ordered = [next(moved) if str(row.pk) in pieces else row for row in item.task.checklist.all()]
    for position, row in enumerate(ordered):
        row.position = position
    TaskChecklistItem.objects.bulk_update(ordered, ["position"])
    TaskChecklistItem.objects.bulk_update(run, ["text"])
    return True


MAX_REFERENCES = 10


def set_references(task, asset_ids) -> None:
    """The art request's reference images: the workspace's images among ``asset_ids``, in
    the order given, up to MAX_REFERENCES; ids of other workspaces or files are dropped."""
    from apps.media_library.models import MediaAsset

    wanted = []
    for raw in asset_ids:
        try:
            value = str(uuid.UUID(str(raw)))
        except ValueError:
            continue
        if value not in wanted:
            wanted.append(value)
    found = MediaAsset.objects.filter(
        workspace=task.workspace, media_type=MediaAsset.MediaType.IMAGE, id__in=wanted[:MAX_REFERENCES]
    ).values_list("id", flat=True)
    task.references.set(list(found))


class CommentNotAllowedError(Exception):
    """Comments are written while the task is in review."""


def add_comment(checklist, author, body):
    """A comment on one of a task's checklists, while the task is in review; the body is
    trimmed and capped (TaskComment.MAX_LENGTH). Returns it, or None when it was blank."""
    if not checklist.task.column.is_review:
        raise CommentNotAllowedError
    body = (body or "").strip()[: TaskComment.MAX_LENGTH]
    if not body:
        return None
    return TaskComment.objects.create(checklist=checklist, author=author, body=body)


def resolve_assignees(workspace, raw_ids) -> list:
    """Keep only ids of users who may be assigned in this workspace."""
    wanted = {str(i) for i in raw_ids if i}
    return [u for u in assignable_members(workspace) if str(u.pk) in wanted]


def _board_tasks(workspace, *, assignee_id=None, priority=None, tag=None):
    """The brand's tasks as the board draws them, kanban or calendar: filtered by who is
    responsible, by priority and by a tag they carry, with checklist progress and assignees."""
    tasks = (
        Task.objects.for_workspace(workspace.id)
        .select_related("idea")
        .prefetch_related("assignees")
        .annotate(
            items_total=Count("checklist", distinct=True),
            items_done=Count("checklist", filter=Q(checklist__is_done=True), distinct=True),
        )
        .order_by("position", "-created_at")
    )
    if assignee_id:
        tasks = tasks.filter(assignees__id=assignee_id)
    if priority in Task.Priority.values:
        tasks = tasks.filter(priority=priority)
    if tag:
        from apps.composer.models import any_tag_q

        tasks = tasks.filter(any_tag_q([tag]))
    return tasks


def board_columns(workspace, *, assignee_id=None, priority=None, tag=None):
    """Columns with their (filtered) tasks, checklist progress and assignees."""
    columns = ensure_columns(workspace)
    by_column: dict = {c.id: [] for c in columns}
    for task in _board_tasks(workspace, assignee_id=assignee_id, priority=priority, tag=tag):
        by_column.setdefault(task.column_id, []).append(task)
    for column in columns:
        column.task_list = by_column.get(column.id, [])
    return columns


def task_period(task) -> tuple[date, date] | None:
    """The days a task takes on the calendar, first and last: from its start date to its
    due date, or the one of them it has. None for a task without any date."""
    last = task.due_date or task.start_date
    if last is None:
        return None
    return min(task.start_date or last, last), last


def board_calendar(workspace, month, *, assignee_id=None, priority=None, tag=None) -> dict:
    """The board as a calendar of ``month`` (any day of it), with the board's own filters.

    ``weeks``: the month's weeks, Monday first, each ``{"days", "bars", "rows"}``.
    ``days`` are the week's seven dates; ``bars`` are the tasks crossing the week, each
    ``{"task", "column", "span", "lane", "since", "until", "starts", "ends"}``: the grid
    column (1 to 7) the bar begins at, how many days it covers in this week, the row it
    sits in (0 is the top one, bars never overlap), the task's first and last day, and
    whether it really starts and ends in this week or goes on from or to another.
    ``rows`` are the lanes the week needs, as a range.

    ``undated``: the open tasks without any date, which no day can hold.
    ``tasks``: the dated tasks shown on the month, each once (a bar can repeat a task
    from week to week).
    """
    month_weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(month.year, month.month)
    tasks = _board_tasks(workspace, assignee_id=assignee_id, priority=priority, tag=tag).select_related("column")
    dated = tasks.annotate(
        period_start=Coalesce("start_date", "due_date"), period_end=Coalesce("due_date", "start_date")
    ).filter(period_start__lte=month_weeks[-1][-1], period_end__gte=month_weeks[0][0])
    periods = [(period, task) for task in dated if (period := task_period(task))]
    # By first day and, among those of a day, the longer first: they take the top rows
    # and the short ones fill in below.
    periods.sort(key=lambda entry: (entry[0][0], entry[0][0] - entry[0][1]))
    weeks = []
    for days in month_weeks:
        monday, sunday = days[0], days[-1]
        bars: list[dict] = []
        taken: list[date] = []  # per lane, the last day already covered
        for (start, end), task in periods:
            if start > sunday or end < monday:
                continue
            first, last = max(start, monday), min(end, sunday)
            lane = next((index for index, until in enumerate(taken) if until < first), len(taken))
            if lane == len(taken):
                taken.append(last)
            else:
                taken[lane] = last
            bars.append(
                {
                    "task": task,
                    "column": (first - monday).days + 1,
                    "span": (last - first).days + 1,
                    "lane": lane,
                    "since": start,
                    "until": end,
                    "starts": start >= monday,
                    "ends": end <= sunday,
                }
            )
        weeks.append({"days": days, "bars": bars, "rows": range(len(taken))})
    undated = tasks.filter(start_date__isnull=True, due_date__isnull=True, column__is_done=False)
    return {"weeks": weeks, "undated": list(undated), "tasks": [task for _, task in periods]}


def task_detail_queryset(workspace):
    return (
        Task.objects.for_workspace(workspace.id)
        .select_related("column", "idea", "post", "calendar_event", "created_by")
        .prefetch_related(
            "assignees",
            "references",
            Prefetch(
                "checklists",
                queryset=TaskChecklist.objects.prefetch_related(
                    Prefetch("comments", queryset=TaskComment.objects.select_related("author"))
                ),
            ),
            Prefetch("checklist", queryset=TaskChecklistItem.objects.select_related("media_asset", "done_by")),
        )
    )


#: "Leave this field as it is", where None already means "clear it".
KEEP = object()


def apply_fields(
    task, *, title=None, description=None, briefing=None, priority=None, start_date=KEEP, due_date=KEEP
) -> list[str]:
    """Write the task's plain fields that were given and return their names; the caller saves.

    A blank title and a priority that is not one are ignored, so the task
    keeps what it had. ``start_date`` and ``due_date`` take a date or None (no date); a
    start date left after the due date is brought back to it.
    """
    changed = []
    if title is not None and title.strip():
        task.title = title.strip()[:255]
        changed.append("title")
    if description is not None:
        task.description = description.strip()
        changed.append("description")
    if briefing is not None:
        task.briefing = briefing.strip()
        changed.append("briefing")
    if priority in Task.Priority.values:
        task.priority = priority
        changed.append("priority")
    if start_date is not KEEP:
        task.start_date = start_date
        changed.append("start_date")
    if due_date is not KEEP:
        task.due_date = due_date
        changed.append("due_date")
    if task.start_date and task.due_date and task.start_date > task.due_date:
        task.start_date = task.due_date
        changed.append("start_date")
    return list(dict.fromkeys(changed))


def _next_position(column) -> int:
    top = Task.objects.filter(column=column).aggregate(top=Max("position"))["top"]
    return 0 if top is None else top + 1


@transaction.atomic
def create_task(
    workspace,
    actor,
    *,
    title,
    column=None,
    description="",
    briefing="",
    post_caption="",
    channel_formats=None,
    priority=Task.Priority.MEDIUM,
    start_date=None,
    due_date=None,
    assignees=(),
    tags=(),
    checklists=(),
    idea=None,
    calendar_event=None,
    items=(),
) -> Task:
    """Create a task at the bottom of ``column`` (the first column by default).

    ``items`` are dicts of ``TaskChecklistItem`` fields, in order, outside any named
    checklist; ``checklists`` are ``{"title", "items": [text, …]}`` (clean_checklists).
    ``channel_formats`` are the post's channels, already cleaned
    (``composer.services.clean_channel_formats``). A ``start_date`` after the
    ``due_date`` becomes the due date.
    """
    column = column or ensure_columns(workspace)[0]
    task = Task.objects.create(
        workspace=workspace,
        column=column,
        position=_next_position(column),
        title=title[:255],
        description=description,
        briefing=briefing,
        post_caption=post_caption,
        channel_formats=channel_formats or {},
        priority=priority,
        start_date=min(start_date, due_date) if start_date and due_date else start_date,
        due_date=due_date,
        tags=clean_tags(tags),
        created_by=actor,
        idea=idea,
        calendar_event=calendar_event,
        completed_at=timezone.now() if column.is_done else None,
    )
    rows = [TaskChecklistItem(task=task, position=pos, **item) for pos, item in enumerate(items)]
    for index, spec in enumerate(checklists):
        checklist = TaskChecklist.objects.create(task=task, title=spec["title"], position=index)
        # An item is its text, or a dict of TaskChecklistItem fields (an art item's format and size).
        rows += [
            TaskChecklistItem(
                task=task,
                checklist=checklist,
                position=len(rows) + offset,
                **(item if isinstance(item, dict) else {"text": item}),
            )
            for offset, item in enumerate(spec["items"])
        ]
    TaskChecklistItem.objects.bulk_create(rows)
    if task.tags:
        from apps.composer.services import ensure_tags

        ensure_tags(workspace, task.tags)
    if assignees:
        task.assignees.set(assignees)
        transaction.on_commit(lambda: notify_assigned(task, assignees, actor))
    return task


def set_assignees(task, users, actor) -> None:
    """Replace who is responsible; only the newly added people are notified."""
    before = set(task.assignees.values_list("pk", flat=True))
    task.assignees.set(users)
    added = [u for u in users if u.pk not in before]
    if added:
        notify_assigned(task, added, actor)


@transaction.atomic
def move_task(task, column, position, actor) -> None:
    """Put ``task`` at ``position`` of ``column`` and renumber that column."""
    moved_column = task.column_id != column.id
    siblings = list(Task.objects.filter(column=column).exclude(pk=task.pk).order_by("position", "-created_at"))
    position = max(0, min(position, len(siblings)))
    siblings.insert(position, task)
    for index, sibling in enumerate(siblings):
        sibling.position = index
    task.column = column
    if moved_column:
        task.completed_at = timezone.now() if column.is_done else None
    Task.objects.bulk_update([t for t in siblings if t.pk != task.pk], ["position"])
    task.save(update_fields=["column", "position", "completed_at", "updated_at"])


def set_item_done(item, done, actor) -> None:
    item.is_done = done
    item.done_by = actor if done else None
    item.done_at = timezone.now() if done else None
    item.save(update_fields=["is_done", "done_by", "done_at"])
    if done:
        start_work(item.task, actor)


def start_work(task, actor) -> bool:
    """Move a task from the board's first column to the next one once an item is ticked.

    The work has started: the card goes from "To do" to "In progress" (whatever the
    team named them), unless the next column is the review or the done one. Tasks
    in any other column stay where they are. Returns whether it moved.
    """
    following = _work_column(task)
    if following is None:
        return False
    move_task(task, following, _next_position(following), actor)
    return True


def _work_column(task):
    """Where a task in the board's first column goes once its work starts: the next
    column, when it is a working one (not review, changes requested or done); else None."""
    columns = list(TaskColumn.objects.for_workspace(task.workspace_id).order_by("position", "id"))
    if len(columns) < 2 or task.column_id != columns[0].id:
        return None
    following = columns[1]
    if following.is_review or following.is_changes_requested or following.is_done:
        return None
    return following


def review_column(workspace_id):
    """The board's review column, or None."""
    return TaskColumn.objects.for_workspace(workspace_id).filter(is_review=True).first()


def stage_actions(task) -> list[str]:
    """The stages a task can be moved to from its window, by its column: in the first
    column, start the work ("start", to the next one); once working, to review; in review,
    back for changes or on to done; done, none. A stage whose column the board doesn't
    have is left out."""
    column = task.column
    if column.is_done:
        return []
    if _work_column(task) is not None:
        return ["start"]
    have = TaskColumn.objects.for_workspace(task.workspace_id)
    if column.is_review:
        wanted = [("changes", have.filter(is_changes_requested=True)), ("done", have.filter(is_done=True))]
    else:
        wanted = [("review", have.filter(is_review=True))]
    return [stage for stage, columns in wanted if columns.exists()]


def move_to_stage(task, stage, actor) -> bool:
    """Move a task to the column of ``stage`` ("start", "review", "changes" or "done") when its window offers it
    (stage_actions). Review goes through send_to_review. Returns whether it moved."""
    if stage not in stage_actions(task):
        return False
    if stage == "start":
        return start_work(task, actor)
    if stage == "review":
        return send_to_review(task, actor)
    flag = {"changes": "is_changes_requested", "done": "is_done"}[stage]
    column = TaskColumn.objects.for_workspace(task.workspace_id).filter(**{flag: True}).first()
    move_task(task, column, _next_position(column), actor)
    return True


def send_to_review(task, actor) -> bool:
    """Move a task to the review column and tell whoever created it.

    A task already in review or done stays where it is, as one on a board without
    a review column. Returns whether it moved.
    """
    if task.column.is_review or task.column.is_done:
        return False
    review = review_column(task.workspace_id)
    if review is None:
        return False
    move_task(task, review, _next_position(review), actor)
    if task.created_by_id and task.created_by != actor:
        notify_ready_for_review(task)
    return True


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def propose_post_date(task, when) -> bool:
    """Record when the task's draft post should go out (``Post.proposed_publish_at``).

    That is what places the draft on the calendar and pre-fills the composer's
    schedule. Ignored once the post is scheduled or published: from then on the
    composer owns the date. Returns whether anything changed.
    """
    post = task.post
    if post is None or post.scheduled_at or post.published_at:
        return False
    post.proposed_publish_at = when
    post.save(update_fields=["proposed_publish_at", "updated_at"])
    return True


def task_url(task) -> str:
    path = reverse("tasks:board", kwargs={"workspace_id": task.workspace_id})
    return f"{settings.APP_URL.rstrip('/')}{path}?task={task.pk}"


def notify_assigned(task, users, actor) -> None:
    from apps.notifications.engine import notify
    from apps.notifications.models import EventType

    who = actor.display_name if actor else ""
    for user in users:
        if actor and user.pk == actor.pk:
            continue
        with override(settings.LANGUAGE_CODE):
            notify(
                user,
                EventType.TASK_ASSIGNED,
                title=_("New task: %(title)s") % {"title": task.title},
                body=_("%(who)s made you responsible for this task.") % {"who": who} if who else "",
                data={"action_url": task_url(task), "task_id": str(task.pk), "workspace_id": str(task.workspace_id)},
            )


def notify_ready_for_review(task) -> None:
    from apps.notifications.engine import notify
    from apps.notifications.models import EventType

    with override(settings.LANGUAGE_CODE):
        notify(
            task.created_by,
            EventType.TASK_READY_FOR_REVIEW,
            title=_("Ready for review: %(title)s") % {"title": task.title},
            body=_("The task was sent for review."),
            data={"action_url": task_url(task), "task_id": str(task.pk), "workspace_id": str(task.workspace_id)},
        )


def send_due_reminders(today=None) -> int:
    """Remind the people responsible for open tasks due tomorrow. Once per due date."""
    from datetime import timedelta

    from apps.notifications.engine import notify
    from apps.notifications.models import EventType

    today = today or timezone.localdate()
    tomorrow = today + timedelta(days=1)
    due = (
        Task.objects.filter(due_date=tomorrow, completed_at__isnull=True)
        .exclude(due_reminder_sent_on=tomorrow)
        .prefetch_related("assignees")
    )
    sent = 0
    for task in due:
        with override(settings.LANGUAGE_CODE):
            for user in task.assignees.all():
                notify(
                    user,
                    EventType.TASK_DUE_SOON,
                    title=_("Due tomorrow: %(title)s") % {"title": task.title},
                    data={"action_url": task_url(task), "task_id": str(task.pk)},
                )
                sent += 1
        task.due_reminder_sent_on = tomorrow
        task.save(update_fields=["due_reminder_sent_on"])
    return sent


# ---------------------------------------------------------------------------
# Art requests
# ---------------------------------------------------------------------------


def art_settings(workspace):
    from .models import TaskSettings

    task_settings, _created = TaskSettings.objects.get_or_create(workspace=workspace)
    return task_settings


def art_due_date(workspace, content_date):
    """When the arts for content dated ``content_date`` are due: the brand's lead days
    before it (TaskSettings.art_lead_days), never before today; None without a date."""
    from datetime import timedelta

    if not content_date:
        return None
    return max(timezone.localdate(), content_date - timedelta(days=art_settings(workspace).art_lead_days))


def default_art_assignees(workspace) -> list:
    """Who an art request goes to when nobody is picked: the brand's art assignee, while a member."""
    default = art_settings(workspace).art_assignee
    return [default] if default and default in assignable_members(workspace) else []


def blank_prefill(**values) -> dict:
    """What the new task window starts from (tasks.views._board_window): its texts,
    due date, tags, the post's channels, reference images, the people responsible, the
    two switches ("Request arts", "Create a post"), the arts to ask for (``art_items``,
    creative_formats.clean_art_items: their formats ticked, with count and note) and the
    idea it comes from."""
    prefill: dict = {
        "title": "",
        "description": "",
        "briefing": "",
        "post_caption": "",
        "due_date": None,
        "tags": [],
        "channels": {},
        "references": [],
        "assignees": [],
        "wants_art": False,
        "wants_post": False,
        "art_items": [],
        "idea": None,
    }
    prefill.update(values)
    prefill["title"] = str(prefill["title"])[:255]
    prefill["tags"] = clean_tags(prefill["tags"])
    prefill["art_items"] = creative_formats.clean_art_items(prefill["art_items"])
    return prefill


def material_prefill(workspace, **values) -> dict:
    """A piece of content sent to the board to be made: both switches on, so the arts are
    asked for and the post they become is set, with the brand's art assignee."""
    return blank_prefill(wants_art=True, wants_post=True, assignees=default_art_assignees(workspace), **values)


def prefill_from_idea(idea) -> dict:
    """An idea sent to the board: its title, its text as the post's caption (never the
    briefing), the briefing and arts it took from its template, its tags and channels,
    its images as references, the arts due the lead days before its content date."""
    from apps.composer.services import clean_channel_formats
    from apps.media_library.models import MediaAsset

    images = [
        attachment.media_asset
        for attachment in sorted(idea.media_attachments.all(), key=lambda a: a.position)
        if attachment.media_asset.media_type == MediaAsset.MediaType.IMAGE
    ]
    return material_prefill(
        idea.workspace,
        title=idea.title,
        post_caption=idea.description,
        briefing=idea.briefing,
        art_items=idea.art_items,
        due_date=art_due_date(idea.workspace, idea.target_date),
        tags=idea.tags,
        channels=clean_channel_formats(idea.workspace, idea.channel_formats),
        references=images[:10],
        idea=idea,
    )


def prefill_from_template(workspace, template, variation) -> dict:
    """A template sent to the board: its title, the text of the version chosen as the
    caption, its briefing and the arts it asks for, its category as the tag and the
    brand's accounts on its networks."""
    from apps.composer.services import channel_accounts, template_account_formats, template_tags, template_text

    return material_prefill(
        workspace,
        title=template.title,
        post_caption=template_text(template, variation),
        briefing=template.briefing,
        art_items=template.art_items,
        tags=template_tags(template),
        channels=template_account_formats(template.network_formats, channel_accounts(workspace)),
    )


def prefill_from_date(workspace, *, title, day, brief="", tags=(), briefing="", art_items=()) -> dict:
    """A special date sent to the board: its name, its briefing for the arts (what it is
    about, ``brief``, when it has none) and the arts it asks for, its suggested tags, due the
    lead days before it."""
    return material_prefill(
        workspace,
        title=str(title).strip(),
        briefing=(str(briefing).strip() or str(brief).strip())[:2000],
        due_date=art_due_date(workspace, day),
        tags=list(tags),
        art_items=list(art_items),
    )


def prefill_for_day(workspace, day) -> dict:
    """A task for a day of the calendar: due that day (today when it is past or blank)."""
    today = timezone.localdate()
    return blank_prefill(due_date=max(today, day) if day else None)


def request_arts(
    workspace,
    actor,
    *,
    title,
    format_keys,
    description="",
    briefing="",
    post_caption="",
    channel_formats=None,
    assignees=(),
    start_date=None,
    due_date=None,
    idea=None,
    extra_items=(),
    checklists=(),
    references=(),
    column=None,
    priority=Task.Priority.MEDIUM,
    tags=(),
    art_items=(),
) -> Task:
    """One task with a checklist per network ("Instagram", "Facebook"…), each holding an
    item per requested format of that network, in catalogue order; then the task's own
    ``checklists`` (clean_checklists) and, when ``extra_items`` (other to-dos typed with
    the request) are given, an "Other to-dos" checklist with them.

    ``references`` are media library ids of reference images (set_references).
    Unknown keys are dropped; at least one known format is required. "Other to-dos" is
    written in the site's language, like the default column names. ``briefing`` says how
    the arts should be made; ``column`` (the first one by default), ``description``,
    ``priority`` and ``tags`` are those of any task. ``art_items``
    (creative_formats.clean_art_items) say how many of a format and what each shows: a
    format asked 3 times becomes "Story 1/3", "Story 2/3"… with its note after the name.
    """
    lists = _art_checklists(format_keys, art_items)
    if not lists:
        raise ValueError("No known format requested")
    # One checklist per network; then the task's own checklists and "Other to-dos".
    lists += list(checklists)
    extras = [str(text).strip()[:255] for text in extra_items if str(text).strip()][:MAX_CHECKLIST_ITEMS]
    if extras:
        with override(settings.LANGUAGE_CODE):
            lists.append({"title": str(_("Other to-dos")), "items": extras})
    if not assignees:
        assignees = default_art_assignees(workspace)
    task = create_task(
        workspace,
        actor,
        title=title,
        description=description,
        briefing=briefing,
        post_caption=post_caption,
        channel_formats=channel_formats,
        start_date=start_date,
        due_date=due_date,
        assignees=list(assignees),
        idea=idea,
        calendar_event=idea.calendar_event if idea else None,
        checklists=lists,
        column=column,
        priority=priority,
        tags=tags,
    )
    if references:
        set_references(task, references)
    return task


def art_catalogue(workspace) -> list[dict]:
    """The networks to ask arts for, the workspace's connected ones first, with their formats."""
    from apps.composer.services import channel_accounts

    return creative_formats.catalogue(channel_accounts(workspace))


def _art_checklists(format_keys, art_items=()) -> list[dict]:
    """One checklist per network (``{"title", "items"}``), in catalogue order, with an art
    item per known format of ``format_keys``, named by the format; ``art_items`` give a
    format's count (that many items, numbered) and note (after the name)."""
    wanted = set(format_keys)
    specs = {item["format"]: item for item in creative_formats.clean_art_items(list(art_items))}
    lists: list[dict] = []
    for fmt in creative_formats.FORMATS:
        if fmt.key not in wanted:
            continue
        label = str(creative_formats.network(fmt.network).label)
        if not lists or lists[-1]["title"] != label:
            lists.append({"title": label, "items": []})
        spec = specs.get(fmt.key, {})
        count = spec.get("count", 1)
        note = spec.get("note", "")
        for number in range(1, count + 1):
            text = str(fmt.label) if count == 1 else f"{fmt.label} {number}/{count}"
            if note:
                text = f"{text} — {note}"
            lists[-1]["items"].append(
                {"text": text[:255], "format_key": fmt.key, "width": fmt.width, "height": fmt.height}
            )
    return lists


@transaction.atomic
def add_arts(task, format_keys, art_items=()) -> int:
    """Ask for more arts on an existing task: the formats it doesn't have yet join the
    checklist of their network (a new one when the task has none), ``art_items`` giving a
    format's count and note as when the task is created. Returns how many."""
    have = set(task.checklist.exclude(format_key="").values_list("format_key", flat=True))
    lists = _art_checklists([key for key in format_keys if key not in have], art_items)
    added = 0
    for spec in lists:
        checklist = task.checklists.filter(title=spec["title"]).first() or add_checklist(task, spec["title"])
        added += add_items(task, checklist, spec["items"])
    return added


def deliver_art(item, asset, actor) -> bool:
    """Attach the delivered file to an art item and tick it.

    Returns whether the file's proportions match the format's. A mismatch is
    reported, never refused: the designer may have a reason (a safe-area
    variant), and the reviewer sees the warning on the card.
    """
    item.media_asset = asset
    item.is_done = True
    item.done_by = actor
    item.done_at = timezone.now()
    item.save(update_fields=["media_asset", "is_done", "done_by", "done_at"])
    start_work(item.task, actor)
    return creative_formats.ratio_matches(item.width or 0, item.height or 0, asset.width, asset.height)


def deliver_arts(item, assets, actor) -> tuple[int, int]:
    """Deliver ``assets`` in their order from ``item`` on: the first on it (in place of the
    file it may have), each next one on the following piece of its set (_item_run) that still
    waits for a file. Returns how many were delivered with proportions that are not their
    piece's, and how many found no piece (those stay in the media library)."""
    run = _item_run(item)[0]
    after = run[next(index for index, piece in enumerate(run) if piece.pk == item.pk) + 1 :]
    pieces = [item, *(piece for piece in after if piece.takes_file and not piece.media_asset_id)]
    off_format = 0
    for piece, asset in zip(pieces, assets, strict=False):
        # One task for them all, so the move the first delivery makes is seen by the next.
        piece.task = item.task
        if not deliver_art(piece, asset, actor):
            off_format += 1
    return off_format, max(0, len(assets) - len(pieces))


def remove_art(item) -> None:
    """Take the delivered file off an art item, which goes back to waiting for one.

    The file stays in the media library: it may already be in a post.
    """
    item.media_asset = None
    item.is_done = False
    item.done_by = None
    item.done_at = None
    item.save(update_fields=["media_asset", "is_done", "done_by", "done_at"])


class NothingToPublishError(Exception):
    """The task has no delivered art that this workspace's accounts can publish."""


@transaction.atomic
def create_post_from_task(task, actor):
    """A draft post with each delivered art in the format it was made for.

    It goes out with the task's ``post_caption``; the description and the briefing
    are for the team and never become the caption. The post's media are the delivered
    arts of the first feed format going out, in the order of its pieces: a format asked
    for several times makes a carousel. Every other format stands in for them on its own
    rows (a Story, a Reel, another network's feed), its art n for the post's media n,
    through the same per-format media the composer's crop uses. A row publishes every
    media of the post, so a format with another number of delivered arts cannot share
    it: it is left out. Formats the account can't publish and art-only pieces are left
    out too, and so are the channels and formats outside the task's ``channel_formats``
    when it has any.

    Returns the post and the names of the formats left out for their number of arts.
    """
    from apps.composer.models import PlatformPost, Post, PostMedia
    from apps.social_accounts.models import SocialAccount

    # Each publishable format's delivered arts, formats and pieces in checklist order.
    delivered: dict[str, tuple] = {}
    for item in task.checklist.select_related("media_asset").order_by("position", "id"):
        fmt = creative_formats.get(item.format_key)
        if fmt and fmt.is_publishable and item.media_asset_id:
            arts = delivered.setdefault(fmt.key, (fmt, []))[1]
            # A post holds a file once.
            if item.media_asset not in arts:
                arts.append(item.media_asset)
    if not delivered:
        raise NothingToPublishError

    accounts = list(
        SocialAccount.objects.for_workspace(task.workspace_id)
        .publishable()
        .filter(connection_status=SocialAccount.ConnectionStatus.CONNECTED)
    )
    wanted = task.channel_formats or {}
    # (account, publish format) → the format that fills it, the first in checklist order.
    plan: dict = {}
    for fmt, _arts in delivered.values():
        for account in accounts:
            if (
                account.platform in creative_formats.network(fmt.network).platforms
                and fmt.publish_format in account.formats
                and (not wanted or fmt.publish_format in wanted.get(str(account.id), ()))
            ):
                plan.setdefault((account, fmt.publish_format), fmt)
    if not plan:
        raise NothingToPublishError

    going_out = {fmt.key for fmt in plan.values()}
    in_order = [fmt for fmt, _arts in delivered.values() if fmt.key in going_out]
    main = next((fmt for fmt in in_order if fmt.publish_format == "default"), in_order[0])
    media = delivered[main.key][1]
    idea = task.idea
    post = Post.objects.create(
        workspace=task.workspace,
        author=actor,
        title=(idea.title if idea else task.title)[:255],
        caption=task.post_caption,
        tags=list(idea.tags or []) if idea else [],
    )
    PostMedia.objects.bulk_create(
        PostMedia(post=post, media_asset=asset, position=position) for position, asset in enumerate(media)
    )

    rows = []
    left_out: list[str] = []
    for (account, publish_format), fmt in plan.items():
        arts = delivered[fmt.key][1]
        if len(arts) != len(media):
            name = f"{creative_formats.network(fmt.network).label} · {fmt.label}"
            if name not in left_out:
                left_out.append(name)
            continue
        own_media = []
        for art, source in zip(arts, media, strict=True):
            if art.pk == source.pk or art.derived_from_id not in (None, source.pk):
                continue
            if art.derived_from_id is None:
                art.derived_from = source
                art.original = source
                art.save(update_fields=["derived_from", "original", "updated_at"])
            own_media.append(str(art.pk))
        rows.append(
            PlatformPost(
                post=post, social_account=account, format=publish_format, platform_specific_media=own_media or None
            )
        )
    PlatformPost.objects.bulk_create(rows)

    task.post = post
    task.save(update_fields=["post", "updated_at"])
    if idea and idea.post_id is None:
        idea.post = post
        idea.save(update_fields=["post", "updated_at"])
    return post, left_out
