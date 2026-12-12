"""The task board as a calendar: the days a task takes, the weeks it crosses, the
brand it belongs to, and the start date that may not pass the due date."""

from __future__ import annotations

from datetime import date

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.members.models import OrgMembership, WorkspaceMembership
from apps.organizations.models import Organization
from apps.tasks import services
from apps.tasks.models import Task
from apps.workspaces.models import Workspace

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("_english")]

NOVEMBER = date(2026, 11, 1)


@pytest.fixture
def _english(settings):
    settings.LANGUAGE_CODE = "en-us"


def _brand(name, email):
    org = Organization.objects.create(name=name)
    workspace = Workspace.objects.create(organization=org, name=name)
    user = User.objects.create_user(email=email, password="x", tos_accepted_at=timezone.now())
    OrgMembership.objects.create(user=user, organization=org, org_role=OrgMembership.OrgRole.OWNER)
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    return workspace, user


@pytest.fixture
def brand():
    return _brand("Acme", "owner@example.com")


def _client(user):
    client = Client()
    client.force_login(user)
    return client


def _url(name, workspace, **kwargs):
    return reverse(f"tasks:{name}", kwargs={"workspace_id": workspace.id, **kwargs})


def _bars(calendar):
    """Every bar of the month as (title, first day of the week, grid column, span, lane)."""
    return [
        (bar["task"].title, week["days"][0], bar["column"], bar["span"], bar["lane"])
        for week in calendar["weeks"]
        for bar in week["bars"]
    ]


def test_a_task_takes_every_day_from_its_start_to_its_due_date_across_weeks(brand):
    workspace, owner = brand
    services.create_task(workspace, owner, title="Campaign", start_date=date(2026, 11, 12), due_date=date(2026, 11, 17))

    calendar = services.board_calendar(workspace, NOVEMBER)

    # Thursday to Sunday of one week, then Monday and Tuesday of the next.
    assert _bars(calendar) == [
        ("Campaign", date(2026, 11, 9), 4, 4, 0),
        ("Campaign", date(2026, 11, 16), 1, 2, 0),
    ]
    first, second = (bar for week in calendar["weeks"] for bar in week["bars"])
    assert (first["starts"], first["ends"]) == (True, False)
    assert (second["starts"], second["ends"]) == (False, True)


def test_a_task_with_only_a_due_date_sits_on_that_day(brand):
    workspace, owner = brand
    services.create_task(workspace, owner, title="Caption", due_date=date(2026, 11, 18))

    assert _bars(services.board_calendar(workspace, NOVEMBER)) == [("Caption", date(2026, 11, 16), 3, 1, 0)]


def test_tasks_sharing_days_never_share_a_row(brand):
    workspace, owner = brand
    services.create_task(workspace, owner, title="Long", start_date=date(2026, 11, 16), due_date=date(2026, 11, 20))
    services.create_task(workspace, owner, title="Early", due_date=date(2026, 11, 17))
    services.create_task(workspace, owner, title="Late", due_date=date(2026, 11, 19))

    lanes = {title: lane for title, _week, _column, _span, lane in _bars(services.board_calendar(workspace, NOVEMBER))}

    # The two short ones don't touch each other, so they share the row under the long one.
    assert lanes == {"Long": 0, "Early": 1, "Late": 1}


def test_open_tasks_without_any_date_are_listed_apart(brand):
    workspace, owner = brand
    services.create_task(workspace, owner, title="Someday")
    done = next(c for c in services.ensure_columns(workspace) if c.is_done)
    services.create_task(workspace, owner, title="Finished long ago", column=done)

    calendar = services.board_calendar(workspace, NOVEMBER)

    assert [task.title for task in calendar["undated"]] == ["Someday"]
    assert _bars(calendar) == []


def test_the_calendar_shows_only_the_brand_s_own_tasks(brand):
    workspace, owner = brand
    other, stranger = _brand("Other", "stranger@example.com")
    services.create_task(other, stranger, title="Theirs", due_date=date(2026, 11, 18))
    services.create_task(other, stranger, title="Theirs, undated")
    services.create_task(workspace, owner, title="Ours", due_date=date(2026, 11, 18))

    calendar = services.board_calendar(workspace, NOVEMBER)
    body = _client(owner).get(_url("board", workspace), {"view": "calendar", "month": "2026-11"}).content.decode()

    assert [title for title, *_rest in _bars(calendar)] == ["Ours"]
    assert calendar["undated"] == []
    assert "Ours" in body and "Theirs" not in body


def test_the_calendar_keeps_the_board_s_filters(brand):
    workspace, owner = brand
    mine = services.create_task(workspace, owner, title="Mine", due_date=date(2026, 11, 18), assignees=[owner])
    services.create_task(workspace, owner, title="Nobody's", due_date=date(2026, 11, 18))
    services.create_task(workspace, owner, title="Urgent", due_date=date(2026, 11, 19), priority=Task.Priority.HIGH)
    services.create_task(workspace, owner, title="Tagged", due_date=date(2026, 11, 20), tags=["launch"])

    by_person = services.board_calendar(workspace, NOVEMBER, assignee_id=owner.pk)
    by_priority = services.board_calendar(workspace, NOVEMBER, priority=Task.Priority.HIGH)
    by_tag = services.board_calendar(workspace, NOVEMBER, tag="launch")

    assert [bar["task"].pk for week in by_person["weeks"] for bar in week["bars"]] == [mine.pk]
    assert [title for title, *_rest in _bars(by_priority)] == ["Urgent"]
    assert [title for title, *_rest in _bars(by_tag)] == ["Tagged"]


def test_the_view_chosen_is_remembered_and_a_bad_month_falls_back_to_this_one(brand):
    workspace, owner = brand
    client = _client(owner)

    def view(**params):
        return client.get(_url("board", workspace), params).context["board_view"]

    assert view() == "board"
    asked = client.get(_url("board", workspace), {"view": "calendar", "month": "9999-13"})
    assert asked.status_code == 200
    assert asked.context["calendar_month"] == timezone.localdate().replace(day=1)
    assert view() == "calendar"
    assert view(view="board") == "board"
    assert view() == "board"


def test_a_start_date_after_the_due_date_is_refused_by_the_task_windows(brand):
    workspace, owner = brand
    client = _client(owner)
    task = services.create_task(workspace, owner, title="Plan", due_date=date(2026, 11, 18))

    created = client.post(
        _url("task_create", workspace), {"title": "Backwards", "start_date": "2026-11-20", "due_date": "2026-11-18"}
    )
    updated = client.post(_url("task_update", workspace, task_id=task.id), {"start_date": "2026-11-20", "save": "1"})

    assert "can't be after the due date" in created["HX-Trigger"]
    assert not Task.objects.filter(title="Backwards").exists()
    assert "can't be after the due date" in updated["HX-Trigger"]
    task.refresh_from_db()
    assert task.start_date is None


def test_the_task_window_saves_the_period(brand):
    workspace, owner = brand
    client = _client(owner)

    client.post(
        _url("task_create", workspace), {"title": "Shoot", "start_date": "2026-11-12", "due_date": "2026-11-17"}
    )
    task = Task.objects.get(title="Shoot")
    client.post(_url("task_update", workspace, task_id=task.id), {"start_date": "", "due_date": "2026-11-20"})

    assert (task.start_date, task.due_date) == (date(2026, 11, 12), date(2026, 11, 17))
    task.refresh_from_db()
    assert (task.start_date, task.due_date) == (None, date(2026, 11, 20))


def test_a_due_date_brought_before_the_start_takes_the_start_with_it(brand):
    workspace, owner = brand
    task = services.create_task(
        workspace, owner, title="Plan", start_date=date(2026, 11, 12), due_date=date(2026, 11, 17)
    )

    changed = services.apply_fields(task, due_date=date(2026, 11, 10))

    assert (task.start_date, task.due_date) == (date(2026, 11, 10), date(2026, 11, 10))
    assert sorted(changed) == ["due_date", "start_date"]
