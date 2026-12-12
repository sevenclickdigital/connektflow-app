"""The name of what each id in a call refers to, for the table the user approves.

An agent sends ids (a column, a member, a file); the user reads names. The
table of ``apps.mcp.confirmation`` shows an id it can name as ``name (id)``,
read here from the brand the call works on, so the name the user approves is
the server's and not the agent's memory of it.

Ids are unique across models, so one is looked up wherever it may live,
whatever field carried it. Each place is read the way the tools read it: the
same brand, the same account allowlist and the same permission. An id of
another brand, of something the caller may not read, or of nothing stays as
it came.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any
from uuid import UUID

from apps.composer.models import Idea, IdeaGroup
from apps.inbox.models import InboxReply
from apps.mcp.board_handlers import _BOARD_PERMISSION
from apps.mcp.handlers import _inbox_allowed_account_ids, _visible_inbox_qs, _visible_media_qs, _visible_posts_qs
from apps.media_library.models import MediaFolder
from apps.members.models import WorkspaceMembership
from apps.tasks.models import Task, TaskChecklist, TaskChecklistItem, TaskColumn

_NAME_CHARS = 60
_UUID_CHARS = 36

_Named = Iterable[tuple[UUID, Any]]


def _accounts(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return ((account.id, account) for account in context["api_key"].social_accounts.all() if account.id in ids)


def _media(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return _visible_media_qs(context["api_key"]).filter(id__in=ids).values_list("id", "filename")


def _folders(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return MediaFolder.objects.filter(workspace=context["workspace"], id__in=ids).values_list("id", "name")


def _posts(context: dict[str, Any], ids: set[UUID]) -> _Named:
    posts = _visible_posts_qs(context["api_key"]).filter(id__in=ids)
    return ((post_id, title or caption) for post_id, title, caption in posts.values_list("id", "title", "caption"))


def _task_columns(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return TaskColumn.objects.for_workspace(context["workspace"].id).filter(id__in=ids).values_list("id", "name")


def _idea_columns(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return IdeaGroup.objects.for_workspace(context["workspace"].id).filter(id__in=ids).values_list("id", "name")


def _members(context: dict[str, Any], ids: set[UUID]) -> _Named:
    members = WorkspaceMembership.objects.filter(workspace=context["workspace"], user_id__in=ids)
    return ((member.user_id, member.user.display_name) for member in members.select_related("user"))


def _tasks(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return Task.objects.for_workspace(context["workspace"].id).filter(id__in=ids).values_list("id", "title")


def _checklists(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return TaskChecklist.objects.filter(task__workspace=context["workspace"], id__in=ids).values_list("id", "title")


def _checklist_items(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return TaskChecklistItem.objects.filter(task__workspace=context["workspace"], id__in=ids).values_list("id", "text")


def _ideas(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return Idea.objects.for_workspace(context["workspace"].id).filter(id__in=ids).values_list("id", "title")


def _inbox_messages(context: dict[str, Any], ids: set[UUID]) -> _Named:
    return ((message.id, message) for message in _visible_inbox_qs(context["api_key"]).filter(id__in=ids))


def _inbox_replies(context: dict[str, Any], ids: set[UUID]) -> _Named:
    api_key = context["api_key"]
    return InboxReply.objects.filter(
        id__in=ids,
        inbox_message__workspace_id=api_key.workspace_id,
        inbox_message__social_account_id__in=_inbox_allowed_account_ids(api_key),
    ).values_list("id", "body")


#: Where an id may live, each with the permission its reading tools ask for (None: any caller of the brand).
_PLACES: tuple[tuple[str | None, Callable[[dict[str, Any], set[UUID]], _Named]], ...] = (
    (None, _accounts),
    (None, _media),
    (None, _folders),
    (None, _posts),
    (_BOARD_PERMISSION, _task_columns),
    (_BOARD_PERMISSION, _idea_columns),
    (_BOARD_PERMISSION, _members),
    (_BOARD_PERMISSION, _tasks),
    (_BOARD_PERMISSION, _checklists),
    (_BOARD_PERMISSION, _checklist_items),
    (_BOARD_PERMISSION, _ideas),
    ("use_inbox", _inbox_messages),
    ("use_inbox", _inbox_replies),
)


def _ids(value: Any) -> set[UUID]:
    """Every id written in ``value``, however deep."""
    if isinstance(value, dict):
        return set().union(*(_ids(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_ids(item) for item in value))
    if isinstance(value, str) and len(value) == _UUID_CHARS:
        try:
            return {UUID(value)}
        except ValueError:
            return set()
    return set()


def _short(name: Any) -> str:
    text = " ".join(str(name or "").split())
    return text if len(text) <= _NAME_CHARS else text[: _NAME_CHARS - 1].rstrip() + "…"


def names_in(arguments: Any, context: dict[str, Any]) -> dict[str, str]:
    """``{id: name}`` for the ids in ``arguments`` (those of a call, or the list of a batch's) that the
    caller of ``context`` may read in its brand."""
    waiting = _ids(arguments)
    membership = context.get("membership")
    if not waiting or membership is None or context.get("workspace") is None:
        return {}
    names: dict[str, str] = {}
    for permission, read in _PLACES:
        if not waiting:
            break
        if permission and not membership.effective_permissions.get(permission, False):
            continue
        for found, name in read(context, waiting):
            if short := _short(name):
                names[str(found)] = short
        waiting -= {UUID(found) for found in names}
    return names
