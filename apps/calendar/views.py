"""Views for the Content Calendar (F-2.3) and Publish page."""

import calendar as cal_mod
import json
import re
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.common.htmx import toast_response
from apps.common.validators import is_valid_hex_color
from apps.composer.models import ContentCategory, PlatformPost, Post, any_tag_q
from apps.composer.services import channel_accounts, mark_group_editable
from apps.members.decorators import require_permission
from apps.members.models import WorkspaceMembership
from apps.social_accounts.models import SocialAccount
from apps.workspaces.models import Workspace

from .holidays import get_holidays_for_range
from .models import CustomCalendarEvent, DateSegment, PostingSlot, Queue, QueueEntry
from .services import (
    custom_events_enabled,
    day_label,
    drafts_shown,
    drop_queue_entry_unless_scheduled,
    events_by_date,
    month_label,
    month_options,
    special_dates_enabled,
    week_label,
    weekday_names,
)

# Statuses a calendar drop promotes to ``scheduled`` (implicit schedule / retry)
# rather than merely re-timing. Because that promotion hands the row to the
# publisher, it is gated on ``publish_directly`` — see ``reschedule_post``.
_IMPLICIT_SCHEDULE_STATUSES = ("draft", "failed")


def _slots_updated_response(account_id):
    """Return a 204 response with an HX-Trigger header for slot grid refresh."""
    return HttpResponse(
        status=204,
        headers={"HX-Trigger": json.dumps({"slotsUpdated": {"accountId": str(account_id)}})},
    )


def _missing_slot_response(request, payload):
    """Idempotent no-op response for a slot that is already gone.

    Reached on a stale page, a concurrent delete, or a double-click. The
    workspace-scoped lookup found no slot, so nothing is mutated here. For htmx
    we refresh the caller's grid via the ``slotsUpdated`` trigger so the phantom
    row clears; we fall back to a bare 204 only when no ``social_account_id`` was
    posted (the real forms always post it, so the grid can be targeted).
    Non-htmx callers get *payload*.
    """
    if request.htmx:
        account_id = request.POST.get("social_account_id")
        return _slots_updated_response(account_id) if account_id else HttpResponse(status=204)
    return JsonResponse(payload)


def _get_workspace(request, workspace_id):
    """Resolve workspace and enforce membership check."""
    workspace = get_object_or_404(Workspace, id=workspace_id)
    if not request.user.is_authenticated:
        raise PermissionDenied("Authentication required.")
    has_membership = WorkspaceMembership.objects.filter(
        user=request.user,
        workspace=workspace,
    ).exists()
    if not has_membership:
        raise PermissionDenied("You are not a member of this workspace.")
    return workspace


def _can_change_post(request, post) -> bool:
    """Whether the caller may change ``post``'s schedule: its author, or a member with ``edit_others_posts``."""
    membership = request.workspace_membership
    perms = membership.effective_permissions if membership else {}
    return post.author_id == request.user.id or bool(perms.get("edit_others_posts", False))


def _parse_date(date_str, default=None):
    """Parse a YYYY-MM-DD date string."""
    if date_str:
        try:
            return date.fromisoformat(date_str)
        except (ValueError, TypeError):
            pass
    return default or date.today()


def _get_channel_filters(request):
    """Return the list of UUID-safe channel (SocialAccount id) filter values.

    The channels toolbar is a multi-select, so several ``channel`` params may be
    present; malformed values are dropped. An empty list means "all channels".
    """
    out = []
    for raw in request.GET.getlist("channel"):
        raw = (raw or "").strip()
        if not raw:
            continue
        try:
            out.append(str(uuid.UUID(raw)))
        except (TypeError, ValueError, AttributeError):
            continue
    return out


def _get_filtered_posts(workspace, request):
    """Apply calendar filters from query params."""
    qs = (
        Post.objects.for_workspace(workspace.id)
        .select_related("author")
        .prefetch_related("platform_posts__social_account", "media_attachments__media_asset")
    )

    # Status filter — editorial status now lives on PlatformPost, so match
    # posts that have at least one child carrying the target state.
    statuses = request.GET.getlist("status")
    if statuses:
        qs = qs.filter(platform_posts__status__in=statuses).distinct()

    # Platform filter
    platforms = request.GET.getlist("platform")
    if platforms:
        qs = qs.filter(platform_posts__social_account__platform__in=platforms).distinct()

    # Author filter
    authors = request.GET.getlist("author")
    if authors:
        qs = qs.filter(author_id__in=authors)

    # Category filter
    categories = request.GET.getlist("category")
    if categories:
        qs = qs.filter(category_id__in=categories)

    # Tag filter (OR - match posts containing any selected tag)
    qs = qs.filter(any_tag_q(request.GET.getlist("tag")))

    # Date range
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")
    if start_date:
        qs = qs.filter(scheduled_at__date__gte=_parse_date(start_date))
    if end_date:
        qs = qs.filter(scheduled_at__date__lte=_parse_date(end_date))

    return qs


def _platform_options(social_accounts):
    """One option per connected platform for the toolbar's networks filter (``ui_select``)."""
    options = {}
    for account in social_accounts:
        if account.platform not in options:
            options[account.platform] = {
                "value": account.platform,
                "label": account.get_platform_display(),
                "icon": account.platform,
            }
    return list(options.values())


def _get_filtered_platform_posts(workspace, request):
    """Return a PlatformPost queryset filtered by calendar query params.

    Each row carries an ``effective_at`` annotation that falls back to
    ``post.scheduled_at`` when the PlatformPost has no per-platform override,
    and then to the draft's ``proposed_publish_at``, so a draft created for a
    day (the calendar's "+") shows on that day; a draft with no date at all
    falls back to the day it was created.
    """
    from django.db.models import Case, F, When
    from django.db.models.functions import Coalesce

    qs = (
        PlatformPost.objects.filter(post__workspace_id=workspace.id)
        .select_related("post", "post__author", "post__category", "social_account")
        # Chips render the post's first media thumbnail; without this each chip
        # would fire its own media_attachments + media_asset queries (N+1) on
        # every month/week/day render.
        .prefetch_related("post__media_attachments__media_asset")
        .annotate(
            effective_at=Coalesce(
                "scheduled_at",
                "post__scheduled_at",
                "post__proposed_publish_at",
                # A draft with no date at all sits on the day it was created, so
                # no draft is left off the calendar.
                Case(When(status=PlatformPost.Status.DRAFT, then=F("post__created_at"))),
            )
        )
    )

    # Status filter — editorial status now lives on the PlatformPost itself,
    # so each chip can stand on its own per-account state.
    statuses = request.GET.getlist("status")
    if statuses:
        qs = qs.filter(status__in=statuses)

    # The "Drafts" box of the toolbar's "Show" menu hides drafts from the calendar (read once per request).
    if not hasattr(request, "_calendar_shows_drafts"):
        request._calendar_shows_drafts = drafts_shown(workspace)
    if not request._calendar_shows_drafts:
        qs = qs.exclude(status=PlatformPost.Status.DRAFT)

    # Platform filter
    platforms = request.GET.getlist("platform")
    if platforms:
        qs = qs.filter(social_account__platform__in=platforms)

    # Channel filter (calendar toolbar sends the selected SocialAccount id).
    channels = _get_channel_filters(request)
    if channels:
        qs = qs.filter(social_account_id__in=channels)

    # Author filter
    authors = request.GET.getlist("author")
    if authors:
        qs = qs.filter(post__author_id__in=authors)

    # Category filter
    categories = request.GET.getlist("category")
    if categories:
        qs = qs.filter(post__category_id__in=categories)

    # Tag filter (OR)
    qs = qs.filter(any_tag_q(request.GET.getlist("tag"), "post__tags"))

    return qs


def _get_calendar_slot_occurrences(workspace, request, display_tz, visible_dates, platform_posts):
    """Return PostingSlot occurrences grouped by display date/hour.

    PostingSlot times are defined in the workspace timezone. Convert concrete
    occurrences into the active display timezone before placing them in the
    day/week timeline, so timezone changes move slots and posts together.
    """
    import zoneinfo

    from django.utils import timezone

    workspace_tz = zoneinfo.ZoneInfo(workspace.effective_timezone or "UTC")
    now = timezone.now()
    visible_dates = set(visible_dates)
    if not visible_dates:
        return defaultdict(list)

    first_date = min(visible_dates) - timedelta(days=1)
    last_date = max(visible_dates) + timedelta(days=1)
    occurrence_dates = [first_date + timedelta(days=offset) for offset in range((last_date - first_date).days + 1)]

    slots = PostingSlot.objects.filter(
        social_account__workspace=workspace,
        social_account__connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        is_active=True,
    )
    channels = _get_channel_filters(request)
    if channels:
        slots = slots.filter(social_account_id__in=channels)

    slots = slots.select_related("social_account").order_by(
        "time",
        "social_account__platform",
        "social_account__account_name",
    )

    slots_by_hour = defaultdict(list)
    slot_keys = set()
    slot_occurrences = []
    dates_by_weekday = defaultdict(list)
    for occurrence_date in occurrence_dates:
        dates_by_weekday[occurrence_date.weekday()].append(occurrence_date)

    for slot in slots:
        for occurrence_date in dates_by_weekday.get(slot.day_of_week, []):
            workspace_dt = datetime.combine(occurrence_date, slot.time, tzinfo=workspace_tz)
            local_dt = workspace_dt.astimezone(display_tz)
            if local_dt.date() not in visible_dates:
                continue

            key = (slot.social_account_id, local_dt.date(), local_dt.hour, local_dt.minute)
            slot_keys.add(key)
            slot_occurrences.append(
                (
                    key,
                    {
                        "account": slot.social_account,
                        "date": local_dt.date(),
                        "hour": local_dt.hour,
                        "minute": local_dt.minute,
                        "time_label": local_dt.strftime("%H:%M"),
                        "compose_date": workspace_dt.strftime("%Y-%m-%d"),
                        "compose_time": workspace_dt.strftime("%H:%M"),
                        # Precise per-occurrence gate: a slot earlier in the
                        # current hour is already past, so the template must show
                        # "Open" (faded) rather than an actionable "+" that the
                        # composer would then reject as a past schedule time.
                        "is_past": workspace_dt <= now,
                    },
                )
            )

    taken_keys = set()
    for pp in platform_posts:
        pp.takes_calendar_slot = False
        if not pp.effective_at:
            continue
        local_dt = pp.effective_at.astimezone(display_tz)
        key = (pp.social_account_id, local_dt.date(), local_dt.hour, local_dt.minute)
        if key in slot_keys:
            pp.takes_calendar_slot = True
            taken_keys.add(key)

    for key, slot in slot_occurrences:
        if key in taken_keys:
            continue
        slots_by_hour[(slot["date"], slot["hour"])].append(slot)

    return slots_by_hour


def _cell_compose_params(display_date, hour, display_tz, workspace_tz):
    """Workspace-tz wall-clock (date, time) strings for a display-tz grid cell.

    The composer reads ``?scheduled_date``/``?scheduled_time`` in the *workspace*
    timezone (see ``apps.composer.views.save_post``), so a calendar "+" must hand
    it the workspace-tz wall time of the instant the cell represents. Passing the
    raw display-tz hour would schedule at the wrong moment whenever the active
    display timezone differs from the workspace timezone. (Channel-slot "+" links
    already do this via the slot's ``compose_date``/``compose_time``.)
    """
    cell_dt = datetime.combine(display_date, time(hour), tzinfo=display_tz)
    workspace_dt = cell_dt.astimezone(workspace_tz)
    return workspace_dt.strftime("%Y-%m-%d"), workspace_dt.strftime("%H:%M")


_APPROVAL_TAB_STATUSES = [
    "pending_review",
    "pending_client",
    "approved",
    "rejected",
    "changes_requested",
    "on_hold",
]


class ChannellessDraft:
    """A post saved before any account was chosen, shaped like the PlatformPost rows the calendar lists.

    Such a post has no PlatformPost and so no status of its own: it is a draft
    until an account is picked in the composer. Templates tell it apart by
    ``without_channel`` and leave out what needs a row (card, drag, selection).
    """

    without_channel = True
    id = None
    social_account = None
    social_account_id = ""
    status = PlatformPost.Status.DRAFT
    scheduled_at = None

    def __init__(self, post):
        self.post = post
        self.post_id = post.id
        self.effective_at = post.effective_at
        self.period_at = post.effective_at

    def get_status_display(self):
        return PlatformPost.Status.DRAFT.label


def _channelless_posts(workspace, request):
    """Posts with no PlatformPost, under the tag filter.

    A channel or platform filter asks for an account, which these don't have,
    so it leaves them all out.
    """
    if request.GET.getlist("platform") or _get_channel_filters(request):
        return Post.objects.none()
    return (
        Post.objects.for_workspace(workspace.id)
        .filter(platform_posts__isnull=True)
        .filter(any_tag_q(request.GET.getlist("tag")))
        .select_related("author")
        .prefetch_related("media_attachments__media_asset")
    )


def _channelless_calendar_drafts(workspace, request, start, end):
    """The drafts with no account yet that the grids show from ``start`` to ``end`` (aware datetimes).

    They follow the filters and the "Drafts" box of the "Show" menu as ``_get_filtered_platform_posts``
    does, and sit on the same day a draft with accounts would: the proposed
    one, else the day they were created.
    """
    from django.db.models.functions import Coalesce

    statuses = request.GET.getlist("status")
    if statuses and PlatformPost.Status.DRAFT not in statuses:
        return []
    if not hasattr(request, "_calendar_shows_drafts"):
        request._calendar_shows_drafts = drafts_shown(workspace)
    if not request._calendar_shows_drafts:
        return []
    qs = _channelless_posts(workspace, request).annotate(
        effective_at=Coalesce("scheduled_at", "proposed_publish_at", "created_at")
    )
    authors = request.GET.getlist("author")
    if authors:
        qs = qs.filter(author_id__in=authors)
    categories = request.GET.getlist("category")
    if categories:
        qs = qs.filter(category_id__in=categories)
    return [ChannellessDraft(post) for post in qs.filter(effective_at__gte=start, effective_at__lt=end)]


def _channelless_list_drafts(workspace, request):
    """The drafts with no account yet of the list and the board, in the month shown.

    One with no date at all stays in every month, as the undated rows do.
    """
    from django.db.models import Q
    from django.db.models.functions import Coalesce

    start, end = _shown_month_bounds(request, workspace)
    return (
        _channelless_posts(workspace, request)
        .annotate(effective_at=Coalesce("scheduled_at", "proposed_publish_at"))
        .filter(Q(effective_at__gte=start, effective_at__lt=end) | Q(effective_at__isnull=True))
    )


def _with_channelless(platform_posts, drafts):
    """``platform_posts`` and the drafts with no account yet as one list, by time."""
    return sorted([*platform_posts, *drafts], key=lambda row: row.effective_at)


def _day_start(day, tz):
    return datetime.combine(day, time.min, tzinfo=tz)


def _publish_tab_counts(workspace, request):
    """The four Publish tab-bar badge counts (queue / drafts / approvals / sent).

    Shared by the initial page render (`_get_publish_context`) and each HTMX
    tab partial, so switching a tab can refresh all four badges out-of-band and
    they never drift from the real data.

    The counts carry the same month, channel and tag filters the tab lists do — a
    badge reading "12" over a channel-filtered list of 3 is exactly the drift the
    out-of-band refresh exists to prevent.
    """
    from django.db.models import Exists, OuterRef

    def _pp(tab):
        return _list_tab_platform_posts(workspace, request, tab).count()

    # Approvals is a distinct-Post count (one row per post in the redesigned
    # tab). Status and channel must be satisfied by the SAME child row, so this
    # reuses the tab's own Exists subquery shape rather than chaining
    # .filter(platform_posts__...) — see the comment in `_get_tab_context`.
    pp_match = _filter_by_account(
        PlatformPost.objects.filter(post_id=OuterRef("pk"), status__in=_APPROVAL_TAB_STATUSES), request
    )
    approvals = _approval_posts_in_month(
        Post.objects.for_workspace(workspace.id).filter(Exists(pp_match)), request, workspace
    )
    # Tags are a Post-level attribute (can't cross child rows) — apply them directly.
    approvals = approvals.filter(any_tag_q(request.GET.getlist("tag")))

    return {
        "queue_count": _pp("queue"),
        "drafts_count": _pp("drafts") + _channelless_list_drafts(workspace, request).count(),
        "approvals_count": approvals.distinct().count(),
        "sent_count": _pp("sent"),
    }


def _get_publish_context(workspace, request):
    """Build shared context for the publish page (tags, display timezone, tab counts).

    Times are shown in the workspace's timezone; there is no timezone picker. A raw
    ``?tz=`` is still coerced here, once, because every reader (the grid builders,
    the Today-in-view check, the ``{% timezone %}`` tag) feeds it to
    ``zoneinfo.ZoneInfo``, which raises on an unknown zone.
    """
    from apps.composer.models import Tag

    all_tags = set(Tag.objects.for_workspace(workspace.id).values_list("name", flat=True))
    ws_tz = workspace.effective_timezone or "UTC"

    return {
        "all_tags": sorted(all_tags),
        "display_timezone": _coerce_timezone(request.GET.get("tz"), ws_tz),
        **_publish_tab_counts(workspace, request),
    }


def _filter_by_account(qs, request):
    """Narrow a PlatformPost queryset to the ``channel`` (account id) and ``platform`` filters."""
    channels = _get_channel_filters(request)
    if channels:
        qs = qs.filter(social_account_id__in=channels)
    platforms = request.GET.getlist("platform")
    if platforms:
        qs = qs.filter(social_account__platform__in=platforms)
    return qs


def _apply_pp_publish_filters(qs, request):
    """Apply channel, platform and tag filters to a PlatformPost queryset."""
    qs = _filter_by_account(qs, request)
    return qs.filter(any_tag_q(request.GET.getlist("tag"), "post__tags"))


def _shown_month_bounds(request, workspace):
    """The month the list and board show (``date`` param, else today) as ``[start, end)``
    in the display timezone."""
    import zoneinfo

    from django.utils import timezone as _tz

    tz = zoneinfo.ZoneInfo(_coerce_timezone(request.GET.get("tz"), workspace.effective_timezone))
    first = _parse_date(request.GET.get("date"), default=_tz.now().astimezone(tz).date()).replace(day=1)
    after = (first + timedelta(days=32)).replace(day=1)
    return datetime.combine(first, time.min, tzinfo=tz), datetime.combine(after, time.min, tzinfo=tz)


# The date each list tab files a row under, and the statuses the tab lists.
# Drafts fall back to the proposed day. A row with no date at all stays in every month,
# so it can't fall out of the list.
_LIST_TABS = {
    "queue": (("scheduled",), ("scheduled_at", "post__scheduled_at")),
    "drafts": (("draft",), ("scheduled_at", "post__scheduled_at", "post__proposed_publish_at")),
    "sent": (("published", "failed"), ("published_at", "scheduled_at", "post__scheduled_at")),
}


def _list_tab_platform_posts(workspace, request, tab):
    """PlatformPosts of a queue/drafts/sent tab in the month shown, under the list's filters,
    each annotated with ``effective_at``."""
    from django.db.models import Q
    from django.db.models.functions import Coalesce

    statuses, date_fields = _LIST_TABS[tab]
    start, end = _shown_month_bounds(request, workspace)
    in_month = Q(effective_at__gte=start, effective_at__lt=end) | Q(effective_at__isnull=True)
    qs = (
        PlatformPost.objects.filter(post__workspace_id=workspace.id, status__in=statuses)
        .annotate(effective_at=Coalesce(*date_fields))
        .filter(in_month)
    )
    return _apply_pp_publish_filters(qs, request)


def _approval_posts_in_month(posts, request, workspace):
    """Posts of the approvals tab dated in the month shown, plus the undated ones."""
    from django.db.models import Q
    from django.db.models.functions import Coalesce

    start, end = _shown_month_bounds(request, workspace)
    return posts.annotate(period_at=Coalesce("scheduled_at", "proposed_publish_at")).filter(
        Q(period_at__gte=start, period_at__lt=end) | Q(period_at__isnull=True)
    )


_TAB_TEMPLATES = {
    "queue": "calendar/partials/publish_queue.html",
    "drafts": "calendar/partials/publish_drafts.html",
    "approvals": "calendar/partials/publish_approvals.html",
    "sent": "calendar/partials/publish_sent.html",
}


def _coerce_timezone(*candidates: str | None) -> str:
    """Return the first candidate that names a real IANA zone, else ``"UTC"``.

    Guards the ``{% timezone %}`` tag against an unknown/empty user-supplied
    ``?tz=`` value (which would otherwise raise inside template rendering).
    """
    import zoneinfo

    for name in candidates:
        if not name:
            continue
        try:
            zoneinfo.ZoneInfo(name)
        except (ValueError, zoneinfo.ZoneInfoNotFoundError):
            continue
        return name
    return "UTC"


def _annotate_automation(platform_posts) -> None:
    """Attach ``supports_automation`` and ``automation`` to each row, in one query.

    The Sent tab is where an author sets up a flow on a post that is *already
    live* — the second of the feature's two entry points (the other is the
    composer, before publishing). Both need the same two facts per row: can a
    flow run on this platform at all, and is there one already.

    Annotated per instance rather than fetched in the template because a
    template cannot ask either question: ``platform`` has to be tested against a
    set, and the flow lookup would be one query per row on a 200-row table.
    """
    from apps.automations.matching import COMMENT_PLATFORMS
    from apps.automations.models import PostAutomation

    rows = [pp for pp in platform_posts]
    flows = {
        flow.platform_post_id: flow for flow in PostAutomation.objects.filter(platform_post__in=[pp.id for pp in rows])
    }
    for pp in rows:
        # Published *and* carrying an id: a flow matches comments by the post's
        # id on the platform, so a published row with no id recorded has nothing
        # to attach to. ``failed`` rows are in this tab too and never qualify.
        pp.supports_automation = (
            pp.social_account.platform in COMMENT_PLATFORMS
            and pp.status == PlatformPost.Status.PUBLISHED
            and bool((pp.platform_post_id or "").strip())
        )
        pp.automation = flows.get(pp.id)


def _group_by_day(platform_posts, display_tz: str) -> list[dict]:
    """Consecutive rows that share a day (``effective_at`` in ``display_tz``) as
    ``[{"day": date | None, "rows": [...]}]``, keeping the queryset's order."""
    import zoneinfo

    tz = zoneinfo.ZoneInfo(display_tz)
    groups: list[dict] = []
    for pp in platform_posts:
        day = pp.effective_at.astimezone(tz).date() if pp.effective_at else None
        if not groups or groups[-1]["day"] != day:
            groups.append({"day": day, "rows": []})
        groups[-1]["rows"].append(pp)
    return groups


def _get_tab_context(request, workspace, tab: str) -> dict:
    """Build the template context for one publish tab partial.

    Used both by `calendar_view` (initial server render) and the four
    `publish_tab_*` HTMX endpoints so the rendering paths stay in sync.
    """
    from django.db.models import F

    if tab not in _TAB_TEMPLATES:
        tab = "queue"

    # ``tz`` is a user-controlled query param fed straight into the templates'
    # ``{% timezone %}`` tag, which calls ``zoneinfo.ZoneInfo`` and raises
    # (ZoneInfoNotFoundError / ValueError) on an unknown or empty value — that
    # would 500 the whole tab. Coerce to the first valid candidate.
    display_tz = _coerce_timezone(request.GET.get("tz"), workspace.effective_timezone)
    membership = getattr(request, "workspace_membership", None)
    base_ctx = {
        "workspace": workspace,
        "display_timezone": display_tz,
        "can_create_posts": bool(membership and membership.effective_permissions.get("create_posts")),
    }

    platform_posts: QuerySet[PlatformPost]
    if tab == "queue":
        platform_posts = (
            _list_tab_platform_posts(workspace, request, tab)
            .select_related("post__author", "social_account")
            .prefetch_related("post__media_attachments__media_asset")
            .order_by("effective_at", "-post__created_at")
        )
        rows = list(platform_posts[:200])
        mark_group_editable(rows)
        return {**base_ctx, "platform_posts": rows, "day_groups": _group_by_day(rows, display_tz)}

    if tab == "drafts":
        platform_posts = (
            _list_tab_platform_posts(workspace, request, tab)
            .select_related("post__author", "social_account")
            .prefetch_related("post__media_attachments__media_asset")
            .order_by("-post__updated_at")
        )
        channelless = [
            ChannellessDraft(post)
            for post in _channelless_list_drafts(workspace, request).order_by("-updated_at")[:200]
        ]
        drafts: list[PlatformPost | ChannellessDraft] = [*platform_posts[:200], *channelless]
        drafts.sort(key=lambda row: row.post.updated_at, reverse=True)
        drafts = drafts[:200]
        mark_group_editable(drafts)
        return {**base_ctx, "platform_posts": drafts}

    if tab == "sent":
        # "Pending failures" (the dashboard's "N posts failed · fix"): only the failures
        # nobody marked resolved, from any month, so an old one can't hide in another.
        pending_only = request.GET.get("failures") == "pending"
        if pending_only:
            from django.db.models.functions import Coalesce

            from apps.composer.services import pending_failures

            listed = _apply_pp_publish_filters(
                pending_failures(workspace.id).annotate(effective_at=Coalesce(*_LIST_TABS["sent"][1])), request
            )
        else:
            listed = _list_tab_platform_posts(workspace, request, tab)
        platform_posts = (
            listed.select_related("post__author", "social_account")
            .prefetch_related("post__media_attachments__media_asset")
            .order_by(F("effective_at").desc(nulls_last=True), "-post__created_at")
        )
        rows = list(platform_posts[:200])
        _annotate_automation(rows)
        mark_group_editable(rows)
        return {
            **base_ctx,
            "platform_posts": rows,
            "day_groups": _group_by_day(rows, display_tz),
            "pending_failures_only": pending_only,
        }

    # approvals — one row per Post (bundled), matching the approval-action model
    # and the approved design. on_hold is included so client-held posts surface
    # to the team under "All".
    from collections import defaultdict

    from django.db.models import Count, Exists, OuterRef, Prefetch, Q
    from django.utils.http import urlencode

    from apps.approvals.models import PostComment

    approval_statuses = ["pending_review", "pending_client", "approved", "rejected", "changes_requested", "on_hold"]
    status_filter = request.GET.get("approval_status", "all")

    # Population + channel + status must all be satisfied by the SAME PlatformPost
    # row. Chaining .filter(platform_posts__...) spawns a separate join per call, so
    # Django could otherwise match a post whose pending child is on a different
    # channel than the one filtered — surfacing (and letting bulk actions target) a
    # post that isn't actually pending for the selected channel. An Exists subquery
    # anchors every condition to one child row.
    pp_match = PlatformPost.objects.filter(post_id=OuterRef("pk"))
    if status_filter != "all" and status_filter in approval_statuses:
        pp_match = pp_match.filter(status=status_filter)
    else:
        pp_match = pp_match.filter(status__in=approval_statuses)
    pp_match = _filter_by_account(pp_match, request)

    posts_qs = (
        _approval_posts_in_month(Post.objects.for_workspace(workspace.id).filter(Exists(pp_match)), request, workspace)
        .select_related("author")
        .prefetch_related("platform_posts__social_account", "media_attachments__media_asset", "versions")
        .order_by("scheduled_at", "-created_at")
    )
    # Tags are a Post-level attribute (can't cross child rows) — apply them directly.
    posts_qs = posts_qs.filter(any_tag_q(request.GET.getlist("tag")))

    posts = list(posts_qs[:200])

    membership = getattr(request, "workspace_membership", None)
    perms = membership.effective_permissions if membership else {}
    can_approve = perms.get("approve_posts", False)
    is_client = bool(membership and membership.workspace_role == "client")

    # Batch the expandable-panel comments in one query (avoid a per-post N+1).
    active_replies = PostComment.objects.filter(deleted_at__isnull=True).select_related("author")
    comment_qs = (
        PostComment.objects.filter(
            post_id__in=[p.id for p in posts],
            deleted_at__isnull=True,
            parent_comment__isnull=True,
        )
        .select_related("author")
        .prefetch_related(Prefetch("replies", queryset=active_replies))
        .order_by("created_at")
    )
    if is_client:
        comment_qs = comment_qs.filter(visibility=PostComment.Visibility.EXTERNAL)
    comments_by_post = defaultdict(list)
    for comment in comment_qs:
        comments_by_post[comment.post_id].append(comment)
    for post in posts:
        post.visible_comments = comments_by_post.get(post.id, [])
        # Actionability follows the child platforms, not the aggregate Post.status
        # (a lower-ranked sibling like draft must not mask a pending child).
        post.is_actionable = any(pp.status in ("pending_review", "pending_client") for pp in post.platform_posts.all())

    # Pill counts in one conditional-aggregate query (was 6 separate COUNTs).
    counts = (
        Post.objects.for_workspace(workspace.id)
        .filter(platform_posts__status__in=approval_statuses)
        .aggregate(
            all=Count("id", distinct=True),
            pending_review=Count("id", filter=Q(platform_posts__status="pending_review"), distinct=True),
            pending_client=Count("id", filter=Q(platform_posts__status="pending_client"), distinct=True),
            approved=Count("id", filter=Q(platform_posts__status="approved"), distinct=True),
            rejected=Count("id", filter=Q(platform_posts__status="rejected"), distinct=True),
            changes_requested=Count("id", filter=Q(platform_posts__status="changes_requested"), distinct=True),
            on_hold=Count("id", filter=Q(platform_posts__status="on_hold"), distinct=True),
        )
    )

    # Preserve the active channel/tag/timezone filters across status pills and the
    # post-action self-refresh (otherwise acting on a post drops the filter).
    _filter_params = [("channel", c) for c in _get_channel_filters(request)]
    _filter_params += [("platform", p) for p in request.GET.getlist("platform")]
    _filter_params += [("date", request.GET["date"])] if request.GET.get("date") else []
    _filter_params += [("tag", t) for t in request.GET.getlist("tag")]
    _filter_params += [("tz", request.GET["tz"])] if request.GET.get("tz") else []
    filter_qs = urlencode(_filter_params)

    return {
        **base_ctx,
        "posts": posts,
        "status_filter": status_filter,
        "can_approve": can_approve,
        "approval_filter_qs": filter_qs,
        "all_count": counts["all"],
        "pending_review_count": counts["pending_review"],
        "pending_client_count": counts["pending_client"],
        "approved_count": counts["approved"],
        "rejected_count": counts["rejected"],
        "changes_requested_count": counts["changes_requested"],
        "on_hold_count": counts["on_hold"],
    }


@login_required
def calendar_view(request, workspace_id):
    """Main publish page - renders calendar or list mode."""
    workspace = _get_workspace(request, workspace_id)
    has_connected_accounts = (
        SocialAccount.objects.publishable()
        .filter(
            workspace=workspace,
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
        .exists()
    )
    default_mode = "calendar"
    # These three reach inline JavaScript in calendar.html, so only known values pass.
    mode = request.GET.get("mode", default_mode)
    if mode not in {"list", "calendar", "board"}:
        mode = default_mode
    active_tab = request.GET.get("tab", "queue")
    if active_tab not in _TAB_TEMPLATES:
        active_tab = "queue"
    view_type = request.GET.get("view", "month")
    if view_type not in {"month", "week", "day", "list"}:
        view_type = "month"
    target_date = _parse_date(request.GET.get("date"))

    # Connected accounts for calendar filter UI
    social_accounts = channel_accounts(workspace)

    # Authors for filter
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    authors = (
        user_model.objects.filter(
            authored_posts__workspace=workspace,
        )
        .distinct()
        .values("id", "name", "email")
    )

    # Categories for filter
    categories = ContentCategory.objects.for_workspace(workspace.id)

    # Active filters
    active_filters = {
        "statuses": request.GET.getlist("status"),
        "platforms": request.GET.getlist("platform"),
        "authors": request.GET.getlist("author"),
        "categories": request.GET.getlist("category"),
        "tags": request.GET.getlist("tag"),
    }

    show_holidays = special_dates_enabled(workspace)
    show_events = custom_events_enabled(workspace)
    show_drafts = drafts_shown(workspace)

    # Publish page context (channels, tags, timezone dropdowns)
    publish_ctx = _get_publish_context(workspace, request)

    context = {
        "workspace": workspace,
        "mode": mode,
        "has_connected_accounts": has_connected_accounts,
        "active_tab": active_tab,
        "view_type": view_type,
        "target_date": target_date,
        "social_accounts": social_accounts,
        "platform_options": _platform_options(social_accounts),
        "authors": authors,
        "categories": categories,
        "active_filters": active_filters,
        "status_choices": Post.Status.choices,
        "show_holidays": show_holidays,
        "show_events": show_events,
        "show_drafts": show_drafts,
        "event_recurrence_choices": CustomCalendarEvent.Recurrence.choices,
        "can_create_posts": bool(
            request.workspace_membership and request.workspace_membership.effective_permissions.get("create_posts")
        ),
        **_month_period(target_date),
        **publish_ctx,
    }

    # For list mode: fetch the active tab's data so the shell can render the
    # initial tab inline server-side (avoids a JS-triggered HTMX waterfall and
    # the resulting content shift).
    if mode == "list":
        context.update(_get_tab_context(request, workspace, active_tab))
        context["initial_tab_template"] = _TAB_TEMPLATES.get(active_tab, _TAB_TEMPLATES["queue"])
        context["is_htmx"] = False
        _list_side_panel_data(request, workspace, context)

    # HTMX partial: switching between list and calendar mode
    # Only intercept when the toggle buttons explicitly request a mode switch
    is_htmx = getattr(request, "htmx", False)
    if mode == "board":
        from . import status_board

        start, end = _shown_month_bounds(request, workspace)
        context["status_board"] = status_board.board_columns(
            workspace,
            start=start,
            end=end,
            platforms=request.GET.getlist("platform"),
            tags=request.GET.getlist("tag"),
            channelless=[
                ChannellessDraft(post) for post in _channelless_list_drafts(workspace, request).order_by("-updated_at")
            ],
        )
        # Filter changes reload only the columns; the toolbar and pills stay put.
        if is_htmx and request.GET.get("_columns"):
            return render(request, "calendar/partials/_board_columns.html", context)

    if is_htmx and request.GET.get("_switch_mode"):
        if mode == "board":
            return render(request, "calendar/partials/publish_board_shell.html", context)
        if mode == "list":
            return render(request, "calendar/partials/publish_list_shell.html", context)
        else:
            # Render the full calendar shell (toolbar + grid) for mode switch.
            # We still need the calendar data populated in context first.
            _populate_calendar_context(request, workspace, view_type, target_date, context)
            return render(request, "calendar/partials/publish_calendar_shell.html", context)

    if mode == "board":
        return render(request, "calendar/calendar.html", context)

    # Full page or calendar HTMX partial (sub-view switching within calendar)
    if mode == "calendar":
        return _render_calendar_partial(request, workspace, view_type, target_date, context)

    # Full page in list mode
    return render(request, "calendar/calendar.html", context)


def _month_period(target_date):
    """Toolbar context for the month of ``target_date``: label, previous/next month and
    the month picker. The week and day views replace the label and the arrows' dates."""
    first = target_date.replace(day=1)
    return {
        "period_label": month_label(first),
        "prev_date": (first - timedelta(days=1)).replace(day=1).isoformat(),
        "next_date": (first + timedelta(days=32)).replace(day=1).isoformat(),
        "month_options": month_options(first.year, first.month),
    }


def _populate_calendar_context(request, workspace, view_type, target_date, context):
    """Populate context with calendar data without rendering.

    Used when we need the calendar data (period_label, prev/next dates, etc.)
    but want to render a different template (e.g., the calendar shell on mode switch).
    """
    if view_type == "month":
        _month_view_data(request, workspace, target_date, context)
    elif view_type == "week":
        _week_view_data(request, workspace, target_date, context)
    elif view_type == "day":
        _day_view_data(request, workspace, target_date, context)
    else:
        _month_view_data(request, workspace, target_date, context)


def _render_calendar_partial(request, workspace, view_type, target_date, context):
    """Render the appropriate calendar partial based on view type."""
    if view_type == "month":
        return _month_view(request, workspace, target_date, context)
    elif view_type == "week":
        return _week_view(request, workspace, target_date, context)
    elif view_type == "day":
        return _day_view(request, workspace, target_date, context)
    elif view_type == "list":
        return _list_view(request, workspace, target_date, context)
    return _month_view(request, workspace, target_date, context)


# Most chips a month-view day renders. The grid then hides the ones that don't fit
# the cell (fitDayCells in calendar.html) behind "+N more", which opens the day pop-up.
MONTH_DAY_CHIPS = 8


def _campaign_lanes(week, events_by_day) -> dict:
    """Where each campaign of a week is drawn: ``{day: [event or None, ...]}``.

    A campaign keeps one lane from its first to its last day in the week, so it
    reads as one band even while another runs beside it; the first lane is the
    day-number strip. ``None`` is a lane left empty that day under which another
    campaign runs. A lane is taken again once its campaign has ended.
    """
    taken: dict = {}
    placed = {}
    for day in week:
        events = events_by_day.get(day, [])
        keys = [(event.pk, event.start_date) for event in events]
        taken = {key: lane for key, lane in taken.items() if key in keys}
        for key in keys:
            if key not in taken:
                taken[key] = next(lane for lane in range(len(keys)) if lane not in taken.values())
        row = [None] * (max(taken.values()) + 1 if taken else 0)
        for event, key in zip(events, keys, strict=True):
            row[taken[key]] = event
        placed[day] = row
    return placed


def _month_view_data(request, workspace, target_date, context):
    """Populate context with month view data (no rendering)."""
    import zoneinfo

    display_tz = zoneinfo.ZoneInfo(context.get("display_timezone", "UTC"))

    year, month = target_date.year, target_date.month
    cal = cal_mod.Calendar(firstweekday=0)  # Monday first
    weeks = cal.monthdatescalendar(year, month)

    # Get all platform posts for this month range (one chip per PlatformPost)
    # Widen by ±1 day to handle timezone boundary shifts
    first_day = weeks[0][0] - timedelta(days=1)
    last_day = weeks[-1][6] + timedelta(days=1)
    platform_posts = (
        _get_filtered_platform_posts(workspace, request)
        .filter(
            effective_at__date__gte=first_day,
            effective_at__date__lte=last_day,
        )
        .order_by("effective_at")
    )

    # Group the rows by date in the display timezone
    channelless = _channelless_calendar_drafts(
        workspace, request, _day_start(first_day, display_tz), _day_start(last_day + timedelta(days=1), display_tz)
    )
    posts_by_date = defaultdict(list)
    for pp in _with_channelless([pp for pp in platform_posts if pp.effective_at], channelless):
        posts_by_date[pp.effective_at.astimezone(display_tz).date()].append(pp)

    # Holiday overlay
    holidays_by_date = {}
    if context.get("show_holidays"):
        holidays_by_date = get_holidays_for_range(weeks[0][0], weeks[-1][6], workspace)

    # Custom calendar events
    events_by_day = events_by_date(workspace, weeks[0][0], weeks[-1][6]) if context.get("show_events") else {}

    # Build weeks data
    from django.utils import timezone as _tz

    today = _tz.now().astimezone(display_tz).date()
    calendar_weeks = []
    for week in weeks:
        week_data = []
        lanes = _campaign_lanes(week, events_by_day)
        for day in week:
            day_posts = posts_by_date.get(day, [])
            day_holidays = holidays_by_date.get(day.isoformat(), [])
            week_data.append(
                {
                    "date": day,
                    "is_current_month": day.month == month,
                    "is_today": day == today,
                    "is_past": day < today,
                    "posts": day_posts[:MONTH_DAY_CHIPS],
                    "total_posts": len(day_posts),
                    "overflow": max(0, len(day_posts) - MONTH_DAY_CHIPS),
                    "holidays": day_holidays,
                    "campaign_lanes": lanes[day],
                }
            )
        calendar_weeks.append(week_data)

    context.update(
        {
            **_month_period(target_date),
            "calendar_weeks": calendar_weeks,
            "day_names": weekday_names(),
        }
    )
    _side_panel_data(request, workspace, target_date, context)


def _side_panel_data(request, workspace, target_date, context):
    """Month summary and upcoming posts of the side panel shown beside every calendar view.

    The summary covers the month of ``target_date`` in the display timezone; both
    follow the calendar's filters.
    """
    import zoneinfo

    from django.db.models import Count
    from django.utils import timezone as _tz

    display_tz = zoneinfo.ZoneInfo(context.get("display_timezone", "UTC"))
    first = target_date.replace(day=1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    per_platform = (
        _get_filtered_platform_posts(workspace, request)
        .prefetch_related(None)
        .filter(
            effective_at__gte=datetime.combine(first, time.min, tzinfo=display_tz),
            effective_at__lt=datetime.combine(last + timedelta(days=1), time.min, tzinfo=display_tz),
        )
        .values("social_account__platform")
        .annotate(count=Count("id"))
    )
    labels = dict(SocialAccount._meta.get_field("platform").choices or [])
    platforms = sorted(
        (
            {
                "platform": row["social_account__platform"],
                "label": labels.get(row["social_account__platform"], row["social_account__platform"]),
                "count": row["count"],
            }
            for row in per_platform
        ),
        key=lambda e: (-e["count"], str(e["label"])),
    )

    month_start = _day_start(first, display_tz)
    channelless = len(
        _channelless_calendar_drafts(workspace, request, month_start, _day_start(last + timedelta(days=1), display_tz))
    )

    special_dates = 0
    if context.get("show_holidays"):
        special_dates = sum(len(entries) for entries in get_holidays_for_range(first, last, workspace).values())

    context.update(
        {
            "month_summary": {
                "total": sum(p["count"] for p in platforms) + channelless,
                "without_channel": channelless,
                "special_dates": special_dates,
                "platforms": platforms,
            },
            "upcoming_posts": _upcoming_posts(workspace, request, display_tz, _tz.now().astimezone(display_tz).date()),
        }
    )


# Statuses that will never go out on their own, so "upcoming" leaves them out.
_NOT_UPCOMING_STATUSES = ("publishing", "published", "failed", "rejected")
UPCOMING_POSTS_LIMIT = 3


def _upcoming_posts(workspace, request, display_tz, today):
    """The next posts due from now, under the calendar's filters, with a day label."""
    from django.utils import timezone as _tz
    from django.utils.formats import date_format

    platform_posts = (
        _get_filtered_platform_posts(workspace, request)
        .filter(effective_at__gte=_tz.now())
        .exclude(status__in=_NOT_UPCOMING_STATUSES)
        .order_by("effective_at")[:UPCOMING_POSTS_LIMIT]
    )
    upcoming = []
    for pp in platform_posts:
        day = pp.effective_at.astimezone(display_tz).date()
        if day == today:
            label = _("Today")
        elif day == today + timedelta(days=1):
            label = _("Tomorrow")
        else:
            label = date_format(day, "j M")
        upcoming.append({"pp": pp, "day_label": label})
    return upcoming


def _month_view(request, workspace, target_date, context):
    """Render month view calendar grid."""
    _month_view_data(request, workspace, target_date, context)
    template = "calendar/partials/month_grid.html" if request.htmx else "calendar/calendar.html"
    return render(request, template, context)


def _week_view_data(request, workspace, target_date, context):
    """Populate context with week view data (no rendering)."""
    import zoneinfo

    display_tz = zoneinfo.ZoneInfo(context.get("display_timezone", "UTC"))

    # Find Monday of the target week
    monday = target_date - timedelta(days=target_date.weekday())
    week_days = [monday + timedelta(days=i) for i in range(7)]

    # Widen query by ±1 day to handle timezone boundary shifts
    platform_posts = list(
        _get_filtered_platform_posts(workspace, request)
        .filter(
            effective_at__date__gte=week_days[0] - timedelta(days=1),
            effective_at__date__lte=week_days[6] + timedelta(days=1),
        )
        .order_by("effective_at")
    )

    # Group the rows by (date, hour) in the display timezone
    channelless = _channelless_calendar_drafts(
        workspace,
        request,
        _day_start(week_days[0], display_tz),
        _day_start(week_days[6] + timedelta(days=1), display_tz),
    )
    week_days_set = set(week_days)
    posts_by_slot = defaultdict(list)
    for pp in _with_channelless([pp for pp in platform_posts if pp.effective_at], channelless):
        local_dt = pp.effective_at.astimezone(display_tz)
        if local_dt.date() in week_days_set:
            key = (local_dt.date(), local_dt.hour)
            posts_by_slot[key].append(pp)

    slots_by_hour = _get_calendar_slot_occurrences(workspace, request, display_tz, week_days, platform_posts)
    hours = list(range(0, 24))

    # Build a grid structure the template can iterate:
    # week_slots = [(hour, [cell, ...]), ...] where each cell is a dict with
    # day/posts/slots plus the workspace-tz compose_date/compose_time used by the
    # "Create post" CTA (so it schedules correctly under a non-workspace display tz).
    workspace_tz = zoneinfo.ZoneInfo(workspace.effective_timezone or "UTC")
    week_slots = []
    for hour in hours:
        day_cells = []
        for day in week_days:
            key = (day, hour)
            compose_date, compose_time = _cell_compose_params(day, hour, display_tz, workspace_tz)
            day_cells.append(
                {
                    "day": day,
                    "posts": posts_by_slot.get(key, []),
                    "slots": slots_by_hour.get(key, []),
                    "compose_date": compose_date,
                    "compose_time": compose_time,
                }
            )
        week_slots.append((hour, day_cells))

    from django.utils import timezone as _tz

    now = _tz.now().astimezone(display_tz)
    context.update(
        {
            "week_days": week_days,
            "hours": hours,
            "week_slots": week_slots,
            "today": now.date(),
            "current_hour": now.hour,
            "prev_date": (monday - timedelta(weeks=1)).isoformat(),
            "next_date": (monday + timedelta(weeks=1)).isoformat(),
            "period_label": week_label(week_days[0], week_days[6]),
        }
    )
    _side_panel_data(request, workspace, target_date, context)


def _week_view(request, workspace, target_date, context):
    """Render week view with hourly rows."""
    _week_view_data(request, workspace, target_date, context)
    template = "calendar/partials/week_grid.html" if request.htmx else "calendar/calendar.html"
    return render(request, template, context)


def _day_view_data(request, workspace, target_date, context):
    """Populate context with day view data (no rendering)."""
    import zoneinfo

    display_tz = zoneinfo.ZoneInfo(context.get("display_timezone", "UTC"))

    # Widen query by ±1 day to handle timezone boundary shifts
    platform_posts = list(
        _get_filtered_platform_posts(workspace, request)
        .filter(
            effective_at__date__gte=target_date - timedelta(days=1),
            effective_at__date__lte=target_date + timedelta(days=1),
        )
        .order_by("effective_at")
    )

    # Group by hour in the display timezone, filtering to the target date
    channelless = _channelless_calendar_drafts(
        workspace, request, _day_start(target_date, display_tz), _day_start(target_date + timedelta(days=1), display_tz)
    )
    posts_by_hour = defaultdict(list)
    for pp in _with_channelless([pp for pp in platform_posts if pp.effective_at], channelless):
        local_dt = pp.effective_at.astimezone(display_tz)
        if local_dt.date() == target_date:
            posts_by_hour[local_dt.hour].append(pp)

    slots_by_hour = _get_calendar_slot_occurrences(workspace, request, display_tz, [target_date], platform_posts)
    hours = list(range(0, 24))

    # One cell per hour. ``compose_date``/``compose_time`` are the workspace-tz
    # wall time of the cell so the "Create post" CTA schedules at the right
    # instant even when the display timezone differs from the workspace one.
    workspace_tz = zoneinfo.ZoneInfo(workspace.effective_timezone or "UTC")
    day_slots = []
    for hour in hours:
        compose_date, compose_time = _cell_compose_params(target_date, hour, display_tz, workspace_tz)
        day_slots.append(
            {
                "hour": hour,
                "posts": posts_by_hour.get(hour, []),
                "slots": slots_by_hour.get((target_date, hour), []),
                "compose_date": compose_date,
                "compose_time": compose_time,
            }
        )

    from django.utils import timezone as _tz

    now = _tz.now().astimezone(display_tz)
    context.update(
        {
            "day_slots": day_slots,
            "hours": hours,
            "target_date": target_date,
            "is_today": target_date == now.date(),
            "is_past_day": target_date < now.date(),
            "current_hour": now.hour,
            "prev_date": (target_date - timedelta(days=1)).isoformat(),
            "next_date": (target_date + timedelta(days=1)).isoformat(),
            "period_label": day_label(target_date),
        }
    )
    _side_panel_data(request, workspace, target_date, context)


def _day_view(request, workspace, target_date, context):
    """Render day view with detailed hour timeline."""
    _day_view_data(request, workspace, target_date, context)
    template = "calendar/partials/day_grid.html" if request.htmx else "calendar/calendar.html"
    return render(request, template, context)


def _list_view(request, workspace, target_date, context):
    """Render list/table view of posts."""
    posts = _get_filtered_posts(workspace, request).order_by("-scheduled_at", "-created_at")[:200]

    context.update(
        {
            "posts": posts,
            "period_label": _("All Posts"),
            "prev_date": target_date.isoformat(),
            "next_date": target_date.isoformat(),
        }
    )

    template = "calendar/partials/list_view.html" if request.htmx else "calendar/calendar.html"
    return render(request, template, context)


# ---------------------------------------------------------------------------
# Publish page tab views (HTMX partials)
# ---------------------------------------------------------------------------


def _render_tab(request, workspace, tab):
    """Shared HTMX-tab renderer used by the four `publish_tab_*` endpoints."""
    ctx = _get_tab_context(request, workspace, tab)
    ctx["is_htmx"] = True
    # Refresh all four tab-bar badges out-of-band so counts stay in sync when a
    # tab is switched or reloaded (they live outside the swapped #tab-content).
    ctx.update(_publish_tab_counts(workspace, request))
    ctx["render_tab_counts_oob"] = True
    _list_side_panel_data(request, workspace, ctx)
    return render(request, _TAB_TEMPLATES[tab], ctx)


def _list_side_panel_data(request, workspace, context):
    """Side panel of the list mode: the month shown (``date`` param, else the current one)."""
    import zoneinfo

    from django.utils import timezone as _tz

    context.setdefault("show_holidays", special_dates_enabled(workspace))
    today = _tz.now().astimezone(zoneinfo.ZoneInfo(context["display_timezone"])).date()
    _side_panel_data(request, workspace, _parse_date(request.GET.get("date"), default=today), context)


@login_required
def publish_tab_queue(request, workspace_id):
    """HTMX partial: Queue tab content - shows all scheduled platform posts."""
    workspace = _get_workspace(request, workspace_id)
    return _render_tab(request, workspace, "queue")


@login_required
def publish_tab_drafts(request, workspace_id):
    """HTMX partial: Drafts tab content for the publish page."""
    workspace = _get_workspace(request, workspace_id)
    return _render_tab(request, workspace, "drafts")


@login_required
def publish_tab_approvals(request, workspace_id):
    """HTMX partial: Approvals tab content for the publish page."""
    workspace = _get_workspace(request, workspace_id)
    return _render_tab(request, workspace, "approvals")


@login_required
def publish_tab_sent(request, workspace_id):
    """HTMX partial: Sent tab content for the publish page."""
    workspace = _get_workspace(request, workspace_id)
    return _render_tab(request, workspace, "sent")


@login_required
def day_posts(request, workspace_id):
    """The posts of one day (``date``), under the calendar's filters, for the month grid's day pop-up."""
    import zoneinfo

    workspace = _get_workspace(request, workspace_id)
    display_timezone = _coerce_timezone(request.GET.get("tz"), workspace.effective_timezone)
    tz = zoneinfo.ZoneInfo(display_timezone)
    day = _parse_date(request.GET.get("date"))
    start = datetime.combine(day, time.min, tzinfo=tz)
    platform_posts = (
        _get_filtered_platform_posts(workspace, request)
        .filter(effective_at__gte=start, effective_at__lt=start + timedelta(days=1))
        .order_by("effective_at")
    )
    return render(
        request,
        "calendar/partials/_day_posts.html",
        {
            "workspace": workspace,
            "day": day,
            "platform_posts": _with_channelless(
                platform_posts, _channelless_calendar_drafts(workspace, request, start, start + timedelta(days=1))
            ),
            "display_timezone": display_timezone,
        },
    )


def _platform_post_in(workspace, platform_post_id):
    return get_object_or_404(
        PlatformPost.objects.select_related("post", "post__author", "social_account"),
        id=platform_post_id,
        post__workspace=workspace,
    )


def _render_post_card(request, workspace, pp):
    from apps.automations.matching import COMMENT_PLATFORMS
    from apps.composer.services import apply_format_media, post_view_url

    attachments = apply_format_media(pp, list(pp.post.media_attachments.select_related("media_asset")))
    mark_group_editable([pp])

    account = pp.social_account
    platform = account.get_platform_display()
    if pp.format == PlatformPost.Format.DEFAULT:
        type_label = _("%(platform)s post") % {"platform": platform}
    else:
        type_label = next(
            (opt["label"] for opt in account.format_options() if opt["format"] == pp.format),
            f"{platform} {pp.get_format_display()}",
        )

    membership = request.workspace_membership
    perms = membership.effective_permissions if membership else {}
    can_change = _can_change_post(request, pp.post)
    return render(
        request,
        "calendar/partials/_post_card.html",
        {
            "workspace": workspace,
            "pp": pp,
            "account": account,
            "media_items": [attachment.media_asset for attachment in attachments],
            "type_label": type_label,
            "display_timezone": _coerce_timezone(request.GET.get("tz"), workspace.effective_timezone),
            "can_clone": perms.get("create_posts", False),
            "can_delete": can_change,
            "can_edit_text": can_change and perms.get("create_posts", False) and pp.network_edit,
            "view_url": post_view_url(pp),
            "can_automate": (
                perms.get("use_inbox", False) and account.platform in COMMENT_PLATFORMS and not pp.is_story
            ),
        },
    )


@login_required
def post_card(request, workspace_id, platform_post_id):
    """The card a calendar chip opens: the post as it goes out, its dates and what can be done with it."""
    workspace = _get_workspace(request, workspace_id)
    return _render_post_card(request, workspace, _platform_post_in(workspace, platform_post_id))


@login_required
@require_permission("create_posts")
@require_POST
def post_card_edit_text(request, workspace_id, platform_post_id):
    """Change the text of a published post on its network, from its card.

    Answers with the card as it now reads. A refusal, ours or the network's,
    keeps the card and answers 422 with the reason.
    """
    from apps.composer.services import PostEditError, edit_published_text

    workspace = _get_workspace(request, workspace_id)
    pp = _platform_post_in(workspace, platform_post_id)
    if not _can_change_post(request, pp.post):
        raise PermissionDenied("You can't change this post.")
    try:
        edit_published_text(pp, request.POST.get("text", ""))
    except PostEditError as exc:
        # base.html shows a failed HTMX request's text in the error toast.
        return HttpResponse(str(exc), status=422, content_type="text/plain; charset=utf-8")
    response = _render_post_card(request, workspace, pp)
    response["HX-Trigger"] = json.dumps(
        {
            "showToast": {
                "tone": "success",
                "title": _("Post updated"),
                "body": _("The new text is live on %(network)s.")
                % {"network": pp.social_account.get_platform_display()},
            }
        }
    )
    return response


@login_required
@require_permission("create_posts")
@require_POST
def dismiss_failure(request, workspace_id, platform_post_id):
    """Mark a failed publication as resolved ("Mark as resolved" in the Sent tab): it
    stops counting as pending and keeps its error in the list."""
    from apps.composer.services import dismiss_failure as dismiss

    workspace = _get_workspace(request, workspace_id)
    pp = _platform_post_in(workspace, platform_post_id)
    if not _can_change_post(request, pp.post):
        return toast_response(
            tone="error", title=_("Only the post's author, or someone who can edit other people's posts, can do this.")
        )
    if not dismiss(pp):
        return toast_response(
            tone="error",
            title=_("This publication is no longer pending."),
            events={"statusBoardChanged": True},
        )
    return toast_response(tone="success", title=_("Marked as resolved."), events={"statusBoardChanged": True})


@login_required
@require_POST
def reschedule_post(request, workspace_id):
    """HTMX endpoint for drag-and-drop rescheduling of a single PlatformPost."""
    from django.utils import timezone
    from django.utils.formats import date_format

    from apps.composer.services import require_publishable, sync_post_scheduled_at

    workspace = _get_workspace(request, workspace_id)
    platform_post_id = request.POST.get("platform_post_id") or request.POST.get("post_id")
    new_datetime_str = request.POST.get("new_datetime")

    if not platform_post_id or not new_datetime_str:
        return JsonResponse({"error": "platform_post_id and new_datetime required"}, status=400)

    pp = get_object_or_404(
        PlatformPost.objects.select_related("post__workspace", "post__author"),
        id=platform_post_id,
        post__workspace=workspace,
    )
    post = pp.post

    # Only draggable statuses can be rescheduled (published/publishing can't).
    if not pp.is_reschedulable:
        return JsonResponse({"error": "Post cannot be rescheduled in its current status."}, status=400)

    # Check RBAC
    membership = request.workspace_membership
    perms = membership.effective_permissions if membership else {}
    is_own_post = post.author_id == request.user.id
    can_edit = is_own_post or perms.get("edit_others_posts", False)
    if not can_edit:
        return JsonResponse({"error": "Permission denied."}, status=403)
    # Dropping a draft/failed chip promotes it to "scheduled" below, which is the
    # publish privilege every other scheduling path gates on (the composer's chip
    # transition, save_post's publish-now branch, REST /schedule). Reject rather
    # than silently degrading the drop to a time-only move.
    if pp.status in _IMPLICIT_SCHEDULE_STATUSES and not perms.get("publish_directly", False):
        return JsonResponse({"error": "You do not have permission to schedule this post."}, status=403)
    # The same drop hands the row to the publisher, so refuse one that can only
    # fail there — an image-only TikTok draft, a pin with no board or image.
    # Checked out here because the ValueError handler below would report it as
    # a bad datetime.
    if pp.status in _IMPLICIT_SCHEDULE_STATUSES and pp.can_transition_to("scheduled"):
        try:
            require_publishable(pp)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)

    try:
        import zoneinfo

        ws_tz = workspace.effective_timezone or "UTC"
        tz = zoneinfo.ZoneInfo(ws_tz)
        new_dt = datetime.fromisoformat(new_datetime_str)
        if new_dt.tzinfo is None:
            new_dt = new_dt.replace(tzinfo=tz)
        # The publisher sends a scheduled row as soon as its time has passed, so
        # a drop on a day or an hour already gone would publish it on the spot.
        # The message names the time because a month cell stands for 09:00.
        if new_dt <= timezone.now():
            return JsonResponse(
                {
                    "error": _("%(when)s has already passed. Move the post to a day and time in the future.")
                    % {"when": date_format(new_dt.astimezone(tz), "SHORT_DATETIME_FORMAT")}
                },
                status=400,
            )
        pp.scheduled_at = new_dt
        # Dropping a draft or a failed chip onto the calendar is an implicit
        # (re)schedule / retry: move it into "scheduled" so the publisher picks
        # it up. Other statuses (approved, scheduled, pending_*) just change
        # time and keep their editorial status.
        # Every field transition_to may write, always: a retry saved without
        # platform_post_id keeps the previous attempt's handle, and the
        # confirmation sweep settles it against that outcome.
        fields = [*PlatformPost.TRANSITION_FIELDS, "scheduled_at", "updated_at"]
        if pp.status == "failed":
            # Retrying a row that is NOT transitioning (already scheduled) still
            # has to shed the last attempt's state, so this cannot simply defer
            # to transition_to.
            pp.publish_error = ""
            pp.retry_count = 0
            pp.next_retry_at = None
            pp.platform_post_id = ""
        if pp.status in _IMPLICIT_SCHEDULE_STATUSES and pp.can_transition_to("scheduled"):
            pp.transition_to("scheduled")
        pp.save(update_fields=fields)
        # Keep any queue entry's slot mirror in step with the manual reschedule
        # so the queue list shows the real time (the slot ops read scheduled_at,
        # but the detail page still orders by assigned_slot_datetime).
        QueueEntry.objects.filter(post=post, queue__social_account=pp.social_account).update(
            assigned_slot_datetime=new_dt
        )
        sync_post_scheduled_at(post)
    except (ValueError, TypeError) as e:
        return JsonResponse({"error": f"Invalid datetime: {e}"}, status=400)

    return HttpResponse(
        status=204,
        headers={"HX-Trigger": json.dumps({"postRescheduled": {"platformPostId": str(pp.id), "postId": str(post.id)}})},
    )


def _promotes_to_scheduled(pp) -> bool:
    """Whether bulk publish moves ``pp`` into ``scheduled``, not just in time.

    Protected rows are never touched, and a row already ``scheduled`` only
    moves in time. One predicate for the publishability check and the publish
    loop, so the check refuses a batch only over rows the loop would promote.
    """
    return (
        pp.status not in PlatformPost.PROTECTED_STATUSES
        and pp.status != "scheduled"
        and pp.can_transition_to("scheduled")
    )


def _bulk_save_platform_posts(rows):
    """Persist the fields the bulk actions mutate, in one statement.

    ``PlatformPost`` has no save signals, so ``bulk_update`` is equivalent to a
    per-row ``save(update_fields=...)`` here and turns an N-query loop into one.
    ``updated_at`` is ``auto_now``, which ``bulk_update`` does not apply, so it
    is stamped explicitly — same reason the per-row saves list it.
    """
    from django.utils import timezone as _tz

    if not rows:
        return
    stamp = _tz.now()
    for row in rows:
        row.updated_at = stamp
    PlatformPost.objects.bulk_update(
        rows,
        [*PlatformPost.TRANSITION_FIELDS, "scheduled_at", "updated_at"],
    )


def _send_back_to_draft(pps) -> list:
    """Unschedule: back to draft and drop the time. Returns the rows that changed.

    The caller syncs their queue entries and parent posts.
    """
    changed = []
    for pp in pps:
        if pp.status in PlatformPost.PROTECTED_STATUSES or pp.status == "draft":
            continue
        if not pp.can_transition_to("draft"):
            continue
        pp.scheduled_at = None
        pp.transition_to("draft")
        changed.append(pp)
    _bulk_save_platform_posts(changed)
    return changed


def _sync_queue_entries(touched):
    """Keep queue mirrors in step with rows a bulk action just changed.

    ``touched`` is ``(platform_post, new_slot_datetime | None)``. A row that was
    deleted or sent back to draft leaves its queue — matching
    ``services.remove_from_queue``, which deletes the entry rather than leaving
    it pointing at an unscheduled post. A row that moved in time carries its
    entry's ``assigned_slot_datetime`` along, matching ``reschedule_post``.
    Without this the queue detail page (which orders by that column) keeps
    showing the old slot, and a deleted child on a multi-platform post strands
    an entry whose channel no longer has a row.
    """
    drop, move = [], {}
    for pp, slot in touched:
        if slot is None:
            drop.append((pp.post_id, pp.social_account_id))
        else:
            move.setdefault(slot, []).append((pp.post_id, pp.social_account_id))

    for post_id, account_id in drop:
        drop_queue_entry_unless_scheduled(post_id, account_id)
    for slot, pairs in move.items():
        for post_id, account_id in pairs:
            QueueEntry.objects.filter(post_id=post_id, queue__social_account_id=account_id).update(
                assigned_slot_datetime=slot
            )


@login_required
@require_POST
def bulk_platform_action(request, workspace_id):
    """Bulk draft / delete / publish on the checkbox-selected PlatformPosts.

    Powers the Publish page's floating selection bar (list + calendar). Only
    rows the user may edit are touched, and ``published``/``publishing`` rows
    are never deleted or moved. Returns the number of rows acted on.

    The whole mutation runs in one transaction: it spans N platform rows, their
    queue mirrors and the parent-Post reconciliation, and a half-applied bulk
    action would leave parents whose ``scheduled_at`` aggregate points at
    children that no longer exist.
    """
    from django.db import transaction
    from django.db.models import F
    from django.db.models.functions import Coalesce
    from django.utils import timezone as _tz

    from apps.composer.services import media_types_by_post, require_publishable, sync_post_scheduled_at

    workspace = _get_workspace(request, workspace_id)
    action = request.POST.get("action")
    pp_ids = request.POST.getlist("platform_post_ids")
    if action not in ("draft", "delete", "publish") or not pp_ids:
        return JsonResponse({"error": "action and platform_post_ids required"}, status=400)

    membership = getattr(request, "workspace_membership", None)
    perms = membership.effective_permissions if membership else {}
    # Publishing now hands rows straight to the publisher's poll loop, skipping
    # the approval workflow — the privilege the composer's chip transition,
    # save_post's publish-now branch and REST /schedule all gate on. Draft and
    # delete stay under plain edit rights.
    if action == "publish" and not perms.get("publish_directly", False):
        return JsonResponse({"error": "You do not have permission to publish directly."}, status=403)

    # Ordered by the time each row is currently due, because the publish branch
    # staggers same-channel rows in iteration order — an unordered ``id__in``
    # would hand out those offsets in arbitrary database order and could publish
    # a later-scheduled Queue post ahead of an earlier one. Rows with no time at
    # all (drafts) sort last, then by creation so the order is fully determined.
    pps = list(
        PlatformPost.objects.filter(id__in=pp_ids, post__workspace=workspace)
        .select_related("post", "social_account")
        .annotate(effective_at=Coalesce("scheduled_at", "post__scheduled_at"))
        .order_by(F("effective_at").asc(nulls_last=True), "post__created_at", "id")
    )
    can_edit_others = perms.get("edit_others_posts", False)
    pps = [pp for pp in pps if pp.post.author_id == request.user.id or can_edit_others]

    if action == "publish":
        # Refuse the whole batch rather than skip the rows that can't publish:
        # a skipped row would vanish from the count with no reason given, and
        # the bar keeps the selection on failure so they can be deselected.
        # Rows already ``scheduled`` are left alone — they were committed
        # before, and publishing now only moves them in time.
        promoting = [pp for pp in pps if _promotes_to_scheduled(pp)]
        media_by_post = media_types_by_post({pp.post_id for pp in promoting})
        blocked = []
        for pp in promoting:
            try:
                require_publishable(pp, media_types=media_by_post.get(pp.post_id, set()))
            except ValueError as exc:
                blocked.append(str(exc))
        if blocked:
            noun = "post" if len(blocked) == 1 else "posts"
            reasons = " ".join(dict.fromkeys(blocked))
            return JsonResponse(
                {"error": f"{len(blocked)} selected {noun} can't publish, so nothing was published. {reasons}"},
                status=400,
            )

    affected = set()
    touched = []  # rows whose queue mirror must follow, as (pp, new_slot_dt|None)
    with transaction.atomic():
        if action == "delete":
            deletable = [pp for pp in pps if pp.status not in PlatformPost.PROTECTED_STATUSES]
            for pp in deletable:
                affected.add(pp.post_id)
                touched.append((pp, None))
            PlatformPost.objects.filter(id__in=[pp.id for pp in deletable]).delete()
            count = len(deletable)
        elif action == "draft":
            changed = _send_back_to_draft(pps)
            for pp in changed:
                affected.add(pp.post_id)
                touched.append((pp, None))
            count = len(changed)
        else:
            # Publish now. Rows on the same channel are staggered a minute apart
            # rather than all stamped with the same instant: posting slots exist
            # to space a channel's output, and firing eight posts at one account
            # in the same publisher tick invites rate limiting.
            now = _tz.now()
            per_channel: dict = {}
            changed = []
            for pp in pps:
                # scheduled → scheduled is not a valid transition (the whole Queue
                # tab is `scheduled`), so those rows only move in time — the
                # publisher takes any scheduled row whose effective time passed.
                if pp.status != "scheduled" and not _promotes_to_scheduled(pp):
                    continue
                slot = now + timedelta(minutes=per_channel.get(pp.social_account_id, 0))
                per_channel[pp.social_account_id] = per_channel.get(pp.social_account_id, 0) + 1
                pp.scheduled_at = slot
                if pp.status == "failed":
                    # Retrying: the previous attempt's failure state must not
                    # ride along into the fresh one — including its publish
                    # handle, which the confirmation sweep would otherwise read
                    # as this attempt's outcome.
                    pp.publish_error = ""
                    pp.retry_count = 0
                    pp.next_retry_at = None
                    pp.platform_post_id = ""
                if pp.status != "scheduled":
                    pp.transition_to("scheduled")
                changed.append(pp)
                affected.add(pp.post_id)
                touched.append((pp, slot))
            _bulk_save_platform_posts(changed)
            count = len(changed)

        _sync_queue_entries(touched)

        # Reconcile each touched parent Post (aggregate scheduled_at) and drop any
        # post whose last platform row was just deleted. Fetched in one query with
        # the children prefetched, so the loop below adds none.
        posts = Post.objects.filter(id__in=affected, workspace=workspace).prefetch_related("platform_posts")
        for post in posts:
            if not post.platform_posts.all():
                post.delete()
            else:
                sync_post_scheduled_at(post)

    # Plain JSON, not an HX-Trigger header: the selection bar posts with fetch(),
    # not htmx, and fires its own calendar/tab refresh events on success.
    return JsonResponse({"action": action, "count": count})


@login_required
def posting_slots(request, workspace_id):
    """Manage posting slots for a workspace's social accounts."""
    workspace = _get_workspace(request, workspace_id)
    accounts = (
        SocialAccount.objects.for_workspace(workspace.id)
        .publishable()
        .filter(
            connection_status=SocialAccount.ConnectionStatus.CONNECTED,
        )
    )

    slots = (
        PostingSlot.objects.filter(
            social_account__in=accounts,
        )
        .select_related("social_account")
        .order_by("social_account", "day_of_week", "time")
    )

    # Group by account
    slots_by_account = defaultdict(list)
    for slot in slots:
        slots_by_account[slot.social_account_id].append(slot)

    context = {
        "workspace": workspace,
        "accounts": accounts,
        "slots_by_account": dict(slots_by_account),
        "day_choices": PostingSlot.DayOfWeek.choices,
    }
    return render(request, "calendar/posting_slots.html", context)


@login_required
@require_POST
@require_permission("manage_social_accounts")
def save_posting_slot(request, workspace_id):
    """Create or update a posting slot."""
    workspace = _get_workspace(request, workspace_id)
    account_id = request.POST.get("social_account_id")
    day = request.POST.get("day_of_week")
    time_str = request.POST.get("time")

    if not all([account_id, day, time_str]):
        return JsonResponse({"error": "All fields required."}, status=400)

    account = get_object_or_404(
        SocialAccount,
        id=account_id,
        workspace=workspace,
    )

    try:
        slot_time = time.fromisoformat(time_str)
    except (ValueError, TypeError):
        return JsonResponse({"error": "Invalid time format."}, status=400)

    slot, created = PostingSlot.objects.get_or_create(
        social_account=account,
        day_of_week=int(day),
        time=slot_time,
        defaults={"is_active": True},
    )

    if request.htmx:
        return _slots_updated_response(account.id)
    return JsonResponse({"id": str(slot.id), "created": created})


@login_required
@require_POST
@require_permission("manage_social_accounts")
def delete_posting_slot(request, workspace_id, slot_id):
    """Delete a posting slot.

    Idempotent: a slot that is already gone (stale page, concurrent delete, or a
    double-click) still returns the grid-refresh trigger so the phantom row
    clears instead of 404ing.
    """
    workspace = _get_workspace(request, workspace_id)
    slot = PostingSlot.objects.filter(
        id=slot_id,
        social_account__workspace=workspace,
    ).first()
    if slot is None:
        return _missing_slot_response(request, {"deleted": False})

    account_id = str(slot.social_account_id)
    slot.delete()
    if request.htmx:
        return _slots_updated_response(account_id)
    return JsonResponse({"deleted": True})


@login_required
@require_permission("manage_social_accounts")
def account_posting_slots_partial(request, workspace_id):
    """Return the posting slots grid partial for a single account (HTMX)."""
    workspace = _get_workspace(request, workspace_id)
    account_id = request.GET.get("social_account_id")
    account = get_object_or_404(
        SocialAccount.objects.prefetch_related("posting_slots"),
        id=account_id,
        workspace=workspace,
    )
    return render(
        request,
        "social_accounts/partials/_posting_slots_grid.html",
        {"account": account, "workspace_id": workspace_id},
    )


@login_required
@require_POST
@require_permission("manage_social_accounts")
def toggle_posting_slot_day(request, workspace_id):
    """Toggle is_active for all posting slots of an account on a given day.

    Account-level op: unlike delete/update (which self-heal a vanished *slot*),
    this acts on the *account*, so a 404 on a missing account is intentional —
    if the account itself is gone the whole card is stale, not just the grid.
    """
    workspace = _get_workspace(request, workspace_id)
    account_id = request.POST.get("social_account_id")
    day = request.POST.get("day_of_week")

    if not account_id or day is None:
        return JsonResponse({"error": "Missing fields."}, status=400)

    account = get_object_or_404(SocialAccount, id=account_id, workspace=workspace)
    try:
        day_int = int(day)
    except (ValueError, TypeError):
        return JsonResponse({"error": "Invalid day_of_week."}, status=400)
    slots = PostingSlot.objects.filter(social_account=account, day_of_week=day_int)

    if not slots.exists():
        return HttpResponse(status=204)

    # If all active → deactivate; otherwise → activate all
    all_active = not slots.filter(is_active=False).exists()
    slots.update(is_active=not all_active)

    if request.htmx:
        return _slots_updated_response(account_id)
    return JsonResponse({"toggled": True})


@login_required
@require_POST
@require_permission("manage_social_accounts")
def update_posting_slot(request, workspace_id, slot_id):
    """Update a posting slot's time.

    Idempotent: a slot that is already gone refreshes the grid (clearing the
    phantom row) instead of 404ing.
    """
    workspace = _get_workspace(request, workspace_id)
    slot = PostingSlot.objects.filter(
        id=slot_id,
        social_account__workspace=workspace,
    ).first()
    if slot is None:
        return _missing_slot_response(request, {"updated": False})

    time_str = request.POST.get("time")
    if not time_str:
        return JsonResponse({"error": "Time is required."}, status=400)

    try:
        new_time = time.fromisoformat(time_str)
    except (ValueError, TypeError):
        return JsonResponse({"error": "Invalid time format."}, status=400)

    # Check for duplicate
    if (
        PostingSlot.objects.filter(
            social_account=slot.social_account,
            day_of_week=slot.day_of_week,
            time=new_time,
        )
        .exclude(id=slot.id)
        .exists()
    ):
        return JsonResponse({"error": "A slot at that time already exists."}, status=409)

    slot.time = new_time
    slot.save(update_fields=["time", "updated_at"])

    account_id = str(slot.social_account_id)
    if request.htmx:
        return _slots_updated_response(account_id)
    return JsonResponse({"updated": True})


# ---------------------------------------------------------------------------
# Queue CRUD
# ---------------------------------------------------------------------------


@login_required
def queue_list(request, workspace_id):
    """List all queues for this workspace."""
    workspace = _get_workspace(request, workspace_id)
    queues = Queue.objects.for_workspace(workspace.id).select_related("social_account", "category")
    accounts = channel_accounts(workspace)
    categories = ContentCategory.objects.for_workspace(workspace.id)

    return render(
        request,
        "calendar/queues.html",
        {
            "workspace": workspace,
            "queues": queues,
            "accounts": accounts,
            "categories": categories,
        },
    )


@login_required
@require_POST
@require_permission("manage_social_accounts")
def queue_create(request, workspace_id):
    """Create a new queue."""
    workspace = _get_workspace(request, workspace_id)
    name = request.POST.get("name", "").strip()
    account_id = request.POST.get("social_account_id")
    category_id = request.POST.get("category_id") or None

    if not name or not account_id:
        return JsonResponse({"error": "Name and account required."}, status=400)

    account = get_object_or_404(SocialAccount, id=account_id, workspace=workspace)

    # Scope category to the same workspace — without this, the queue could be
    # bound to a category from another workspace via a forged POST.
    category = None
    if category_id:
        category = get_object_or_404(ContentCategory, id=category_id, workspace=workspace)

    Queue.objects.create(
        workspace=workspace,
        name=name,
        social_account=account,
        category=category,
    )

    if request.htmx:
        return HttpResponse(status=204, headers={"HX-Trigger": "queueChanged"})
    return redirect("calendar:queue_list", workspace_id=workspace.id)


@login_required
def queue_detail(request, workspace_id, queue_id):
    """Show queue entries in order with drag-to-reorder."""
    from django.db.models import F

    workspace = _get_workspace(request, workspace_id)
    queue = get_object_or_404(Queue, id=queue_id, workspace=workspace)
    # Slot datetime is the source of truth for order now (positions can be sparse
    # after gap-fills); show entries chronologically, unslotted ones last.
    entries = list(
        queue.entries.select_related("post__author")
        .prefetch_related("post__platform_posts__social_account")
        .order_by(F("assigned_slot_datetime").asc(nulls_last=True), "position")
    )
    for entry in entries:
        entry.can_change = _can_change_post(request, entry.post)

    return render(
        request,
        "calendar/queue_detail.html",
        {
            "workspace": workspace,
            "queue": queue,
            "entries": entries,
            # A reorder swaps the times of every entry, so it takes rights over all of them.
            "can_reorder": all(entry.can_change for entry in entries),
        },
    )


@login_required
@require_POST
@require_permission("manage_social_accounts")
def queue_delete(request, workspace_id, queue_id):
    """Delete a queue."""
    workspace = _get_workspace(request, workspace_id)
    queue = get_object_or_404(Queue, id=queue_id, workspace=workspace)
    queue.delete()

    if request.htmx:
        return HttpResponse(status=204, headers={"HX-Trigger": "queueChanged"})
    return redirect("calendar:queue_list", workspace_id=workspace.id)


@login_required
@require_POST
def queue_reorder(request, workspace_id, queue_id):
    """Reorder queue entries via HTMX drag-and-drop."""
    workspace = _get_workspace(request, workspace_id)
    queue = get_object_or_404(Queue, id=queue_id, workspace=workspace)

    entry_ids_str = request.POST.get("entry_ids", "")
    entry_ids = [s.strip() for s in entry_ids_str.split(",") if s.strip()]

    # A reorder hands each named entry another entry's time, so the caller needs
    # rights over every post it names.
    named = queue.entries.filter(id__in=entry_ids).select_related("post")
    if not all(_can_change_post(request, entry.post) for entry in named):
        return JsonResponse({"error": "Permission denied."}, status=403)

    from .services import reorder_queue

    reorder_queue(queue, entry_ids)

    if request.htmx:
        return HttpResponse(status=204, headers={"HX-Trigger": "queueReordered"})
    return JsonResponse({"reordered": True})


@login_required
@require_POST
def queue_entry_remove(request, workspace_id, queue_id, entry_id):
    """Remove a single post from a queue, leaving a gap (comment §3).

    Workspace-scoped and idempotent: a vanished entry (stale page, double-click)
    still refreshes the list via the ``queueReordered`` trigger instead of 404ing.
    """
    workspace = _get_workspace(request, workspace_id)
    entry = (
        QueueEntry.objects.filter(id=entry_id, queue_id=queue_id, queue__workspace=workspace)
        .select_related("post", "queue__social_account")
        .first()
    )
    if entry is not None:
        if not _can_change_post(request, entry.post):
            return JsonResponse({"error": "Permission denied."}, status=403)

        from .services import remove_from_queue

        remove_from_queue(entry)

    if request.htmx:
        return HttpResponse(status=204, headers={"HX-Trigger": "queueReordered"})
    return JsonResponse({"removed": entry is not None})


@login_required
@require_POST
def queue_entry_reslot(request, workspace_id, queue_id, entry_id):
    """Move a queued post to the queue's next open slot (comment §4)."""
    workspace = _get_workspace(request, workspace_id)
    entry = get_object_or_404(
        QueueEntry.objects.select_related("post", "queue__social_account"),
        id=entry_id,
        queue_id=queue_id,
        queue__workspace=workspace,
    )
    if not _can_change_post(request, entry.post):
        return JsonResponse({"error": "Permission denied."}, status=403)

    from .services import QueueFullError, reslot_to_next_available

    try:
        reslot_to_next_available(entry)
    except QueueFullError:
        return JsonResponse({"error": "No open slot within the scheduling horizon."}, status=409)

    if request.htmx:
        return HttpResponse(status=204, headers={"HX-Trigger": "queueReordered"})
    return JsonResponse({"reslotted": True})


# ---------------------------------------------------------------------------
# Custom Calendar Events CRUD
# ---------------------------------------------------------------------------


def _event_form_error(request, message):
    """A refused event form: a toast for the modal (it stays open), else a 400."""
    if request.htmx:
        return toast_response(tone="error", title=message)
    return JsonResponse({"error": message}, status=400)


@login_required
@require_permission("create_posts")
@require_POST
def event_create(request, workspace_id):
    """Create a campaign (a CustomCalendarEvent) from the calendar's "New campaign" modal."""
    workspace = _get_workspace(request, workspace_id)
    title = request.POST.get("title", "").strip()
    start_date_str = request.POST.get("start_date", "")
    end_date_str = request.POST.get("end_date", "")
    color = request.POST.get("color", "#7c3aed")
    description = request.POST.get("description", "").strip()

    if not title or not start_date_str or not end_date_str:
        return _event_form_error(request, _("Fill in the name and the dates."))

    if not is_valid_hex_color(color):
        return _event_form_error(request, _("Choose a valid colour."))

    try:
        start = date.fromisoformat(start_date_str)
        end = date.fromisoformat(end_date_str)
    except (ValueError, TypeError):
        return _event_form_error(request, _("Enter valid dates."))

    if end < start:
        end = start

    recurrence = request.POST.get("recurrence", CustomCalendarEvent.Recurrence.NONE)
    if recurrence not in CustomCalendarEvent.Recurrence.values:
        recurrence = CustomCalendarEvent.Recurrence.NONE

    CustomCalendarEvent.objects.create(
        workspace=workspace,
        title=title,
        description=description,
        start_date=start,
        end_date=end,
        color=color,
        recurrence=recurrence,
        created_by=request.user,
    )

    if request.htmx:
        # event-saved closes the modal; calendarRefresh redraws the grid with the new date.
        return toast_response(
            tone="success",
            title=_("Campaign added to the calendar."),
            events={"calendarRefresh": True, "event-saved": True},
        )
    return JsonResponse({"created": True})


@login_required
@require_permission("create_posts")
@require_POST
def event_edit(request, workspace_id, event_id):
    """Edit a custom calendar event."""
    workspace = _get_workspace(request, workspace_id)
    event = get_object_or_404(CustomCalendarEvent, id=event_id, workspace=workspace)

    title = request.POST.get("title", event.title).strip()
    if not title:
        return _event_form_error(request, _("Fill in the name and the dates."))
    event.title = title
    event.description = request.POST.get("description", event.description).strip()
    new_color = request.POST.get("color", event.color)
    if not is_valid_hex_color(new_color):
        return _event_form_error(request, _("Choose a valid colour."))
    event.color = new_color

    import contextlib

    start_str = request.POST.get("start_date")
    end_str = request.POST.get("end_date")
    if start_str:
        with contextlib.suppress(ValueError, TypeError):
            event.start_date = date.fromisoformat(start_str)
    if end_str:
        with contextlib.suppress(ValueError, TypeError):
            event.end_date = date.fromisoformat(end_str)
    if event.end_date < event.start_date:
        event.end_date = event.start_date
    if request.POST.get("recurrence") in CustomCalendarEvent.Recurrence.values:
        event.recurrence = request.POST["recurrence"]

    event.save()

    if request.htmx:
        return toast_response(
            tone="success", title=_("Campaign updated."), events={"calendarRefresh": True, "event-saved": True}
        )
    return JsonResponse({"updated": True})


@login_required
@require_permission("create_posts")
@require_POST
def event_delete(request, workspace_id, event_id):
    """Delete a custom calendar event."""
    workspace = _get_workspace(request, workspace_id)
    event = get_object_or_404(CustomCalendarEvent, id=event_id, workspace=workspace)
    event.delete()

    if request.htmx:
        return toast_response(
            tone="success", title=_("Campaign deleted."), events={"calendarRefresh": True, "event-saved": True}
        )
    return JsonResponse({"deleted": True})


def _toggle_workspace_setting(workspace, key, current: bool):
    """Flip a calendar on/off workspace setting and reload the page that asked."""
    from apps.settings_manager.models import WorkspaceSetting

    WorkspaceSetting.objects.update_or_create(workspace=workspace, key=key, defaults={"value": not current})
    return HttpResponse(status=204, headers={"HX-Refresh": "true"})


@login_required
@require_permission("create_posts")
@require_POST
def special_dates_toggle(request, workspace_id):
    """Show or hide the holidays and commercial dates for the whole workspace."""
    from .services import SPECIAL_DATES_SETTING

    workspace = _get_workspace(request, workspace_id)
    return _toggle_workspace_setting(workspace, SPECIAL_DATES_SETTING, special_dates_enabled(workspace))


@login_required
@require_permission("create_posts")
@require_POST
def drafts_toggle(request, workspace_id):
    """Show or hide draft posts on the calendar for the whole workspace."""
    from .services import DRAFTS_SETTING

    workspace = _get_workspace(request, workspace_id)
    return _toggle_workspace_setting(workspace, DRAFTS_SETTING, drafts_shown(workspace))


@login_required
@require_permission("create_posts")
@require_POST
def custom_events_toggle(request, workspace_id):
    """Show or hide the workspace's own calendar events for the whole workspace."""
    from .services import CUSTOM_EVENTS_SETTING

    workspace = _get_workspace(request, workspace_id)
    return _toggle_workspace_setting(workspace, CUSTOM_EVENTS_SETTING, custom_events_enabled(workspace))


@login_required
@require_permission("create_posts")
@require_POST
def status_board_move(request, workspace_id, platform_post_id):
    """Drop a card of the status board on a column; runs the service for that move."""
    from django.db import transaction

    from apps.approvals.services import approve_post, submit_for_review
    from apps.composer.services import require_publishable, sync_post_scheduled_at

    from . import status_board

    workspace = _get_workspace(request, workspace_id)
    pp = get_object_or_404(
        PlatformPost.objects.select_related("post", "social_account"), id=platform_post_id, post__workspace=workspace
    )
    target = status_board.column(request.POST.get("column"))
    perms = request.workspace_membership.effective_permissions
    try:
        if target is None:
            raise status_board.MoveRefusedError(_("Unknown column."))
        status_board.check_move(pp, target, perms, request.user)
        if pp.status in target.statuses:
            return HttpResponse(status=204)
        if target.key == "scheduled":
            require_publishable(pp)
    except (status_board.MoveRefusedError, ValueError) as exc:
        return toast_response(
            tone="error", title=_("The post was not moved."), body=str(exc), events={"statusBoardChanged": True}
        )

    if target.key == "review":
        submit_for_review(pp, request.user, workspace)
    elif target.key == "approved":
        approve_post(pp, request.user, workspace)
    elif target.key == "draft":
        with transaction.atomic():
            _send_back_to_draft([pp])
            _sync_queue_entries([(pp, None)])
            sync_post_scheduled_at(pp.post)
    else:
        with transaction.atomic():
            if pp.status == PlatformPost.Status.FAILED:
                pp.publish_error = ""
                pp.retry_count = 0
                pp.next_retry_at = None
                pp.platform_post_id = ""
            pp.scheduled_at = pp.scheduled_at or pp.post.scheduled_at
            pp.transition_to("scheduled")
            _bulk_save_platform_posts([pp])
            sync_post_scheduled_at(pp.post)
    pp.refresh_from_db(fields=["status"])
    return toast_response(
        tone="success",
        title=_("Moved to “%(column)s”.") % {"column": target.label},
        body=pp.get_status_display() if pp.status not in target.statuses else "",
        events={"statusBoardChanged": True},
    )


@login_required
@require_permission("create_posts")
@require_POST
def date_segment_toggle(request, workspace_id, segment_id):
    """Follow or stop following a segment's special dates, for the whole brand."""
    from .services import toggle_date_segment

    workspace = _get_workspace(request, workspace_id)
    segment = get_object_or_404(DateSegment, id=segment_id, is_active=True)
    toggle_date_segment(workspace, segment)
    return redirect("composer:create_dates", workspace_id=workspace.id)


@login_required
@require_permission("create_posts")
@require_POST
def special_date_favorite(request, workspace_id):
    """Save or drop a special date among the brand's favorites."""
    from .services import toggle_favorite_date

    workspace = _get_workspace(request, workspace_id)
    key = request.POST.get("key", "")
    # ``b:<slug>`` of a built-in date or ``d:<uuid>`` of one of the operator's.
    if not re.fullmatch(r"[bd]:[a-z0-9-]{1,60}", key):
        return JsonResponse({"error": "invalid key"}, status=400)
    return JsonResponse({"favorite": toggle_favorite_date(workspace, key)})
