"""The task board: who may see and change it, moving cards, checklist and notifications."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from django.db.models import RestrictedError
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.notifications.models import EventType, Notification
from apps.organizations.models import Organization
from apps.tasks import services
from apps.tasks.models import Task, TaskChecklist, TaskColumn
from apps.workspaces.models import Workspace

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_english")]

Role = WorkspaceMembership.WorkspaceRole


@pytest.fixture
def _english(settings):
    settings.LANGUAGE_CODE = "en-us"


def _user(email, workspace, role):
    user = User.objects.create_user(email=email, password="x", tos_accepted_at=timezone.now())
    OrgMembership.objects.get_or_create(
        user=user, organization=workspace.organization, defaults={"org_role": OrgMembership.OrgRole.MEMBER}
    )
    WorkspaceMembership.objects.create(user=user, workspace=workspace, workspace_role=role)
    return user


def _client(user):
    client = Client()
    client.force_login(user)
    return client


@pytest.fixture
def workspace():
    org = Organization.objects.create(name="Acme")
    return Workspace.objects.create(organization=org, name="Acme Social")


@pytest.fixture
def owner(workspace):
    return _user("owner@example.com", workspace, Role.OWNER)


def _url(name, workspace, **kwargs):
    return reverse(f"tasks:{name}", kwargs={"workspace_id": workspace.id, **kwargs})


def test_first_visit_seeds_the_columns_and_lists_tasks(workspace, owner):
    services.create_task(workspace, owner, title="Write the launch brief")

    body = _client(owner).get(_url("board", workspace)).content.decode()

    assert [c.name for c in TaskColumn.objects.for_workspace(workspace.id)] == [
        "To do",
        "In progress",
        "In review",
        "Changes requested",
        "Ready to publish",
    ]
    assert "Write the launch brief" in body


def test_a_client_cannot_open_the_board(workspace):
    client_user = _user("client@example.com", workspace, Role.CLIENT)

    assert _client(client_user).get(_url("board", workspace)).status_code == 403


def test_a_viewer_sees_the_board_but_cannot_change_it(workspace, owner):
    viewer = _user("viewer@example.com", workspace, Role.VIEWER)
    task = services.create_task(workspace, owner, title="Plan")
    client = _client(viewer)

    assert client.get(_url("board", workspace)).status_code == 200
    assert client.post(_url("task_create", workspace), {"title": "Nope"}).status_code == 403
    assert client.post(_url("task_delete", workspace, task_id=task.id)).status_code == 403
    assert Task.objects.filter(pk=task.pk).exists()


def test_the_card_menu_moves_to_the_other_columns_and_deletes_only_for_editors(workspace, owner):
    task = services.create_task(workspace, owner, title="Plan")
    viewer = _user("viewer@example.com", workspace, Role.VIEWER)
    other_columns = TaskColumn.objects.for_workspace(workspace.id).exclude(pk=task.column_id)

    body = _client(owner).get(_url("board", workspace)).content.decode()
    seen = _client(viewer).get(_url("board", workspace)).content.decode()

    assert "Open task" in body and "Open task" in seen
    for column in other_columns:
        assert f"moveTask('{task.id}', '{column.id}')" in body
    assert f"moveTask('{task.id}', '{task.column_id}')" not in body
    assert _url("task_delete", workspace, task_id=task.id) in body
    assert f"moveTask('{task.id}'" not in seen
    assert _url("task_delete", workspace, task_id=task.id) not in seen
    assert "open-new-item" not in seen


def test_tasks_of_another_workspace_are_not_reachable(workspace, owner):
    other = Workspace.objects.create(organization=workspace.organization, name="Other")
    WorkspaceMembership.objects.create(user=owner, workspace=other, workspace_role=Role.OWNER)
    task = services.create_task(workspace, owner, title="Secret")
    other_column = services.ensure_columns(other)[1]
    client = _client(owner)

    assert client.get(_url("task_detail", other, task_id=task.id)).status_code == 404
    assert client.post(_url("task_update", other, task_id=task.id), {"title": "Hijacked"}).status_code == 404
    # A column of another workspace can't receive this workspace's task.
    assert (
        client.post(
            _url("task_move", workspace, task_id=task.id), {"column": other_column.id, "position": 0}
        ).status_code
        == 404
    )
    task.refresh_from_db()
    assert task.title == "Secret"


def test_moving_to_the_done_column_completes_the_task_and_back_reopens_it(workspace, owner):
    task = services.create_task(workspace, owner, title="Ship")
    todo, _progress, _review, _changes, done = services.ensure_columns(workspace)
    client = _client(owner)

    client.post(_url("task_move", workspace, task_id=task.id), {"column": done.id, "position": 0})
    task.refresh_from_db()
    assert task.column == done and task.completed_at is not None

    client.post(_url("task_move", workspace, task_id=task.id), {"column": todo.id, "position": 0})
    task.refresh_from_db()
    assert task.column == todo and task.completed_at is None


def test_moving_renumbers_the_target_column(workspace, owner):
    first = services.create_task(workspace, owner, title="First")
    services.create_task(workspace, owner, title="Second")
    third = services.create_task(workspace, owner, title="Third")
    column = first.column

    _client(owner).post(_url("task_move", workspace, task_id=third.id), {"column": column.id, "position": 0})

    ordered = list(Task.objects.filter(column=column).order_by("position").values_list("title", flat=True))
    assert ordered == ["Third", "First", "Second"]


def test_only_members_who_create_content_can_be_assigned(workspace, owner):
    editor = _user("editor@example.com", workspace, Role.EDITOR)
    viewer = _user("viewer@example.com", workspace, Role.VIEWER)
    outsider = User.objects.create_user(email="out@example.com", password="x")
    task = services.create_task(workspace, owner, title="Design")

    _client(owner).post(
        _url("task_update", workspace, task_id=task.id),
        {"assignees_sent": "1", "assignees": [str(editor.pk), str(viewer.pk), str(outsider.pk)]},
    )

    assert list(task.assignees.all()) == [editor]


def test_a_new_assignee_is_notified_once(workspace, owner):
    editor = _user("editor@example.com", workspace, Role.EDITOR)
    task = services.create_task(workspace, owner, title="Design")
    url = _url("task_update", workspace, task_id=task.id)
    client = _client(owner)

    client.post(url, {"assignees_sent": "1", "assignees": [str(editor.pk)]})
    client.post(url, {"assignees_sent": "1", "assignees": [str(editor.pk), str(owner.pk)]})

    notes = Notification.objects.filter(user=editor, event_type=EventType.TASK_ASSIGNED)
    assert notes.count() == 1
    assert str(task.pk) in notes.get().data["action_url"]
    # Assigning yourself doesn't notify you.
    assert not Notification.objects.filter(user=owner, event_type=EventType.TASK_ASSIGNED).exists()


def test_checklist_add_toggle_and_remove(workspace, owner):
    task = services.create_task(workspace, owner, title="Prepare")
    client = _client(owner)

    body = client.post(_url("item_add", workspace, task_id=task.id), {"text": "Find photos"}).content.decode()
    assert "Find photos" in body
    item = task.checklist.get()

    client.post(_url("item_toggle", workspace, task_id=task.id, item_id=item.id))
    item.refresh_from_db()
    assert item.is_done and item.done_by == owner

    client.post(_url("item_delete", workspace, task_id=task.id, item_id=item.id))
    assert not task.checklist.exists()


def test_deleting_a_column_sends_its_tasks_to_the_column_beside_it(workspace, owner):
    todo, progress, _review, _changes, _done = services.ensure_columns(workspace)
    kept = services.create_task(workspace, owner, title="Already there", column=todo)
    first = services.create_task(workspace, owner, title="First", column=progress)
    second = services.create_task(workspace, owner, title="Second", column=progress)
    services.move_task(second, progress, 1, owner)

    response = _client(owner).post(_url("column_delete", workspace, column_id=progress.id))

    assert "showToast" in response["HX-Trigger"]
    assert not TaskColumn.objects.filter(pk=progress.id).exists()
    ordered = list(Task.objects.filter(column=todo).order_by("position").values_list("pk", flat=True))
    assert ordered == [kept.pk, first.pk, second.pk]


def test_the_first_column_hands_its_tasks_to_the_next_and_the_last_column_stays(workspace, owner):
    todo, progress, review, changes, done = services.ensure_columns(workspace)
    task = services.create_task(workspace, owner, title="Move me", column=todo)

    _client(owner).post(_url("column_delete", workspace, column_id=todo.id))
    task.refresh_from_db()
    assert task.column == progress

    for column in (progress, review, changes):
        _client(owner).post(_url("column_delete", workspace, column_id=column.id))
    response = _client(owner).post(_url("column_delete", workspace, column_id=done.id))

    assert "showToast" in response["HX-Trigger"]
    assert TaskColumn.objects.filter(pk=done.id).exists()
    task.refresh_from_db()
    assert task.column == done and task.completed_at is not None


def test_a_column_that_holds_tasks_is_not_deleted_on_its_own(workspace, owner):
    todo, *_others = services.ensure_columns(workspace)
    services.create_task(workspace, owner, title="Still on the board", column=todo)

    with pytest.raises(RestrictedError):
        todo.delete()


def test_a_brand_is_deleted_with_the_tasks_on_its_board(workspace, owner):
    Workspace.objects.create(organization=workspace.organization, name="The brand that stays")
    task = services.create_task(workspace, owner, title="Goes with the brand")

    response = _client(owner).post(
        reverse("workspaces:settings", kwargs={"workspace_id": workspace.id}), {"action": "delete_workspace"}
    )

    assert response.status_code == 302
    assert not Workspace.objects.filter(pk=workspace.pk).exists()
    assert not Task.objects.filter(pk=task.pk).exists()
    assert not TaskColumn.objects.filter(workspace_id=workspace.pk).exists()


def test_an_organization_is_deleted_with_the_tasks_on_its_boards(workspace, owner):
    organization = workspace.organization
    task = services.create_task(workspace, owner, title="Goes with the organization")

    organization.hard_delete()

    assert not Organization.objects.filter(pk=organization.pk).exists()
    assert not Task.objects.filter(pk=task.pk).exists()


def test_a_column_takes_a_colour_only_from_the_palette(workspace, owner):
    column = services.ensure_columns(workspace)[0]
    client = _client(owner)

    client.post(_url("column_rename", workspace, column_id=column.id), {"tone": "success"})
    client.post(_url("column_rename", workspace, column_id=column.id), {"tone": "url(evil)"})

    column.refresh_from_db()
    assert column.tone == "success" and column.name == "To do"


def test_another_workspace_cannot_delete_or_recolour_a_column(workspace, owner):
    other = Workspace.objects.create(organization=workspace.organization, name="Other")
    foreign = services.ensure_columns(other)[0]
    client = _client(owner)

    assert client.post(_url("column_delete", workspace, column_id=foreign.id)).status_code == 404
    assert client.post(_url("column_rename", workspace, column_id=foreign.id), {"tone": "error"}).status_code == 404
    foreign.refresh_from_db()
    assert foreign.tone == "brand"


@override_settings(LANGUAGE_CODE="en-us")
def test_due_reminder_goes_out_once_per_due_date(workspace, owner):
    editor = _user("editor@example.com", workspace, Role.EDITOR)
    today = date(2026, 5, 4)
    task = services.create_task(
        workspace, owner, title="Mother's Day arts", due_date=today + timedelta(days=1), assignees=[editor]
    )
    services.create_task(workspace, owner, title="Later", due_date=today + timedelta(days=5), assignees=[editor])

    assert services.send_due_reminders(today) == 1
    assert services.send_due_reminders(today) == 0

    task.due_date = today + timedelta(days=2)
    task.save()
    assert services.send_due_reminders(today + timedelta(days=1)) == 1


def test_the_filter_bar_names_the_active_filters_and_keeps_the_other_one(workspace, owner):
    services.create_task(workspace, owner, title="Urgent one", priority=Task.Priority.HIGH, assignees=[owner])
    services.create_task(workspace, owner, title="Calm one", priority=Task.Priority.LOW, assignees=[owner])

    body = (
        _client(owner)
        .get(_url("board", workspace), {"assignee": "me", "priority": "high", "task": "x"})
        .content.decode()
    )

    assert "Urgent one" in body and "Calm one" not in body
    assert "Priority: High" in body
    # Each pill clears its own filter, keeps the other and drops the card to open.
    assert 'href="?priority=high"' in body
    assert 'href="?assignee=me"' in body


def test_the_board_filters_by_a_tag_of_the_brand_and_ignores_one_it_does_not_have(workspace, owner):
    services.create_task(workspace, owner, title="Launch teaser", tags=["launch"], priority=Task.Priority.HIGH)
    services.create_task(workspace, owner, title="Weekly recipe", tags=["recipes"], priority=Task.Priority.HIGH)
    board = _url("board", workspace)

    body = _client(owner).get(board, {"tag": "launch", "priority": "high"}).content.decode()

    assert "Launch teaser" in body and "Weekly recipe" not in body
    assert "Tag: launch" in body
    # The pill clears the tag and keeps the other filter; the menu offers the brand's other tags.
    assert 'href="?priority=high"' in body
    assert 'href="?tag=recipes&amp;priority=high"' in body

    body = _client(owner).get(board, {"tag": "of another brand"}).content.decode()

    assert "Launch teaser" in body and "Weekly recipe" in body
    assert "Tag: of another brand" not in body


def test_an_unknown_priority_is_ignored(workspace, owner):
    services.create_task(workspace, owner, title="Any task")

    body = _client(owner).get(_url("board", workspace), {"priority": "urgent"}).content.decode()

    assert "Any task" in body and "Priority: " not in body


def test_a_new_column_goes_right_after_the_one_its_menu_belongs_to(workspace, owner):
    todo, progress, review, _changes, done = services.ensure_columns(workspace)
    client = _client(owner)

    client.post(_url("column_create", workspace), {"name": "Waiting", "after": progress.id})
    client.post(_url("column_create", workspace), {"name": "Archive"})

    names = [c.name for c in TaskColumn.objects.for_workspace(workspace.id)]
    assert names == ["To do", "In progress", "Waiting", "In review", "Changes requested", "Ready to publish", "Archive"]
    positions = list(TaskColumn.objects.for_workspace(workspace.id).values_list("position", flat=True))
    assert positions == list(range(7))


def test_a_new_column_cannot_be_placed_after_another_workspaces_column(workspace, owner):
    other = Workspace.objects.create(organization=workspace.organization, name="Other")
    foreign = services.ensure_columns(other)[0]

    response = _client(owner).post(_url("column_create", workspace), {"name": "Sneaky", "after": foreign.id})

    assert response.status_code == 404
    assert not TaskColumn.objects.filter(name="Sneaky").exists()


def test_the_add_task_window_saves_its_fields_in_the_column_it_was_opened_for(workspace, owner):
    editor = _user("editor@example.com", workspace, Role.EDITOR)
    column = services.ensure_columns(workspace)[1]

    response = _client(owner).post(
        _url("task_create", workspace),
        {
            "title": "Shoot the reel",
            "column": column.id,
            "description": "Two takes, vertical.",
            "priority": "high",
            "due_date": "2026-12-01",
            "assignees": [editor.pk],
        },
    )

    assert "taskCreated" in response["HX-Trigger"]
    task = Task.objects.get(title="Shoot the reel")
    assert task.column == column and task.description == "Two takes, vertical."
    assert task.priority == "high" and task.due_date == date(2026, 12, 1)
    assert list(task.assignees.all()) == [editor]


def test_the_add_task_window_ignores_what_is_not_valid(workspace, owner):
    outsider = User.objects.create_user(email="out@example.com", password="x", tos_accepted_at=timezone.now())

    response = _client(owner).post(
        _url("task_create", workspace),
        {"title": "Loose", "priority": "urgent", "due_date": "2026-13-01", "assignees": [outsider.pk]},
    )
    blank = _client(owner).post(_url("task_create", workspace), {"title": "  "})

    task = Task.objects.get(title="Loose")
    assert task.priority == "medium" and task.due_date is None and not task.assignees.exists()
    assert response.status_code == 204
    assert "taskCreated" not in blank["HX-Trigger"]


def test_the_new_task_window_saves_tags_and_named_checklists_and_the_brand_keeps_the_new_tags(workspace, owner):
    import json

    from apps.composer.models import Tag

    _client(owner).post(
        _url("task_create", workspace),
        {
            "title": "Black Friday reel",
            "tags": ["#blackfriday", " promo ", "promo", ""],
            "checklists": json.dumps(
                [
                    {"title": "Shooting", "items": ["Write the script", "  ", "Shoot"]},
                    {"title": "", "items": ["Send to the client"]},
                ]
            ),
        },
    )

    task = Task.objects.get(title="Black Friday reel")
    assert task.tags == ["blackfriday", "promo"]
    lists = [(c.title, [i.text for i in c.items.order_by("position")]) for c in task.checklists.all()]
    assert lists == [("Shooting", ["Write the script", "Shoot"]), ("Checklist 2", ["Send to the client"])]
    assert set(Tag.objects.for_workspace(workspace.id).values_list("name", flat=True)) >= {"blackfriday", "promo"}


def test_malformed_checklists_are_ignored(workspace, owner):
    for value in ("not json", '{"title": "x"}', '[1, "two", {"items": "nope"}]'):
        _client(owner).post(_url("task_create", workspace), {"title": f"Loose {value}", "checklists": value})

    assert Task.objects.filter(title__startswith="Loose").count() == 3
    lists = list(TaskChecklist.objects.filter(task__title__startswith="Loose").values_list("title", flat=True))
    assert lists == ["Checklist 1"]
    assert services.clean_checklists([{"title": "x", "items": ["a"]}] * 20)[-1]["title"] == "x"
    assert len(services.clean_checklists([{"title": "x", "items": ["a"]}] * 20)) == services.MAX_CHECKLISTS


def test_named_checklists_are_added_renamed_filled_and_deleted_in_the_task(workspace, owner):
    task = services.create_task(workspace, owner, title="Launch", items=[{"text": "Loose item"}])
    client = _client(owner)

    client.post(_url("checklist_add", workspace, task_id=task.id), {"title": "Shooting"})
    checklist = task.checklists.get()
    client.post(_url("item_add", workspace, task_id=task.id), {"text": "Book the studio", "checklist": checklist.id})
    body = client.post(
        _url("checklist_update", workspace, task_id=task.id, checklist_id=checklist.id), {"title": "Recording"}
    ).content.decode()

    assert "Recording" in body and "Loose item" in body and "Book the studio" in body
    assert list(checklist.items.values_list("text", flat=True)) == ["Book the studio"]

    client.post(_url("checklist_delete", workspace, task_id=task.id, checklist_id=checklist.id))
    assert not task.checklists.exists()
    assert list(task.checklist.values_list("text", flat=True)) == ["Loose item"]


def test_a_checklist_of_another_task_or_workspace_is_out_of_reach(workspace, owner):
    task = services.create_task(workspace, owner, title="Mine")
    other_task = services.create_task(workspace, owner, title="Other", checklists=[{"title": "Theirs", "items": []}])
    foreign = other_task.checklists.get()
    other_ws = Workspace.objects.create(organization=workspace.organization, name="Other")
    elsewhere = services.create_task(other_ws, owner, title="Far", checklists=[{"title": "Far list", "items": []}])
    client = _client(owner)

    assert (
        client.post(
            _url("item_add", workspace, task_id=task.id), {"text": "Sneak", "checklist": foreign.id}
        ).status_code
        == 404
    )
    assert (
        client.post(
            _url("checklist_delete", workspace, task_id=elsewhere.id, checklist_id=elsewhere.checklists.get().id)
        ).status_code
        == 404
    )
    assert not task.checklist.exists() and elsewhere.checklists.exists()


def test_tags_are_capped_and_trimmed():
    tags = services.clean_tags([f"tag{i}" for i in range(30)] + ["x" * 80])
    assert len(tags) == services.MAX_TASK_TAGS
    assert services.clean_tags(["x" * 80]) == ["x" * services.MAX_TAG_LENGTH]


def test_the_task_detail_replaces_the_tags(workspace, owner):
    task = services.create_task(workspace, owner, title="Tagged", tags=["old"])

    _client(owner).post(_url("task_update", workspace, task_id=task.id), {"tags_sent": "1", "tags": ["new", "#fresh"]})
    task.refresh_from_db()
    assert task.tags == ["new", "fresh"]

    _client(owner).post(_url("task_update", workspace, task_id=task.id), {"tags_sent": "1"})
    task.refresh_from_db()
    assert task.tags == []


def test_the_board_script_closes_a_deleted_task_and_filters_the_search(workspace, owner):
    """A deleted task answers "closeTask"; the page must still listen for it (and keep its search)."""
    body = _client(owner).get(_url("board", workspace)).content.decode()

    assert "addEventListener('closeTask'" in body
    assert "applySearch() {" in body


def test_saving_the_task_window_saves_every_field_and_closes_it(workspace, owner):
    editor = _user("editor@example.com", workspace, Role.EDITOR)
    todo, progress, _review, _changes, _done = services.ensure_columns(workspace)
    task = services.create_task(workspace, owner, title="Draft", column=todo, tags=["old"], assignees=[owner])

    response = _client(owner).post(
        _url("task_update", workspace, task_id=task.id),
        {
            "save": "1",
            "title": "Final",
            "description": "Brief",
            "post_caption": "Caption",
            "priority": "low",
            "due_date": "2026-12-05",
            "column": progress.id,
            "assignees_sent": "1",
            "assignees": [editor.pk],
            "tags_sent": "1",
            "tags": ["new"],
        },
    )

    triggers = response["HX-Trigger"]
    assert "closeTask" in triggers and "showToast" in triggers
    task.refresh_from_db()
    assert (task.title, task.description, task.post_caption, task.priority) == ("Final", "Brief", "Caption", "low")
    assert task.due_date == date(2026, 12, 5) and task.column == progress and task.tags == ["new"]
    assert list(task.assignees.all()) == [editor]


def test_the_task_window_shows_the_shared_fields_and_a_save_bar(workspace, owner):
    task = services.create_task(workspace, owner, title="Window", tags=["campaign"])

    body = _client(owner).get(_url("task_detail", workspace, task_id=task.id)).content.decode()

    assert 'name="save"' in body and 'id="edit-task-title"' in body
    assert "campaign" in body  # the tags start from the task (data-initial)


def test_a_checklist_item_keeps_its_description_through_copies_and_a_new_count(workspace, owner):
    import json

    _client(owner).post(
        _url("task_create", workspace),
        {
            "title": "Christmas",
            "checklists": json.dumps(
                [
                    {
                        "title": "Stories",
                        "items": [
                            {"text": "Cover", "note": "  Gift idea\nwith a link " + "x" * 300},
                            {"text": "Slide", "note": "Price strip", "count": 2},
                            {"text": "Plain", "note": ""},
                        ],
                    }
                ]
            ),
        },
    )

    task = Task.objects.get(title="Christmas")
    texts = [item.text for item in task.checklist.order_by("position")]
    assert (
        texts[0].startswith("Cover — Gift idea with a link x")
        and len(texts[0]) == len("Cover — ") + services.MAX_ITEM_NOTE
    )
    assert texts[1:] == ["Slide 1/2 — Price strip", "Slide 2/2 — Price strip", "Plain"]
    rows = services.checklist_groups(task, list(task.checklist.order_by("position")))[-1]["rows"]
    assert rows[1]["set"]["label"] == "Slide" and rows[1]["set"]["note"] == "Price strip"

    services.set_item_count(task.checklist.get(text="Slide 1/2 — Price strip"), 3)

    assert [item.text for item in task.checklist.order_by("position")][1:4] == [
        "Slide 1/3 — Price strip",
        "Slide 2/3 — Price strip",
        "Slide 3/3 — Price strip",
    ]


def test_an_items_description_and_title_are_edited_for_its_whole_set(workspace, owner):
    task = services.create_task(workspace, owner, title="Christmas")
    checklist = services.add_checklist(task, "Stories")
    for text in ("Slide 1/2 — Price strip", "Slide 2/2 — Price strip", "Cover"):
        services.add_item(task, text, checklist)
    first, second, cover = task.checklist.order_by("position")
    first.accepts_file = True
    first.save(update_fields=["accepts_file"])
    client = _client(owner)

    def settings(item, data):
        return client.post(_url("item_settings", workspace, task_id=task.id, item_id=item.id), data)

    assert settings(second, {"note": "  Gift idea " + "x" * 300}).status_code == 200
    settings(cover, {"note": "With the logo"})

    texts = [item.text for item in task.checklist.order_by("position")]
    assert texts[0].startswith("Slide 1/2 — Gift idea x") and texts[1].startswith("Slide 2/2 — Gift idea x")
    assert texts[2] == "Cover — With the logo"
    first.refresh_from_db()
    assert first.accepts_file, "the description alone leaves the item's settings as they were"

    settings(first, {"note": ""})
    settings(cover, {"text": " Opening ", "note": "With the logo"})
    settings(second, {"text": "Frame", "note": ""})

    assert [item.text for item in task.checklist.order_by("position")] == [
        "Frame 1/2",
        "Frame 2/2",
        "Opening — With the logo",
    ]


def test_an_items_description_of_another_workspace_is_out_of_reach(workspace, owner):
    other = Workspace.objects.create(organization=Organization.objects.create(name="Other"), name="Other brand")
    task = services.create_task(other, _user("else@example.com", other, Role.OWNER), title="Theirs")
    item = services.add_item(task, "Cover")

    response = _client(owner).post(
        _url("item_settings", workspace, task_id=task.id, item_id=item.id), {"note": "Mine now"}
    )

    item.refresh_from_db()
    assert response.status_code == 404 and item.text == "Cover"


def test_an_item_that_asks_for_a_file_takes_its_quantity_in_its_settings(workspace, owner):
    task = services.create_task(workspace, owner, title="Christmas")
    item = services.add_item(task, "Banner — Red", services.add_checklist(task, "Site"))

    response = _client(owner).post(
        _url("item_settings", workspace, task_id=task.id, item_id=item.id),
        {"accepts_file": "1", "width": "1200", "height": "628", "count": "3"},
    )

    assert response.status_code == 200
    assert [
        (piece.text, piece.accepts_file, piece.width, piece.height) for piece in task.checklist.order_by("position")
    ] == [
        ("Banner 1/3 — Red", True, 1200, 628),
        ("Banner 2/3 — Red", True, 1200, 628),
        ("Banner 3/3 — Red", True, 1200, 628),
    ]
