"""The task board and the idea board through MCP.

The tools call what the web boards call, so these tests are about what the
tools add: the brand each card stays in, the permission asked, and what is
refused instead of being dropped in silence.
"""

from __future__ import annotations

import pytest

from apps.composer.models import Idea, IdeaGroup
from apps.mcp.protocol import INVALID_PARAMS
from apps.mcp.tests.test_brands import _brand, _call, _client, _text
from apps.mcp.tests.test_oauth_auth import _make_user_with_workspace
from apps.members.models import WorkspaceMembership
from apps.oauth_server.services import set_agent_brands
from apps.tasks import services as task_services
from apps.tasks.models import Task, TaskColumn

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


def _texts(task, title):
    return [
        item["text"] for checklist in task["checklists"] if checklist["title"] == title for item in checklist["items"]
    ]


@pytest.mark.django_db
def test_a_task_s_checklists_are_edited(two_brands):
    _user, client, first, _second = two_brands
    created = _text(_call(client, "create_task", _in(first, title="Launch", arts=[{"format": "ig_story"}]))[1])
    story = created["checklists"][0]["items"][0]

    task = _text(
        _call(
            client,
            "add_task_checklist",
            _in(first, task_id=created["id"], title="Before", items=["Script", {"text": "Logo", "accepts_file": True}]),
        )[1]
    )
    before = next(checklist for checklist in task["checklists"] if checklist["title"] == "Before")
    script, logo = before["items"]
    assert (script["text"], script["takes_file"], logo["takes_file"]) == ("Script", False, True)

    _call(client, "update_task_checklist", _in(first, checklist_id=before["id"], title="Prepare"))
    task = _text(_call(client, "add_task_items", _in(first, checklist_id=before["id"], items=["Location"]))[1])
    assert _texts(task, "Prepare") == ["Script", "Logo", "Location"]

    # Text and note; then a file of a size, three of them.
    _call(client, "update_task_item", _in(first, item_id=script["id"], text="Final script", note="Two pages"))
    task = _text(
        _call(
            client, "update_task_item", _in(first, item_id=logo["id"], width=500, height=500, count=3, note="Vector")
        )[1]
    )
    assert _texts(task, "Prepare") == [
        "Final script — Two pages",
        "Logo 1/3 — Vector",
        "Logo 2/3 — Vector",
        "Logo 3/3 — Vector",
        "Location",
    ]
    assert {(i["width"], i["height"]) for i in task["checklists"][-1]["items"] if i["takes_file"]} == {(500, 500)}

    # An art: its note and how many, never its name or size.
    task = _text(_call(client, "update_task_item", _in(first, item_id=story["id"], count=2, note="Teaser"))[1])
    pieces = task["checklists"][0]["items"]
    assert [p["text"] for p in pieces] == [f"{story['text']} {n}/2 — Teaser" for n in (1, 2)]
    assert {(p["format"], p["width"], p["height"]) for p in pieces} == {("ig_story", 1080, 1920)}
    for refused in ({"text": "Other"}, {"width": 10, "height": 10}, {"accepts_file": False}):
        assert _call(client, "update_task_item", _in(first, item_id=story["id"], **refused))[1]["error"]["code"] == (
            INVALID_PARAMS
        )
    # A quantity or a size on an item that asks for no file.
    location = task["checklists"][-1]["items"][-1]
    for refused in ({"count": 2}, {"width": 10, "height": 10}):
        _status, body = _call(client, "update_task_item", _in(first, item_id=location["id"], **refused))
        assert body["error"]["code"] == INVALID_PARAMS

    # More arts: a new format joins its network's checklist; one already asked for is refused.
    task = _text(_call(client, "add_task_arts", _in(first, task_id=created["id"], arts=[{"format": "ig_profile"}]))[1])
    assert [i["format"] for i in task["checklists"][0]["items"]] == ["ig_story", "ig_story", "ig_profile"]
    _status, body = _call(client, "add_task_arts", _in(first, task_id=created["id"], arts=[{"format": "ig_story"}]))
    assert body["error"]["code"] == INVALID_PARAMS

    task = _text(_call(client, "delete_task_item", _in(first, item_id=location["id"]))[1])
    assert "Location" not in _texts(task, "Prepare")
    task = _text(_call(client, "delete_task_checklist", _in(first, checklist_id=before["id"]))[1])
    assert [checklist["title"] for checklist in task["checklists"]] == ["Instagram"]


@pytest.mark.django_db
def test_a_checklist_of_one_brand_cannot_be_edited_from_another(two_brands):
    _user, client, first, second = two_brands
    created = _text(
        _call(client, "create_task", _in(first, title="Theirs", checklists=[{"title": "Steps", "items": ["One"]}]))[1]
    )
    checklist = created["checklists"][0]
    item = checklist["items"][0]
    calls = [
        ("add_task_checklist", {"task_id": created["id"], "title": "Mine"}),
        ("update_task_checklist", {"checklist_id": checklist["id"], "title": "Mine"}),
        ("delete_task_checklist", {"checklist_id": checklist["id"]}),
        ("add_task_items", {"checklist_id": checklist["id"], "items": ["Two"]}),
        ("update_task_item", {"item_id": item["id"], "text": "Mine"}),
        ("delete_task_item", {"item_id": item["id"]}),
        ("add_task_arts", {"task_id": created["id"], "arts": [{"format": "ig_story"}]}),
    ]
    for name, arguments in calls:
        _status, body = _call(client, name, _in(second, **arguments))
        assert body["error"]["code"] == INVALID_PARAMS, name
    task = Task.objects.get(id=created["id"])
    assert list(task.checklists.values_list("title", flat=True)) == ["Steps"]
    assert list(task.checklist.values_list("text", flat=True)) == ["One"]


@pytest.mark.django_db
def test_ticking_an_item_starts_the_work(two_brands):
    _user, client, first, _second = two_brands
    created = _text(
        _call(client, "create_task", _in(first, title="Write", checklists=[{"title": "Steps", "items": ["Draft"]}]))[1]
    )
    item_id = created["checklists"][0]["items"][0]["id"]

    after = _text(_call(client, "set_task_item_done", _in(first, item_id=item_id, done=True))[1])

    assert after["checklists"][0]["items"][0]["is_done"] is True
    assert after["column_id"] != created["column_id"]


@pytest.mark.django_db
def test_a_task_of_one_brand_cannot_be_reached_from_another(two_brands):
    _user, client, first, second = two_brands
    created = _text(_call(client, "create_task", _in(first, title="Only here"))[1])
    second_column = _text(_call(client, "list_tasks", _in(second))[1])["columns"][0]["id"]

    for tool, arguments in (
        ("get_task", {"task_id": created["id"]}),
        ("update_task", {"task_id": created["id"], "title": "Taken"}),
        ("move_task", {"task_id": created["id"], "column_id": second_column}),
    ):
        _status, body = _call(client, tool, _in(second, **arguments))
        assert body["error"]["code"] == INVALID_PARAMS, tool

    # Nor moved, from its own brand, into a column of the other one.
    _status, body = _call(client, "move_task", _in(first, task_id=created["id"], column_id=second_column))
    assert body["error"]["code"] == INVALID_PARAMS
    task = Task.objects.get(id=created["id"])
    assert task.title == "Only here" and task.column.workspace_id == first.id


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

    for tool, arguments in (
        ("list_tasks", {}),
        ("create_task", {"title": "No"}),
        ("list_ideas", {}),
        ("create_idea", {"title": "No"}),
    ):
        _status, body = _call(client, tool, arguments)
        assert "Permission denied: create_posts" in body["error"]["message"], tool
    assert not Task.objects.filter(workspace=watched).exists()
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
