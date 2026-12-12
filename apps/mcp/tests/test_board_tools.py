"""The task board and the idea board through MCP.

The tools call what the web boards call, so these tests are about what the
tools add: the brand each card stays in, the permission asked, and what is
refused instead of being dropped in silence.
"""

from __future__ import annotations

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.composer.models import Idea, IdeaGroup, Tag
from apps.mcp.confirmation import BATCH_LIMIT
from apps.mcp.models import PendingBatch
from apps.mcp.protocol import INVALID_PARAMS, INVALID_REQUEST
from apps.mcp.tests.test_brands import _brand, _call, _client, _text
from apps.mcp.tests.test_oauth_auth import _make_user_with_workspace
from apps.media_library.models import MediaAsset
from apps.members.models import WorkspaceMembership
from apps.oauth_server.services import set_agent_brands
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskChecklist, TaskChecklistItem, TaskColumn

OWNER = WorkspaceMembership.WorkspaceRole.OWNER
VIEWER = WorkspaceMembership.WorkspaceRole.VIEWER


@pytest.fixture
def two_brands():
    """``(user, client, first, second)``: a person whose agents reach two brands."""
    user, first, _account = _make_user_with_workspace("boards@example.com", OWNER)
    second = _brand(user, "Second")
    set_agent_brands(user, [first.id, second.id])
    return user, _client(user), first, second


def _in(brand, **arguments):
    return {"brand_id": str(brand.id), **arguments}


# --- Tasks ---------------------------------------------------------------------


@pytest.mark.django_db
def test_a_task_is_created_listed_changed_and_moved(two_brands):
    user, client, first, _second = two_brands
    board = _text(_call(client, "list_tasks", _in(first))[1])
    columns = board["columns"]
    assert [member["id"] for member in board["members"]] == [str(user.id)]

    created = _text(
        _call(
            client,
            "create_task",
            _in(
                first,
                title="Shoot the reel",
                description="Outdoors",
                priority="high",
                due_date="2027-01-15",
                assignee_ids=[str(user.id)],
                tags=["#launch", "launch", "video"],
                checklists=[{"title": "Before", "items": ["Script", "Location"]}],
            ),
        )[1]
    )

    task = Task.objects.get(id=created["id"])
    assert task.workspace_id == first.id and task.created_by == user
    assert created["column_id"] == columns[0]["id"]
    assert created["tags"] == ["launch", "video"]
    assert created["assignees"] == [{"id": str(user.id), "name": user.display_name}]
    assert [item["text"] for item in created["checklists"][0]["items"]] == ["Script", "Location"]

    changed = _text(
        _call(
            client,
            "update_task",
            _in(first, task_id=created["id"], title="Shoot the reels", due_date=None, briefing="## Look\n- Warm"),
        )[1]
    )
    assert changed["title"] == "Shoot the reels" and changed["due_date"] is None
    assert changed["priority"] == "high" and changed["description"] == "Outdoors"
    assert changed["briefing"] == "## Look\n- Warm"

    done = next(column for column in columns if column["is_done"])
    moved = _text(_call(client, "move_task", _in(first, task_id=created["id"], column_id=done["id"]))[1])
    assert moved["column"]["id"] == done["id"] and moved["completed_at"]

    listed = _text(_call(client, "list_tasks", _in(first))[1])
    assert [t["id"] for c in listed["columns"] if c["id"] == done["id"] for t in c["tasks"]] == [created["id"]]


@pytest.mark.django_db
def test_a_task_s_tags_are_the_brand_s_and_a_new_name_creates_one(two_brands):
    _user, client, first, second = two_brands
    Tag.objects.create(workspace=first, name="Launch", kind=Tag.Kind.HASHTAG)

    created = _text(_call(client, "create_task", _in(first, title="Shoot", tags=["Launch", "#Natal 2026"]))[1])
    other = _text(_call(client, "create_task", _in(first, title="Write", tags=["Launch"]))[1])

    assert created["tags"] == ["Launch", "Natal 2026"]
    # A name the brand has is reused as it is; a new one joins its list, never published.
    assert dict(Tag.objects.filter(workspace=first).values_list("name", "kind")) == {
        "Launch": Tag.Kind.HASHTAG,
        "Natal 2026": Tag.Kind.INTERNAL,
    }

    changed = _text(_call(client, "update_task", _in(first, task_id=created["id"], tags=["Natal 2026", "Promo"]))[1])

    assert changed["tags"] == ["Natal 2026", "Promo"]
    board = _text(_call(client, "list_tasks", _in(first))[1])
    assert board["tags"] == ["Launch", "Natal 2026", "Promo"]
    by_tag = {
        tag: [
            t["id"] for c in _text(_call(client, "list_tasks", _in(first, tag=tag))[1])["columns"] for t in c["tasks"]
        ]
        for tag in ("Launch", "Promo", "Nothing")
    }
    assert by_tag == {"Launch": [other["id"]], "Promo": [created["id"]], "Nothing": []}
    # The other brand has none of it.
    assert _text(_call(client, "list_tasks", _in(second))[1])["tags"] == []
    assert not Tag.objects.filter(workspace=second).exists()


@pytest.mark.django_db
def test_a_task_asks_for_arts_as_the_task_board_does(two_brands):
    user, client, first, _second = two_brands
    networks = _text(_call(client, "list_art_formats", _in(first))[1])["networks"]
    offered = {fmt["format"]: fmt for network in networks for fmt in network["formats"]}
    carousel = offered["ig_carousel"]
    assert (carousel["width"], carousel["height"], carousel["ratio"]) == (1080, 1350, "4:5")
    assert (carousel["media"], carousel["carousel"]) == ("any", True)
    name = carousel["name"]

    created = _text(
        _call(
            client,
            "create_task",
            _in(
                first,
                title="Launch week",
                briefing="Purple background",
                arts=[
                    {"format": "fb_story"},
                    {"format": "ig_carousel", "count": 3, "note": "One product each"},
                ],
                checklists=[
                    {
                        "title": "Extras",
                        "items": [
                            "Write the caption",
                            {
                                "text": "Logo",
                                "note": "Vector",
                                "accepts_file": True,
                                "count": 2,
                                "width": 500,
                                "height": 500,
                            },
                            {"text": "Approve the copy", "note": "With the client", "count": 4, "width": 9},
                        ],
                    }
                ],
            ),
        )[1]
    )

    assert created["briefing"] == "Purple background"
    instagram, facebook, extras = created["checklists"]
    assert (instagram["title"], facebook["title"], extras["title"]) == ("Instagram", "Facebook", "Extras")
    assert [(i["text"], i["format"], i["width"], i["height"], i["takes_file"]) for i in instagram["items"]] == [
        (f"{name} 1/3 — One product each", "ig_carousel", 1080, 1350, True),
        (f"{name} 2/3 — One product each", "ig_carousel", 1080, 1350, True),
        (f"{name} 3/3 — One product each", "ig_carousel", 1080, 1350, True),
    ]
    assert [(i["text"], i["format"], i["width"], i["height"]) for i in facebook["items"]] == [
        (offered["fb_story"]["name"], "fb_story", 1080, 1920)
    ]
    assert [(i["text"], i["takes_file"], i["width"]) for i in extras["items"]] == [
        ("Write the caption", False, None),
        ("Logo 1/2 — Vector", True, 500),
        ("Logo 2/2 — Vector", True, 500),
        ("Approve the copy — With the client", False, None),
    ]
    # What the web window makes of the same request.
    task = Task.objects.get(id=created["id"])
    same = task_services.request_arts(
        first,
        user,
        title="Same",
        format_keys=["fb_story", "ig_carousel"],
        art_items=[{"format": "ig_carousel", "count": 3, "note": "One product each"}],
    )

    def as_rows(made):
        rows = made.checklist.exclude(format_key="")
        return list(rows.values_list("text", "format_key", "width", "height", "checklist__title"))

    assert as_rows(task) == as_rows(same)


@pytest.mark.django_db
def test_an_art_format_that_does_not_exist_is_refused(two_brands):
    _user, client, first, _second = two_brands
    for arts in ([{"format": "ig_feed"}, {"format": "nope"}], [{"format": "ig_story"}, {"format": "ig_story"}]):
        _status, body = _call(client, "create_task", _in(first, title="Arts", arts=arts))
        assert body["error"]["code"] == INVALID_PARAMS
    assert not Task.objects.filter(workspace=first).exists()


def _checklist(task, title):
    return next(checklist for checklist in task["checklists"] if checklist["title"] == title)


def _texts(task, title):
    return [item["text"] for item in _checklist(task, title)["items"]]


def _update(client, brand, task, **changes):
    return _call(client, "update_task", _in(brand, task_id=task["id"], **changes))


@pytest.mark.django_db
def test_a_task_s_checklists_are_edited(two_brands):
    _user, client, first, _second = two_brands
    created = _text(_call(client, "create_task", _in(first, title="Launch", arts=[{"format": "ig_story"}]))[1])
    story = created["checklists"][0]["items"][0]

    new = {"title": "Before", "items": ["Script", {"text": "Logo", "accepts_file": True}]}
    task = _text(_update(client, first, created, add_checklists=[new])[1])
    before = _checklist(task, "Before")
    script, logo = before["items"]
    assert (script["text"], script["takes_file"], logo["takes_file"]) == ("Script", False, True)

    # The checklist renamed and given an item; an item's text and note; a file of a size, three of them.
    task = _text(
        _update(
            client,
            first,
            created,
            checklists=[{"id": before["id"], "title": "Prepare", "add_items": ["Location"]}],
            items=[
                {"id": script["id"], "text": "Final script", "note": "Two pages"},
                {"id": logo["id"], "width": 500, "height": 500, "count": 3, "note": "Vector"},
            ],
        )[1]
    )
    assert _texts(task, "Prepare") == [
        "Final script — Two pages",
        "Logo 1/3 — Vector",
        "Logo 2/3 — Vector",
        "Logo 3/3 — Vector",
        "Location",
    ]
    assert {(i["width"], i["height"]) for i in _checklist(task, "Prepare")["items"] if i["takes_file"]} == {(500, 500)}

    # An art: its note and how many, never its name or size, and never ticked here.
    task = _text(_update(client, first, created, items=[{"id": story["id"], "count": 2, "note": "Teaser"}])[1])
    pieces = task["checklists"][0]["items"]
    assert [p["text"] for p in pieces] == [f"{story['text']} {n}/2 — Teaser" for n in (1, 2)]
    assert {(p["format"], p["width"], p["height"]) for p in pieces} == {("ig_story", 1080, 1920)}
    for refused in ({"text": "Other"}, {"width": 10, "height": 10}, {"accepts_file": False}, {"done": True}):
        _status, body = _update(client, first, created, items=[{"id": story["id"], **refused}])
        assert body["error"]["code"] == INVALID_PARAMS, refused
    # A quantity or a size on an item that asks for no file.
    location = _checklist(task, "Prepare")["items"][-1]
    for refused in ({"count": 2}, {"width": 10, "height": 10}):
        _status, body = _update(client, first, created, items=[{"id": location["id"], **refused}])
        assert body["error"]["code"] == INVALID_PARAMS, refused

    # More arts: a new format joins its network's checklist; one already asked for is refused.
    task = _text(_update(client, first, created, add_arts=[{"format": "ig_profile"}])[1])
    assert [i["format"] for i in task["checklists"][0]["items"]] == ["ig_story", "ig_story", "ig_profile"]
    _status, body = _update(client, first, created, add_arts=[{"format": "ig_story"}])
    assert body["error"]["code"] == INVALID_PARAMS

    task = _text(_update(client, first, created, items=[{"id": location["id"], "delete": True}])[1])
    assert "Location" not in _texts(task, "Prepare")
    task = _text(_update(client, first, created, checklists=[{"id": before["id"], "delete": True}])[1])
    assert [checklist["title"] for checklist in task["checklists"]] == ["Instagram"]


@pytest.mark.django_db
def test_a_task_is_changed_whole_in_one_call_or_not_at_all(two_brands):
    _user, client, first, _second = two_brands
    created = _text(
        _call(
            client,
            "create_task",
            _in(
                first,
                title="Write",
                due_date="2027-01-15",
                checklists=[{"title": "Steps", "items": ["Draft", "Review"]}, {"title": "Old", "items": ["Gone"]}],
            ),
        )[1]
    )
    steps, old = created["checklists"]
    draft, review = steps["items"]
    whole = {
        "title": "Write the post",
        "due_date": "2027-01-20",
        "add_arts": [{"format": "ig_story"}],
        "add_checklists": [{"title": "After", "items": ["Publish"]}],
        "checklists": [
            {"id": steps["id"], "title": "Writing", "add_items": ["Approve"]},
            {"id": old["id"], "delete": True},
        ],
        "items": [{"id": draft["id"], "done": True}, {"id": review["id"], "text": "Review twice"}],
    }

    # One part refused: a format that does not exist, an item of the checklist the same call deletes,
    # an item named twice. The parts before it are not kept.
    spoiled = (
        {"add_arts": [{"format": "nope"}]},
        {"items": [*whole["items"], {"id": old["items"][0]["id"], "text": "Kept"}]},
        {"items": [*whole["items"], {"id": draft["id"], "note": "Again"}]},
    )
    for part in spoiled:
        _status, body = _update(client, first, created, **{**whole, **part})
        assert body["error"]["code"] == INVALID_PARAMS, part
        assert _text(_call(client, "get_task", _in(first, task_id=created["id"]))[1]) == created

    task = _text(_update(client, first, created, **whole)[1])

    assert (task["title"], task["due_date"]) == ("Write the post", "2027-01-20")
    assert [checklist["title"] for checklist in task["checklists"]] == ["Writing", "Instagram", "After"]
    assert [(i["text"], i["is_done"]) for i in _checklist(task, "Writing")["items"]] == [
        ("Draft", True),
        ("Review twice", False),
        ("Approve", False),
    ]
    assert [i["format"] for i in _checklist(task, "Instagram")["items"]] == ["ig_story"]
    assert _texts(task, "After") == ["Publish"]


@pytest.mark.django_db
def test_the_whole_change_is_approved_in_one_table(two_brands, settings):
    _user, client, first, _second = two_brands
    created = _text(
        _call(client, "create_task", _in(first, title="Write", checklists=[{"title": "Steps", "items": ["Draft"]}]))[1]
    )
    draft = created["checklists"][0]["items"][0]
    settings.MCP_CONFIRM_WRITES = True
    call = {
        "brand_id": str(first.id),
        "action": "update_task",
        "arguments": {
            "task_id": created["id"],
            "title": "Write it",
            "add_checklists": [{"title": "After", "items": ["Publish"]}],
            "items": [{"id": draft["id"], "done": True}],
        },
    }

    preview = _text(_call(client, "tasks_write", call)[1])

    assert preview["saved"] is False
    for row in (
        "| title | Write it |",
        "| add_checklists[1].title | After |",
        "| add_checklists[1].items | Publish |",
        "| items[1].done | true |",
    ):
        assert row in preview["preview_table"]
    assert Task.objects.get(id=created["id"]).title == "Write"

    task = _text(_call(client, "tasks_write", {**call, "confirmation_token": preview["confirmation_token"]})[1])

    assert task["title"] == "Write it" and _texts(task, "After") == ["Publish"]
    assert task["checklists"][0]["items"][0]["is_done"] is True


@pytest.mark.django_db
def test_a_checklist_of_another_task_or_brand_is_not_changed(two_brands):
    _user, client, first, second = two_brands
    theirs = _text(
        _call(client, "create_task", _in(first, title="Theirs", checklists=[{"title": "Steps", "items": ["One"]}]))[1]
    )
    checklist = theirs["checklists"][0]
    item = checklist["items"][0]
    by_id = [
        {"checklists": [{"id": checklist["id"], "title": "Mine"}]},
        {"checklists": [{"id": checklist["id"], "add_items": ["Two"]}]},
        {"checklists": [{"id": checklist["id"], "delete": True}]},
        {"items": [{"id": item["id"], "text": "Mine"}]},
        {"items": [{"id": item["id"], "done": True}]},
        {"items": [{"id": item["id"], "delete": True}]},
    ]

    # From the other brand, by the task's own id.
    for change in (
        {"add_checklists": [{"title": "Mine", "items": []}]},
        {"add_arts": [{"format": "ig_story"}]},
        *by_id,
    ):
        _status, body = _update(client, second, theirs, **change)
        assert body["error"]["code"] == INVALID_PARAMS, change
    # Through a task the caller may change, there or in the same brand, by the ids alone.
    there = _text(_call(client, "create_task", _in(second, title="There"))[1])
    here = _text(_call(client, "create_task", _in(first, title="Here"))[1])
    for brand, own in ((second, there), (first, here)):
        for change in by_id:
            _status, body = _update(client, brand, own, **change)
            assert body["error"]["code"] == INVALID_PARAMS, change
            assert "not of this task" in body["error"]["message"]

    task = Task.objects.get(id=theirs["id"])
    assert list(task.checklists.values_list("title", flat=True)) == ["Steps"]
    assert list(task.checklist.values_list("text", "is_done")) == [("One", False)]


@pytest.mark.django_db
def test_ticking_an_item_starts_the_work(two_brands):
    _user, client, first, _second = two_brands
    created = _text(
        _call(client, "create_task", _in(first, title="Write", checklists=[{"title": "Steps", "items": ["Draft"]}]))[1]
    )
    item_id = created["checklists"][0]["items"][0]["id"]

    after = _text(_update(client, first, created, items=[{"id": item_id, "done": True}])[1])

    assert after["checklists"][0]["items"][0]["is_done"] is True
    assert after["column_id"] != created["column_id"]


def _library_file(brand, name, *, kind=MediaAsset.MediaType.IMAGE, size=(1080, 1920)):
    return MediaAsset.objects.create(
        workspace=brand,
        file=SimpleUploadedFile(name, b"x"),
        filename=name,
        media_type=kind,
        width=size[0],
        height=size[1],
    )


def _files(items):
    return [(i["is_done"], i["file"] and i["file"]["filename"], i["file"] and i["file"]["fits_format"]) for i in items]


@pytest.mark.django_db
def test_a_task_is_created_with_the_arts_already_made_and_its_reference_images(two_brands):
    _user, client, first, _second = two_brands
    story = _library_file(first, "story.png")
    square = _library_file(first, "square.png", size=(1000, 1000))
    guide = _library_file(first, "guide.png")

    created = _text(
        _call(
            client,
            "create_task",
            _in(
                first,
                title="Launch",
                reference_ids=[str(guide.id)],
                arts=[{"format": "ig_story", "count": 3, "media_asset_ids": [str(story.id), str(square.id)]}],
            ),
        )[1]
    )

    assert [(ref["id"], ref["filename"]) for ref in created["references"]] == [(str(guide.id), "guide.png")]
    # One file per piece in order, each ticked; a file of other proportions is taken and said.
    assert _files(created["checklists"][0]["items"]) == [
        (True, "story.png", True),
        (True, "square.png", False),
        (False, None, None),
    ]
    # A delivery starts the work, as on the board.
    assert created["column_id"] != _text(_call(client, "list_tasks", _in(first))[1])["columns"][0]["id"]
    assert _text(_call(client, "get_task", _in(first, task_id=created["id"]))[1]) == created


@pytest.mark.django_db
def test_a_file_that_is_not_the_brand_s_or_not_of_the_kind_is_refused(two_brands):
    _user, client, first, second = two_brands
    mine = _library_file(first, "mine.png")
    theirs = _library_file(second, "theirs.png")
    document = _library_file(first, "brief.pdf", kind=MediaAsset.MediaType.DOCUMENT)
    video = _library_file(first, "clip.mp4", kind=MediaAsset.MediaType.VIDEO)

    for refused in (
        {"arts": [{"format": "ig_story", "media_asset_ids": [str(theirs.id)]}]},
        {"arts": [{"format": "ig_story", "media_asset_ids": [str(document.id)]}]},
        {"arts": [{"format": "ig_story", "media_asset_ids": [str(mine.id), str(mine.id)]}]},
        {"reference_ids": [str(theirs.id)]},
        {"reference_ids": [str(video.id)]},
    ):
        _status, body = _call(client, "create_task", _in(first, title="No", **refused))
        assert body["error"]["code"] == INVALID_PARAMS, refused
    assert not Task.objects.filter(workspace=first).exists()


@pytest.mark.django_db
def test_files_are_delivered_on_and_taken_off_a_task_that_exists(two_brands):
    _user, client, first, second = two_brands
    story, mark, guide = (_library_file(first, f"{name}.png") for name in ("story", "mark", "guide"))
    avatar = _library_file(first, "avatar.png", size=(1000, 1000))
    theirs = _library_file(second, "theirs.png")
    created = _text(
        _call(
            client,
            "create_task",
            _in(
                first,
                title="Launch",
                arts=[{"format": "ig_story"}],
                checklists=[{"title": "Extras", "items": ["Caption", {"text": "Logo", "accepts_file": True}]}],
            ),
        )[1]
    )
    piece = created["checklists"][0]["items"][0]
    caption, logo = _checklist(created, "Extras")["items"]

    task = _text(
        _update(
            client,
            first,
            created,
            reference_ids=[str(guide.id)],
            add_arts=[{"format": "ig_profile", "media_asset_ids": [str(avatar.id)]}],
            items=[
                {"id": piece["id"], "media_asset_id": str(story.id)},
                {"id": logo["id"], "media_asset_id": str(mark.id)},
            ],
        )[1]
    )

    assert [ref["filename"] for ref in task["references"]] == ["guide.png"]
    assert [(i["format"], i["is_done"], i["file"]["filename"]) for i in task["checklists"][0]["items"]] == [
        ("ig_story", True, "story.png"),
        ("ig_profile", True, "avatar.png"),
    ]
    assert _files(_checklist(task, "Extras")["items"]) == [(False, None, None), (True, "mark.png", True)]

    # A file on an item that asks for none, another brand's file, an id that is not one: nothing changes.
    for refused in (
        {"id": caption["id"], "media_asset_id": str(story.id)},
        {"id": logo["id"], "media_asset_id": str(theirs.id)},
        {"id": logo["id"], "media_asset_id": ""},
    ):
        _status, body = _update(client, first, created, title="Not this", items=[refused])
        assert body["error"]["code"] == INVALID_PARAMS, refused
    assert _text(_call(client, "get_task", _in(first, task_id=created["id"]))[1]) == task

    # null takes the file off and unticks the piece; an empty list takes the references off.
    task = _text(
        _update(client, first, created, reference_ids=[], items=[{"id": piece["id"], "media_asset_id": None}])[1]
    )
    assert task["references"] == []
    assert _files(task["checklists"][0]["items"]) == [(False, None, None), (True, "avatar.png", True)]
    assert MediaAsset.objects.filter(id=story.id).exists()


@pytest.mark.django_db
def test_a_task_of_one_brand_cannot_be_reached_from_another(two_brands):
    _user, client, first, second = two_brands
    created = _text(_call(client, "create_task", _in(first, title="Only here"))[1])
    second_column = _text(_call(client, "list_tasks", _in(second))[1])["columns"][0]["id"]

    for tool, arguments in (
        ("get_task", {"task_id": created["id"]}),
        ("update_task", {"task_id": created["id"], "title": "Taken"}),
        ("move_task", {"task_id": created["id"], "column_id": second_column}),
        ("delete_task", {"task_id": created["id"]}),
    ):
        _status, body = _call(client, tool, _in(second, **arguments))
        assert body["error"]["code"] == INVALID_PARAMS, tool

    # Nor moved, from its own brand, into a column of the other one.
    _status, body = _call(client, "move_task", _in(first, task_id=created["id"], column_id=second_column))
    assert body["error"]["code"] == INVALID_PARAMS
    task = Task.objects.get(id=created["id"])
    assert task.title == "Only here" and task.column.workspace_id == first.id


@pytest.mark.django_db
def test_a_task_is_deleted_with_what_is_its_own_and_its_files_stay_in_the_library(two_brands):
    _user, client, first, _second = two_brands
    art = _library_file(first, "story.png")
    guide = _library_file(first, "moodboard.png")
    kept = _text(_call(client, "create_task", _in(first, title="Stays"))[1])
    created = _text(
        _call(
            client,
            "create_task",
            _in(
                first,
                title="Goes",
                checklists=[{"title": "Before", "items": ["Script"]}],
                arts=[{"format": "ig_story", "media_asset_ids": [str(art.id)]}],
                reference_ids=[str(guide.id)],
            ),
        )[1]
    )

    gone = _text(_call(client, "delete_task", _in(first, task_id=created["id"]))[1])

    assert gone == {"id": created["id"], "title": "Goes", "deleted": True}
    assert [str(task.id) for task in Task.objects.for_workspace(first.id)] == [kept["id"]]
    assert not TaskChecklist.objects.filter(task_id=created["id"]).exists()
    assert not TaskChecklistItem.objects.filter(task_id=created["id"]).exists()
    assert set(MediaAsset.objects.for_workspace(first.id)) == {art, guide}

    _status, body = _call(client, "delete_task", _in(first, task_id=created["id"]))
    assert body["error"]["code"] == INVALID_PARAMS


@pytest.mark.django_db
def test_tasks_are_deleted_as_one_batch_and_one_wrong_id_deletes_none(two_brands):
    _user, client, first, second = two_brands
    ids = [_text(_call(client, "create_task", _in(first, title=title))[1])["id"] for title in ("A", "B")]
    elsewhere = _text(_call(client, "create_task", _in(second, title="Of the other brand"))[1])["id"]

    _status, body = _call(
        client, "tasks_write", _batch(first, "delete_task", [{"task_id": ids[0]}, {"task_id": elsewhere}])
    )

    assert body["error"]["code"] == INVALID_PARAMS
    assert "nothing was saved" in body["error"]["message"] and "entry 2" in body["error"]["message"]
    assert Task.objects.count() == 3

    done = _text(_call(client, "tasks_write", _batch(first, "delete_task", [{"task_id": id_} for id_ in ids]))[1])

    assert (done["saved"], done["failed"]) == (2, 0)
    assert [result["id"] for result in done["results"]] == ids
    assert [str(task.id) for task in Task.objects.all()] == [elsewhere]


@pytest.mark.django_db
def test_an_assignee_who_cannot_take_tasks_here_is_refused(two_brands):
    _user, client, first, _second = two_brands
    outsider, _workspace, _account = _make_user_with_workspace("outsider@example.com", OWNER)

    _status, body = _call(client, "create_task", _in(first, title="For whom", assignee_ids=[str(outsider.id)]))

    assert body["error"]["code"] == INVALID_PARAMS
    assert not Task.objects.filter(title="For whom").exists()


@pytest.mark.django_db
def test_the_boards_ask_for_the_permission_the_web_boards_ask():
    user, watched, _account = _make_user_with_workspace("watcher@example.com", VIEWER)
    client = _client(user)
    task = task_services.create_task(watched, user, title="Someone else's")

    for tool, arguments in (
        ("list_tasks", {}),
        ("create_task", {"title": "No"}),
        ("delete_task", {"task_id": str(task.id)}),
        ("list_ideas", {}),
        ("create_idea", {"title": "No"}),
    ):
        _status, body = _call(client, tool, arguments)
        assert "Permission denied: create_posts" in body["error"]["message"], tool
    assert list(Task.objects.filter(workspace=watched)) == [task]
    assert not Idea.objects.filter(workspace=watched, title="No").exists()


# --- Ideas ---------------------------------------------------------------------


@pytest.mark.django_db
def test_an_idea_is_created_listed_changed_and_moved(two_brands):
    user, client, first, _second = two_brands
    columns = _text(_call(client, "list_ideas", _in(first))[1])["columns"]
    assert len(columns) == 4

    created = _text(
        _call(
            client,
            "create_idea",
            _in(
                first,
                title="Behind the scenes",
                description="A day at the shop",
                tags=["bts"],
                target_date="2027-02-01",
            ),
        )[1]
    )

    idea = Idea.objects.get(id=created["id"])
    assert idea.workspace_id == first.id and idea.author == user
    assert created["column_id"] == columns[0]["id"] and created["tags"] == ["bts"]

    changed = _text(_call(client, "update_idea", _in(first, idea_id=created["id"], tags=["bts", "shop"]))[1])
    assert changed["tags"] == ["bts", "shop"] and changed["title"] == "Behind the scenes"
    assert changed["target_date"] == "2027-02-01"

    moved = _text(_call(client, "move_idea", _in(first, idea_id=created["id"], column_id=columns[2]["id"]))[1])
    assert moved["column_id"] == columns[2]["id"]

    board = _text(_call(client, "list_ideas", _in(first, tag="shop"))[1])
    assert [i["id"] for c in board["columns"] for i in c["ideas"]] == [created["id"]]
    assert "shop" in board["tags"]


@pytest.mark.django_db
def test_an_idea_of_one_brand_cannot_be_reached_from_another(two_brands):
    _user, client, first, second = two_brands
    created = _text(_call(client, "create_idea", _in(first, title="Only here"))[1])
    second_column = _text(_call(client, "list_ideas", _in(second))[1])["columns"][0]["id"]

    for tool, arguments in (
        ("get_idea", {"idea_id": created["id"]}),
        ("update_idea", {"idea_id": created["id"], "title": "Taken"}),
        ("move_idea", {"idea_id": created["id"], "column_id": second_column}),
    ):
        _status, body = _call(client, tool, _in(second, **arguments))
        assert body["error"]["code"] == INVALID_PARAMS, tool

    _status, body = _call(client, "move_idea", _in(first, idea_id=created["id"], column_id=second_column))
    assert body["error"]["code"] == INVALID_PARAMS
    idea = Idea.objects.get(id=created["id"])
    assert idea.title == "Only here" and idea.group.workspace_id == first.id
    assert IdeaGroup.objects.filter(workspace=second).count() == 4
    assert TaskColumn.objects.filter(workspace=second).count() == 0


@pytest.mark.django_db
def test_a_day_that_is_not_one_is_said(two_brands):
    _user, client, first, _second = two_brands

    _status, body = _call(client, "create_idea", _in(first, title="When", target_date="2027-13-45"))

    assert body["error"]["code"] == INVALID_PARAMS and "YYYY-MM-DD" in body["error"]["message"]


# --- The table the user approves ------------------------------------------------


@pytest.fixture
def asking(settings):
    """Writes wait for the user's yes, as they do outside the tests."""
    settings.MCP_CONFIRM_WRITES = True


def _table(client, name, arguments):
    answer = _text(_call(client, name, arguments)[1])
    assert answer["saved"] is False
    return answer["preview_table"], {**arguments, "confirmation_token": answer["confirmation_token"]}


@pytest.mark.django_db
def test_the_table_names_what_each_id_is_and_what_the_server_fills_in(two_brands, asking):
    user, client, first, _second = two_brands
    guide = _library_file(first, "guide.png")
    column = task_services.ensure_columns(first)[0]
    arguments = _in(first, title="Model the mascot", assignee_ids=[str(user.id)], reference_ids=[str(guide.id)])

    table, confirmed = _table(client, "create_task", arguments)

    for row in (
        f"| assignee_ids | {user.display_name} ({user.id}) |",
        f"| reference_ids | guide.png ({guide.id}) |",
        f"| column_id | {column.name} ({column.id}) |",
        "| priority | medium |",
    ):
        assert row in table, row
    assert not Task.objects.exists()

    task = _text(_call(client, "create_task", confirmed)[1])

    assert (task["column_id"], task["priority"]) == (str(column.id), "medium")


@pytest.mark.django_db
def test_a_task_with_arts_names_the_default_designer_it_goes_to(two_brands, asking):
    user, client, first, _second = two_brands
    arguments = _in(first, title="Story", arts=[{"format": "ig_story"}])

    table, _confirmed = _table(client, "create_task", arguments)
    assert "assignee_ids" not in table

    art_settings = task_services.art_settings(first)
    art_settings.art_assignee = user
    art_settings.save(update_fields=["art_assignee"])
    table, confirmed = _table(client, "create_task", arguments)

    assert f"| assignee_ids | {user.display_name} ({user.id}) |" in table
    task = _text(_call(client, "create_task", confirmed)[1])
    assert [person["id"] for person in task["assignees"]] == [str(user.id)]


@pytest.mark.django_db
def test_an_idea_s_table_names_the_column_it_goes_to(two_brands, asking):
    _user, client, first, _second = two_brands

    table, confirmed = _table(client, "create_idea", _in(first, title="Recipe series"))

    column = IdeaGroup.objects.for_workspace(first.id).order_by("position").first()
    assert f"| column_id | {column.name} ({column.id}) |" in table
    assert _text(_call(client, "create_idea", confirmed)[1])["column_id"] == str(column.id)


@pytest.mark.django_db
def test_what_cannot_be_created_is_refused_before_the_table(two_brands, asking):
    _user, client, first, second = two_brands
    theirs = task_services.ensure_columns(second)[0]
    _text(_call(client, "list_ideas", _in(second))[1])
    their_ideas = IdeaGroup.objects.for_workspace(second.id).first()

    for name, arguments in (
        ("create_task", _in(first, title="Mine", column_id=str(theirs.id))),
        ("create_task", _in(first, title="   ")),
        ("create_idea", _in(first, title="Mine", column_id=str(their_ideas.id))),
    ):
        _status, body = _call(client, name, arguments)
        assert body["error"]["code"] == INVALID_PARAMS, (name, arguments)


@pytest.mark.django_db
def test_the_table_names_nothing_of_another_brand_or_that_the_caller_may_not_read(two_brands, asking):
    user, client, first, second = two_brands
    mine = task_services.create_task(first, user, title="Our launch")
    theirs = task_services.create_task(second, user, title="Their launch")

    table, _confirmed = _table(client, "update_task", _in(first, task_id=str(mine.id), title="X"))
    assert f"| task_id | Our launch ({mine.id}) |" in table

    table, _confirmed = _table(client, "update_task", _in(first, task_id=str(theirs.id), title="X"))
    assert f"| task_id | {theirs.id} |" in table

    watched = _brand(user, "Watched", role=VIEWER)
    set_agent_brands(user, [first.id, second.id, watched.id])
    closed = task_services.create_task(watched, user, title="Closed to viewers")
    table, _confirmed = _table(client, "update_task", _in(watched, task_id=str(closed.id), title="X"))
    assert f"| task_id | {closed.id} |" in table


@pytest.mark.django_db
def test_a_file_not_measured_yet_does_not_claim_to_fit(two_brands):
    _user, client, first, _second = two_brands
    fresh = _library_file(first, "fresh.png", size=(0, 0))

    created = _text(
        _call(
            client,
            "create_task",
            _in(first, title="Story", arts=[{"format": "ig_story", "media_asset_ids": [str(fresh.id)]}]),
        )[1]
    )

    assert _files(created["checklists"][0]["items"]) == [(True, "fresh.png", None)]


# --- Several in one call -------------------------------------------------------


def _batch(brand, action, entries, **shared):
    return {"brand_id": str(brand.id), "action": action, "arguments": shared, "batch": entries}


def _confirm(client, tool, brand, action, token):
    """The second call of a batch: the action and the token, nothing else."""
    return _call(client, tool, {"brand_id": str(brand.id), "action": action, "confirmation_token": token})


def _batch_token(client, brand, entries):
    return _text(_call(client, "tasks_write", _batch(brand, "create_task", entries))[1])["confirmation_token"]


@pytest.mark.django_db
def test_many_tasks_go_in_one_call_under_one_approval(two_brands, asking):
    user, client, first, _second = two_brands
    column = task_services.ensure_columns(first)[0]
    entries = [
        {"title": "Monday post", "due_date": "2027-01-04"},
        {"title": "Tuesday post", "due_date": "2027-01-05"},
        {"title": "Wednesday post", "priority": "high"},
    ]
    call = _batch(first, "create_task", entries, tags=["january"], assignee_ids=[str(user.id)])

    preview = _text(_call(client, "tasks_write", call)[1])

    assert (preview["saved"], preview["entries"]) == (False, 3)
    shared, each = preview["preview_table"].split("\n\n")
    for row in (
        "| entries | 3 |",
        "| tags | january |",
        f"| assignee_ids | {user.display_name} ({user.id}) |",
        f"| column_id | {column.name} ({column.id}) |",
    ):
        assert row in shared, row
    assert each.splitlines() == [
        "| # | title | due_date | priority |",
        "| --- | --- | --- | --- |",
        "| 1 | Monday post | 2027-01-04 | medium |",
        "| 2 | Tuesday post | 2027-01-05 | medium |",
        "| 3 | Wednesday post |  | high |",
    ]
    assert not Task.objects.exists()
    assert len(preview["confirmation_token"]) == 36

    done = _text(_confirm(client, "tasks_write", first, "create_task", preview["confirmation_token"])[1])

    assert (done["saved"], done["failed"]) == (3, 0)
    tasks = [Task.objects.get(id=result["id"]) for result in done["results"]]
    assert [task.title for task in tasks] == ["Monday post", "Tuesday post", "Wednesday post"]
    assert [task.priority for task in tasks] == ["medium", "medium", "high"]
    assert {(task.workspace_id, task.column_id) for task in tasks} == {(first.id, column.id)}
    assert all(list(task.assignees.all()) == [user] for task in tasks)


@pytest.mark.django_db
def test_a_batch_runs_once_however_often_its_token_comes_back(two_brands, asking):
    _user, client, first, _second = two_brands
    token = _batch_token(client, first, [{"title": "One"}, {"title": "Two"}])

    done = _text(_confirm(client, "tasks_write", first, "create_task", token)[1])
    again = _text(_confirm(client, "tasks_write", first, "create_task", token)[1])

    assert again["results"] == done["results"] and "already run" in again["message"]
    assert Task.objects.count() == 2


@pytest.mark.django_db
def test_a_batch_with_an_entry_that_cannot_be_saved_is_refused_whole_before_the_table(two_brands, asking):
    _user, client, first, second = two_brands
    theirs = task_services.ensure_columns(second)[0]
    entries = [
        {"title": "Fine"},
        {"title": "In another brand's column", "column_id": str(theirs.id)},
        {"priority": "high"},
    ]

    _status, body = _call(client, "tasks_write", _batch(first, "create_task", entries))

    assert body["error"]["code"] == INVALID_PARAMS
    message = body["error"]["message"]
    assert "entry 2:" in message and "entry 3:" in message and "entry 1:" not in message
    assert not PendingBatch.objects.exists() and not Task.objects.exists()


@pytest.mark.django_db
def test_a_batch_s_token_holds_for_its_action_brand_and_connection_alone(two_brands, asking):
    _user, client, first, second = two_brands
    token = _batch_token(client, first, [{"title": "One"}, {"title": "Two"}])
    colleague, _own, _account = _make_user_with_workspace("colleague@example.com", OWNER)
    WorkspaceMembership.objects.create(user=colleague, workspace=first, workspace_role=OWNER)
    set_agent_brands(colleague, [first.id])

    for who, brand, action in (
        (client, second, "create_task"),
        (client, first, "move_task"),
        (_client(colleague), first, "create_task"),
    ):
        _status, body = _confirm(who, "tasks_write", brand, action, token)
        assert body["error"]["code"] == INVALID_PARAMS, (brand.name, action)
        assert "Nothing was saved" in body["error"]["message"]

    PendingBatch.objects.filter(id=token).update(expires_at=timezone.now())
    _status, body = _confirm(client, "tasks_write", first, "create_task", token)
    assert "expired" in body["error"]["message"]
    assert not Task.objects.exists()


@pytest.mark.django_db
def test_an_entry_that_fails_when_the_batch_runs_says_so_and_the_others_are_saved(two_brands, asking):
    _user, client, first, _second = two_brands
    going = task_services.ensure_columns(first)[1]
    entries = [{"title": "Stays"}, {"title": "Its column goes", "column_id": str(going.id)}, {"title": "Stays too"}]
    token = _batch_token(client, first, entries)
    going.delete()

    done = _text(_confirm(client, "tasks_write", first, "create_task", token)[1])

    assert (done["saved"], done["failed"]) == (2, 1)
    assert [("id" in result, "error" in result) for result in done["results"]] == [
        (True, False),
        (False, True),
        (True, False),
    ]
    assert "send only them" in done["message"]
    assert sorted(Task.objects.values_list("title", flat=True)) == ["Stays", "Stays too"]


@pytest.mark.django_db
def test_a_batch_counts_each_entry_against_the_write_limit(two_brands, asking, settings, monkeypatch):
    _user, client, first, _second = two_brands
    token = _batch_token(client, first, [{"title": f"Task {number}"} for number in range(6)])
    # Derived from the environment's DEBUG in the base settings, so it is not on in every test run.
    settings.RATELIMIT_ENABLE = True
    monkeypatch.setattr("apps.api.limits.DEFAULT_WRITE_RATE", "4/m")

    _status, body = _confirm(client, "tasks_write", first, "create_task", token)

    assert body["error"]["code"] == INVALID_REQUEST and "write limit" in body["error"]["message"]
    assert not Task.objects.exists()
    assert PendingBatch.objects.get(id=token).claimed_at is None


@pytest.mark.django_db
def test_without_the_approval_step_a_batch_runs_at_once(two_brands):
    _user, client, first, _second = two_brands

    done = _text(_call(client, "ideas_write", _batch(first, "create_idea", [{"title": "A"}, {"title": "B"}]))[1])

    assert (done["saved"], done["failed"]) == (2, 0)
    saved = Idea.objects.for_workspace(first.id).filter(id__in=[result["id"] for result in done["results"]])
    assert sorted(saved.values_list("title", flat=True)) == ["A", "B"]
    assert not PendingBatch.objects.exists()
    assert '"batch"' in _text(_call(client, "ideas_write", {"action": "help"})[1])["how_to_call"]


@pytest.mark.django_db
def test_what_is_not_a_batch_is_refused(two_brands):
    _user, client, first, _second = two_brands

    for tool, call in (
        ("tasks_read", _batch(first, "list_tasks", [{}])),
        ("tasks_write", _batch(first, "create_task", ["a title"])),
        ("tasks_write", _batch(first, "create_task", [{"title": f"Task {n}"} for n in range(BATCH_LIMIT + 1)])),
    ):
        _status, body = _call(client, tool, call)
        assert body["error"]["code"] == INVALID_PARAMS, tool
    assert not Task.objects.exists()
