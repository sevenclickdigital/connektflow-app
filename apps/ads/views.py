"""Meta Ads screens: connect, choose the ad account/Pixel/Page, campaigns and insights.

Reading (campaigns, numbers) needs ``view_analytics``. Anything that changes the
connection or a campaign — which is spending money — needs
``manage_social_accounts``, the same permission that connects accounts.
"""

from __future__ import annotations

import logging
import secrets

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext_lazy, pgettext_lazy, to_locale
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_ratelimit.decorators import ratelimit

from apps.accounts.impersonation import no_takeover
from apps.common.htmx import lazy_body_urls, toast_response, wants_lazy_body
from apps.common.periods import Period, parse_period
from apps.members.decorators import require_permission
from apps.members.models import WorkspaceMembership
from apps.social_accounts.views import _sign_state, _unsign_state, finish_in_popup
from apps.workspaces.models import Workspace

from . import campaign_store, pinterest, services
from .forms import AdCreateForm, AdSetEditForm, AssetChoiceForm, CampaignCreateForm, CampaignRenameForm
from .models import AdsConnection

logger = logging.getLogger(__name__)

OAUTH_SESSION_KEY = "ads_oauth"
STATE_PLATFORM = "meta_ads"
INTEREST_QUERY_MIN, INTEREST_QUERY_MAX = 2, 80
SETTINGS_STEPS = ("account", "pixel", "page")


def _period(request) -> Period:
    return parse_period(
        request.GET, choices=services.RANGE_CHOICES, default=services.DEFAULT_RANGE, today=timezone.localdate()
    )


def _can_manage(request) -> bool:
    membership = request.workspace_membership
    return bool(membership and membership.effective_permissions.get("manage_social_accounts"))


def platform_tabs(workspace_id, current: str) -> list[dict]:
    """The Meta Ads / Pinterest Ads switch of the Ads pages, when the workspace has both."""
    platforms = set(AdsConnection.objects.for_workspace(workspace_id).values_list("platform", flat=True).distinct())
    if len(platforms) < 2:
        return []
    return [
        {
            "label": _("Meta Ads"),
            "icon": "meta_ads",
            "url": reverse("ads:index", kwargs={"workspace_id": workspace_id}),
            "active": current == AdsConnection.Platform.META,
        },
        {
            "label": _("Pinterest Ads"),
            "icon": "pinterest",
            "url": reverse("ads:pinterest_index", kwargs={"workspace_id": workspace_id}),
            "active": current == AdsConnection.Platform.PINTEREST,
        },
    ]


def reads_stored_copy(connection, period) -> bool:
    """Whether ``period`` is answered from the database: a preset period of a
    connection that has a copy. Such a page needs no placeholder: it draws at once."""
    return not period.custom and campaign_store.is_synced(connection)


def stored_or_live(connection, period, live, campaign_id: str = "") -> dict:
    """The overview and the campaigns of ``period``: a preset period comes from the
    stored copy; a custom one, or a connection with no copy yet, from the platform
    through ``live`` (its ``services`` or ``pinterest`` module). A whole sync is
    several times slower than that one read, so it is left to the hourly task
    and the "Sync" button.

    ``campaign_id`` picks one campaign of the list: ``selected`` is that campaign
    and ``overview`` its numbers in place of the account's. An id that is not in
    the list is ignored.
    """
    stored = reads_stored_copy(connection, period)
    if stored:
        context = {
            "overview": campaign_store.overview(connection, period.days),
            "campaigns": campaign_store.campaigns(connection, period.days),
            "synced_at": connection.campaigns_synced_at,
        }
    else:
        context = {
            "overview": live.account_overview(connection, days=period.days, end=period.end_param),
            "campaigns": live.list_campaigns(connection, days=period.days, end=period.end_param),
        }
    selected = next((c for c in context["campaigns"] if c.id == campaign_id), None) if campaign_id else None
    if selected is not None:
        if stored:
            series = campaign_store.campaign_series(connection, selected.id, period.days)
        else:
            series = live.campaign_series(connection, selected.id, days=period.days, end=period.end_param)
        context["selected"] = selected
        context["overview"] = {
            "totals": selected.insights,
            "changes": services.compare_all(selected.insights, selected.previous) if selected.compared else {},
            "series": series,
        }
    return context


def overview_shell(request, workspace_id, connection, *, prefix: str, tile: str, facts: list[str]) -> dict:
    """What the overview needs around its numbers: the account header's facts and
    the URLs of the page's actions. ``prefix`` is the platform's URL name prefix."""

    def url(name):
        return reverse(f"ads:{prefix}{name}", kwargs={"workspace_id": workspace_id})

    return {
        "workspace_id": workspace_id,
        "connection": connection,
        "period": _period(request),
        "error": "",
        "can_manage": _can_manage(request),
        "tile": tile,
        "facts": facts,
        "overview_url": url("overview"),
        "sync_url": url("sync"),
        "settings_url": url("settings"),
        "new_campaign_url": url("campaign_new"),
        "detail_url_name": f"ads:{prefix}campaign_detail",
        "body_url_name": f"ads:{prefix}campaign_body",
    }


def sync_now(connection):
    """Read the ad account again for the "Sync" button and answer with a toast; the
    page's numbers reload on ``adsSynced``."""
    try:
        campaign_store.sync(connection)
    except services.AdsError as exc:
        return toast_response(tone="error", title=str(exc))
    return toast_response(tone="success", title=_("Campaigns updated."), events={"adsSynced": True})


def _ready_connection(request, workspace_id):
    """The workspace's connection when it can be used, else where to go instead."""
    connection = services.get_connection(request.workspace.id)
    if connection is None or not connection.ad_account_id:
        if connection is not None and _can_manage(request):
            return None, redirect("ads:settings", workspace_id=workspace_id)
        return None, redirect("ads:index", workspace_id=workspace_id)
    return connection, None


# ------------------------------------------------------------------
# Overview
# ------------------------------------------------------------------


def _overview_shell(request, workspace_id, connection) -> dict:
    shell = overview_shell(
        request, workspace_id, connection, prefix="", tile="meta_ads", facts=_account_facts(connection)
    )
    shell["new_ad_url_name"] = "ads:ad_new"
    return shell


def _account_facts(connection) -> list[str]:
    """The line under the ad account's name: its currency, Pixel and Page."""
    return [
        _("Ad account"),
        connection.currency,
        _("Pixel: %(name)s") % {"name": connection.pixel_name or _("No Pixel")},
        _("Page: %(name)s") % {"name": connection.page_name or _("No Page")},
    ]


@login_required
@require_permission("view_analytics")
@ratelimit(key="user", rate="30/m", method="GET", block=True)
@require_GET
def index(request, workspace_id):
    """Connected: the page, with a placeholder the numbers and campaigns load into
    (``overview``). Not connected: whoever can connect goes to Social Accounts;
    anyone else is told it is not set up."""
    connection = services.get_connection(request.workspace.id)
    if connection is None and pinterest.get_connection(request.workspace.id) is not None:
        # The sidebar's Ads entry leads here; Pinterest Ads alone lives on its own page.
        return redirect("ads:pinterest_index", workspace_id=workspace_id)
    context = {
        "workspace_id": workspace_id,
        "connection": connection,
        "can_manage": _can_manage(request),
        "period": _period(request),
        "range_choices": services.RANGE_CHOICES,
        "platform_tabs": platform_tabs(request.workspace.id, AdsConnection.Platform.META),
    }
    if connection is None and context["can_manage"]:
        # Connecting happens on the Social Accounts page, with the other platforms.
        return redirect(f"{reverse('social_accounts:list', kwargs={'workspace_id': workspace_id})}#connect-platforms")
    if connection is not None and not connection.ad_account_id and context["can_manage"]:
        return redirect("ads:settings", workspace_id=workspace_id)
    if connection is not None and connection.ad_account_id and reads_stored_copy(connection, context["period"]):
        # Nothing to wait for: the numbers come with the page.
        context.update(_overview_shell(request, workspace_id, connection))
        context.update(stored_or_live(connection, context["period"], services, request.GET.get("campaign", "")))
        context["overview_ready"] = True
    return render(request, "ads/index.html", context)


@login_required
@require_permission("view_analytics")
@ratelimit(key="user", rate="30/m", method="GET", block=True)
@require_GET
def overview(request, workspace_id):
    """The account's numbers and campaigns: the stored copy for a preset period,
    Meta itself for a custom one (``stored_or_live``).

    Loaded by the index page after it shows, and again after "Sync". A Meta
    refusal comes back as the page's error box, with a 200 so HTMX swaps it in.
    """
    connection = services.get_connection(request.workspace.id)
    if connection is None or not connection.ad_account_id:
        return redirect("ads:index", workspace_id=workspace_id)
    # The index already shows the sign-in error box; a failure caused by the
    # same expired token should not repeat it.
    already_failing = connection.status == AdsConnection.Status.ERROR
    context = _overview_shell(request, workspace_id, connection)
    try:
        context.update(stored_or_live(connection, context["period"], services, request.GET.get("campaign", "")))
    except services.AdsError as exc:
        context["error"] = "" if already_failing else str(exc)
    return render(request, "ads/partials/_overview.html", context)


@login_required
@require_permission("view_analytics")
@ratelimit(key="user", rate="6/m", block=True)
@require_POST
def sync(request, workspace_id):
    """The "Sync" button: read the ad account from Meta now and store it."""
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    return sync_now(connection)


# ------------------------------------------------------------------
# Connection
# ------------------------------------------------------------------


@login_required
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="10/m", method="POST", block=True)
@require_POST
@finish_in_popup
def connect(request, workspace_id):
    """Send the person to Meta's Login dialog with the ads permissions."""
    try:
        client = services.client_for_org(request.org.id)
    except services.AdsNotConfiguredError as exc:
        messages.error(request, str(exc))
        return redirect("ads:index", workspace_id=workspace_id)
    state = start_sign_in(request, workspace_id, session_key=OAUTH_SESSION_KEY, state_platform=STATE_PLATFORM)
    redirect_uri = request.build_absolute_uri(reverse("ads_callback:meta_callback"))
    return redirect(client.get_auth_url(redirect_uri, state))


def checked_callback(request, *, session_key: str, state_platform: str, index_url_name: str, cancelled: str):
    """Check an ads sign-in coming back outside any workspace URL.

    The signed state names the workspace; the session nonce, the user and the
    permission are all checked again before anything is kept. Returns
    ``(workspace, code, None)``, or ``(None, "", response)`` with where to go
    instead (the message already queued).
    """
    session_data = request.session.pop(session_key, {})
    fallback_workspace = session_data.get("workspace_id")
    if request.GET.get("error"):
        messages.error(request, cancelled)
        if fallback_workspace:
            return None, "", redirect(index_url_name, workspace_id=fallback_workspace)
        return None, "", redirect("dashboard")

    try:
        state = _unsign_state(request.GET.get("state", ""))
    except signing.BadSignature:
        messages.error(request, _("Invalid or expired OAuth state. Please try again."))
        return None, "", redirect("dashboard")
    if (
        state.get("platform") != state_platform
        or not session_data
        or session_data.get("nonce") != state.get("nonce")
        or session_data.get("workspace_id") != state.get("workspace_id")
    ):
        messages.error(request, _("OAuth session mismatch. Please try again."))
        return None, "", redirect("dashboard")
    if str(request.user.id) != state.get("user_id"):
        raise PermissionDenied("OAuth state does not match current user.")

    workspace_id = state["workspace_id"]
    membership = WorkspaceMembership.objects.filter(
        user=request.user, workspace_id=workspace_id, workspace__is_archived=False
    ).first()
    if membership is None or not membership.effective_permissions.get("manage_social_accounts"):
        raise PermissionDenied("You no longer have permission to manage this workspace's connections.")
    workspace = get_object_or_404(Workspace, id=workspace_id)

    code = request.GET.get("code", "")
    if not code:
        messages.error(request, _("Missing authorization code or state parameter."))
        return None, "", redirect(index_url_name, workspace_id=workspace_id)
    return workspace, code, None


def start_sign_in(request, workspace_id, *, session_key: str, state_platform: str) -> str:
    """Remember the sign-in in the session and return the signed state to send."""
    nonce = secrets.token_urlsafe(32)
    request.session[session_key] = {"nonce": nonce, "workspace_id": str(workspace_id)}
    return _sign_state(workspace_id, state_platform, request.user.id, nonce)


@login_required
@ratelimit(key="user", rate="20/m", block=True)
@require_GET
@finish_in_popup
def meta_callback(request):
    """Meta's Login dialog comes back here, outside any workspace URL."""
    workspace, code, elsewhere = checked_callback(
        request,
        session_key=OAUTH_SESSION_KEY,
        state_platform=STATE_PLATFORM,
        index_url_name="ads:index",
        cancelled=_("The Meta sign-in was cancelled or refused."),
    )
    if elsewhere:
        return elsewhere
    try:
        services.finish_sign_in(
            workspace=workspace,
            user=request.user,
            code=code,
            redirect_uri=request.build_absolute_uri(request.path),
        )
    except services.AdsError as exc:
        messages.error(request, str(exc))
        return redirect("ads:index", workspace_id=workspace.id)
    messages.success(request, _("Meta Ads connected. Choose the ad account, Pixel and Page to use."))
    return redirect("ads:settings", workspace_id=workspace.id)


@login_required
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="20/m", block=True)
@require_http_methods(["GET", "POST"])
def connection_settings(request, workspace_id):
    """Pick the ad account, the Pixel and the Page, one step each.

    ``?account=`` reads the Pixels and Pages of another account and ``?step=``
    opens on that step, which is how the account step moves on to an account
    whose lists are not on the page yet.

    A GET shows the page at once; the lists, read from Meta (up to three calls),
    load into it after (``partial=body``). A POST that fails renders them inline.
    """
    connection = services.get_connection(request.workspace.id)
    if connection is None:
        return redirect("ads:index", workspace_id=workspace_id)
    base = {"workspace_id": workspace_id, "connection": connection, **lazy_body_urls(request)}
    if request.method == "GET" and not wants_lazy_body(request):
        return render(request, "ads/settings.html", base)
    body_template = "ads/partials/_settings_body.html" if request.method == "GET" else "ads/settings.html"
    wanted = request.POST.get("ad_account_id") or request.GET.get("account", "")
    try:
        choices = services.asset_choices(connection, wanted)
    except services.AdsError as exc:
        return render(request, body_template, {**base, "form": None, "error": str(exc)})

    same_account = bool(choices.account and choices.account.id == connection.ad_account_id)
    initial = {
        "ad_account_id": choices.account.id if choices.account else "",
        "pixel_id": connection.pixel_id if same_account else "",
        "page_id": connection.page_id if same_account else "",
    }
    if len(choices.pixels) == 1 and not initial["pixel_id"]:
        initial["pixel_id"] = choices.pixels[0].id
    if len(choices.pages) == 1 and not initial["page_id"]:
        initial["page_id"] = choices.pages[0].id
    form = AssetChoiceForm(request.POST or None, initial=initial, choices=choices)
    # A refused save comes back to the step it was sent from.
    step = "page" if request.method == "POST" else request.GET.get("step", "")
    if step not in SETTINGS_STEPS or choices.account is None:
        step = "account"
    if request.method == "POST" and form.is_valid():
        try:
            services.choose_assets(
                connection,
                ad_account_id=form.cleaned_data["ad_account_id"],
                pixel_id=form.cleaned_data["pixel_id"],
                page_id=form.cleaned_data["page_id"],
            )
        except services.AdsError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, _("Meta Ads settings saved."))
            return redirect("ads:index", workspace_id=workspace_id)
    return render(request, body_template, {**base, "form": form, "choices": choices, "step": step, "error": ""})


@login_required
@require_permission("manage_social_accounts")
@require_POST
def disconnect(request, workspace_id):
    """Forget the workspace's Meta Ads sign-in; back to the Social Accounts page when it came from there."""
    connection = get_object_or_404(
        AdsConnection, workspace_id=request.workspace.id, platform=AdsConnection.Platform.META
    )
    services.disconnect(connection)
    messages.success(
        request, _("Meta Ads disconnected. Campaigns keep running in the ad account until you stop them there.")
    )
    if request.POST.get("return_to") == "accounts":
        return redirect("social_accounts:list", workspace_id=workspace_id)
    return redirect("ads:index", workspace_id=workspace_id)


# ------------------------------------------------------------------
# Campaigns
# ------------------------------------------------------------------


# The new campaign form's steps, on Meta and on Pinterest; each form says which
# fields the first four hold (``StepsForm.STEPS``), the last is the review and the button.
CAMPAIGN_STEPS = (
    gettext_lazy("Campaign"),
    gettext_lazy("Audience"),
    gettext_lazy("Where it appears"),
    gettext_lazy("Budget and launch"),
    pgettext_lazy("wizard step", "Review"),
)


def check_steps(request, form) -> dict | None:
    """What is still wrong in a new campaign form up to the step the page asks about
    (``up_to``): the errors by field and the first step that has one. ``None`` when
    ``up_to`` is not a number. An uploaded image is only sent, and checked, with step 1."""
    try:
        up_to = min(max(int(request.POST.get("up_to", "")), 1), len(form.STEPS))
    except ValueError:
        return None
    form.is_valid()
    errors = form.errors_up_to(up_to, skip=() if up_to == 1 else ("new_image",))
    step = next((n for n, names in form.STEPS.items() if any(name in errors for name in names)), None)
    return {"errors": errors, "step": step}


def _campaign_form(request, connection) -> CampaignCreateForm:
    return CampaignCreateForm(
        request.POST or None,
        request.FILES or None,
        workspace=request.workspace,
        connection=connection,
        choices=services.targeting_choices(connection),
    )


@login_required
@no_takeover
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="10/m", method="POST", block=True)
@require_http_methods(["GET", "POST"])
def campaign_new(request, workspace_id):
    """The new campaign form, in steps. A refused field reopens its step; a refusal
    from Meta while creating comes back on the review."""
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    form = _campaign_form(request, connection)
    step = 1
    if request.method == "POST":
        if form.is_valid():
            try:
                image_bytes = form.new_image_bytes or services.read_image(form.cleaned_data["image"])
                campaign_id = services.create_campaign(connection, form.to_new_campaign(image_bytes))
                campaign_store.refresh_campaign(connection, campaign_id)
            except services.AdsError as exc:
                form.add_error(None, str(exc))
                step = len(CAMPAIGN_STEPS)
            except OSError:
                logger.exception("Could not read media asset %s for a Meta ad", form.cleaned_data["image"].id)
                form.add_error("image", _("The image file could not be read. Choose another one."))
            else:
                messages.success(request, _("Campaign created, paused. Review it and activate it when you are ready."))
                return redirect("ads:campaign_detail", workspace_id=workspace_id, campaign_id=campaign_id)
        else:
            step = form.first_step_with_errors()
    return render(
        request,
        "ads/campaign_new.html",
        {
            "workspace_id": workspace_id,
            "connection": connection,
            "form": form,
            "choices": form.choices,
            "step": step,
            "steps": CAMPAIGN_STEPS,
            "chosen_image": form.chosen_image(),
            "existing_campaigns": campaign_store.campaign_names(connection),
        },
    )


@login_required
@no_takeover
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="10/m", method="POST", block=True)
@require_http_methods(["GET", "POST"])
def ad_new(request, workspace_id, campaign_id):
    """One more image ad in an ad set of a campaign that exists, created paused.

    The campaign is checked against the connected ad account and its ad sets are
    read from Meta before the form shows; ``services.create_ad`` checks both again.
    """
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    try:
        campaign, _row = services.get_campaign(connection, campaign_id)
        ad_sets = services.campaign_ad_sets(connection, campaign)
    except services.AdsError as exc:
        messages.error(request, str(exc))
        return redirect("ads:index", workspace_id=workspace_id)
    form = AdCreateForm(
        request.POST or None,
        request.FILES or None,
        workspace=request.workspace,
        ad_sets=ad_sets,
        choices=services.targeting_choices(connection),
    )
    if request.method == "POST" and form.is_valid():
        try:
            image_bytes = form.new_image_bytes or services.read_image(form.cleaned_data["image"])
            services.create_ad(connection, campaign.id, form.cleaned_data["ad_set"], form.to_new_ad(image_bytes))
        except services.AdsError as exc:
            form.add_error(None, str(exc))
        except OSError:
            logger.exception("Could not read media asset %s for a Meta ad", form.cleaned_data["image"].id)
            form.add_error("image", _("The image file could not be read. Choose another one."))
        else:
            campaign_store.forget_details(connection)
            if form.cleaned_data["activate"]:
                messages.success(request, _("Ad created and active."))
            else:
                messages.success(request, _("Ad created, paused. Activate it in Meta Ads Manager when it is ready."))
            return _back_to_campaign(workspace_id, campaign.id)
    return render(
        request,
        "ads/ad_new.html",
        {
            "workspace_id": workspace_id,
            "connection": connection,
            "campaign": campaign,
            "ad_sets": ad_sets,
            "form": form,
            "choices": form.choices,
            "chosen_image": form.chosen_image(),
        },
    )


@login_required
@no_takeover
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="60/m", block=True)
@require_POST
def campaign_check(request, workspace_id):
    """What is still wrong in the new campaign form up to step ``up_to``, so the page
    only moves on from a step that is filled in correctly. Creates nothing."""
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return JsonResponse({}, status=409)
    answer = check_steps(request, _campaign_form(request, connection))
    return JsonResponse(answer or {}, status=200 if answer else 400)


@login_required
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="60/m", block=True)
@require_GET
def interest_search(request, workspace_id):
    """The interests Meta offers for what was typed, for the new campaign's audience."""
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return JsonResponse({}, status=409)
    query = request.GET.get("q", "").strip()[:INTEREST_QUERY_MAX]
    if len(query) < INTEREST_QUERY_MIN:
        return JsonResponse({"results": []})
    try:
        results = services.search_interests(connection, query, locale=to_locale(get_language() or ""))
    except services.AdsError as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    return JsonResponse({"results": results})


@login_required
@require_permission("view_analytics")
@ratelimit(key="user", rate="30/m", method="GET", block=True)
@require_GET
def campaign_detail(request, workspace_id, campaign_id):
    """The campaign's header (one call to Meta, which also checks that the campaign
    belongs to the connected ad account; kept for a few minutes) and a placeholder
    its numbers load into (``campaign_body``)."""
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    context = {
        "workspace_id": workspace_id,
        "connection": connection,
        "can_manage": _can_manage(request),
        "period": _period(request),
        "range_choices": services.RANGE_CHOICES,
        "error": "",
    }
    try:
        context["campaign"], _row = campaign_store.kept_detail(
            connection, campaign_id, "header", lambda: services.get_campaign(connection, campaign_id)
        )
    except services.AdsError as exc:
        context["error"] = str(exc)
        return render(request, "ads/campaign_detail.html", context, status=404)
    context["rename_form"] = CampaignRenameForm(initial={"name": context["campaign"].name})
    return render(request, "ads/campaign_detail.html", context)


@login_required
@require_permission("view_analytics")
@ratelimit(key="user", rate="30/m", method="GET", block=True)
@require_GET
def campaign_body(request, workspace_id, campaign_id):
    """The campaign's numbers, where they come from and its ads: several calls to
    Meta, kept for a few minutes per period (``campaign_store.kept_detail``).

    Loaded by the campaign page after it shows. Checks the campaign against the
    connected ad account again: this is a URL of its own.
    """
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    period = _period(request)
    context = {"workspace_id": workspace_id, "connection": connection, "period": period, "error": ""}
    try:
        context.update(
            campaign_store.kept_detail(
                connection,
                campaign_id,
                f"body:{period.query}",
                lambda: services.campaign_detail(connection, campaign_id, days=period.days, end=period.end_param),
            )
        )
    except services.AdsError as exc:
        context["error"] = str(exc)
    # The Ads page asks for the campaign without its numbers, which it already shows.
    part = "details" if request.GET.get("part") == "details" else "body"
    return render(request, f"ads/partials/_campaign_{part}.html", context)


@login_required
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="30/m", method="GET", block=True)
@require_GET
def campaign_ad_sets(request, workspace_id, campaign_id):
    """The ad sets of the edit dialog, each with its budget and end form. Read from
    Meta only when the dialog opens; the campaign is checked again first."""
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    context = {"workspace_id": workspace_id, "connection": connection, "error": ""}
    try:
        campaign, _row = services.get_campaign(connection, campaign_id)
        ad_sets = services.campaign_ad_sets(connection, campaign)
    except services.AdsError as exc:
        context["error"] = str(exc)
    else:
        context["campaign"] = campaign
        context["ad_set_forms"] = [
            (ad_set, AdSetEditForm(initial={"daily_budget": ad_set.daily_budget}, prefix=ad_set.id))
            for ad_set in ad_sets
        ]
    return render(request, "ads/partials/_campaign_ad_sets.html", context)


def _back_to_campaign(workspace_id, campaign_id):
    return redirect("ads:campaign_detail", workspace_id=workspace_id, campaign_id=campaign_id)


@login_required
@no_takeover
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="20/m", block=True)
@require_POST
def campaign_status(request, workspace_id, campaign_id):
    """Activate, pause or archive. Activating is what starts spending."""
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    status = request.POST.get("status", "")
    try:
        services.set_campaign_status(connection, campaign_id, status)
        campaign_store.refresh_campaign(connection, campaign_id)
    except services.AdsError as exc:
        messages.error(request, str(exc))
    else:
        done = {
            "ACTIVE": _("Campaign activated. Meta reviews new ads before they start delivering."),
            "PAUSED": _("Campaign paused."),
            "ARCHIVED": _("Campaign archived."),
        }
        messages.success(request, done[status])
    return _back_to_campaign(workspace_id, campaign_id)


@login_required
@no_takeover
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="20/m", block=True)
@require_POST
def campaign_rename(request, workspace_id, campaign_id):
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    form = CampaignRenameForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Give the campaign a name of up to 200 characters."))
        return _back_to_campaign(workspace_id, campaign_id)
    try:
        services.update_campaign(connection, campaign_id, name=form.cleaned_data["name"])
        campaign_store.refresh_campaign(connection, campaign_id)
    except services.AdsError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, _("Campaign renamed."))
    return _back_to_campaign(workspace_id, campaign_id)


@login_required
@no_takeover
@require_permission("manage_social_accounts")
@ratelimit(key="user", rate="20/m", block=True)
@require_POST
def ad_set_edit(request, workspace_id, campaign_id, ad_set_id):
    connection, elsewhere = _ready_connection(request, workspace_id)
    if elsewhere:
        return elsewhere
    form = AdSetEditForm(request.POST, prefix=ad_set_id)
    if not form.is_valid():
        for errors in form.errors.values():
            for error in errors:
                messages.error(request, error)
        return _back_to_campaign(workspace_id, campaign_id)
    try:
        services.update_ad_set(
            connection,
            campaign_id,
            ad_set_id,
            daily_budget=form.cleaned_data.get("daily_budget"),
            end_time=form.cleaned_data.get("end_time"),
        )
    except services.AdsError as exc:
        messages.error(request, str(exc))
    else:
        campaign_store.forget_details(connection)
        messages.success(request, _("Ad set updated."))
    return _back_to_campaign(workspace_id, campaign_id)
