"""The brand profile page: its tabs, each card's and item's edit window, agents' suggestions and the review."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dates import WEEKDAYS
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.common.htmx import toast_response
from apps.members.decorators import require_permission, require_team_member, require_workspace_role
from apps.members.models import WorkspaceMembership

from . import services, suggestions
from .forms import CARD_FORMS, ITEM_FORMS, WholeMascotForm, field_rows
from .models import FORMATS, BrandOffer, BrandPersona, BrandProfileAsset, BrandProfileSuggestion

#: Fired after every change; the page's body listens for it and fetches itself again.
PROFILE_CHANGED = "brandProfileChanged"

#: The brand's identity is its owners' and managers' to write, as in the brand's settings.
EDIT_ROLE = "manager"


def _profile(request, workspace_id):
    workspace = request.workspace
    if workspace is None or str(workspace.id) != str(workspace_id):
        raise PermissionDenied
    return services.profile_for(workspace)


def _can_edit(request) -> bool:
    return request.workspace_membership.workspace_role in (
        WorkspaceMembership.WorkspaceRole.OWNER,
        WorkspaceMembership.WorkspaceRole.MANAGER,
    )


def _saved(title):
    return toast_response(tone="success", title=title, events={PROFILE_CHANGED: True})


def _refused(error):
    return toast_response(tone="error", title=str(error))


def _form_window(request, form, *, title, action):
    """The edit window's content: the form, with its errors when it came back from a save."""
    context = {"form": form, "rows": field_rows(form), "title": title, "action": action}
    return render(request, "brand_profile/partials/_form_window.html", context)


def _item(profile, kind, item_id):
    """One of the profile's items of ``kind``; another brand's does not exist here."""
    form_class = ITEM_FORMS.get(kind)
    if form_class is None:
        raise Http404
    return get_object_or_404(form_class._meta.model, pk=item_id, profile=profile)


def _tab_context(request, profile, tab) -> dict:
    """What only the open tab shows, so the others' lists are not read for nothing."""
    workspace = profile.workspace
    if tab == "offer":
        personas = list(profile.personas.all())
        photos = services.persona_photos(profile, personas)
        for persona in personas:
            persona.photo_url = photos.get(persona.id, "")
        return {
            "offers": list(profile.offers.all()),
            "proofs": list(profile.proofs.all()),
            "personas": personas,
            "can_add": {
                kind: ITEM_FORMS[kind]._meta.model.objects.filter(profile=profile).count() < ITEM_FORMS[kind].limit
                for kind in ("offering", "proof", "persona")
            },
        }
    if tab == "content":
        from apps.workspaces.dashboard import upcoming_dates_with_posts

        goal = workspace.monthly_post_goal
        return {
            "pillars": list(workspace.content_categories.all()),
            "formats": [FORMATS[key] for key in profile.formats if key in FORMATS],
            "weekdays": [WEEKDAYS[day] for day in profile.weekdays if day in WEEKDAYS],
            "monthly_goal": goal,
            # A month holds a little over four weeks; the weekly figure is only a guide.
            "weekly_goal": max(round(goal * 12 / 52), 1) if goal else None,
            "dates": upcoming_dates_with_posts(
                workspace, timezone.localdate(), timezone.get_current_timezone(), limit=6
            ),
            "can_manage_pillars": _can_edit(request)
            and bool(request.workspace_membership.effective_permissions.get("create_posts")),
        }
    if tab == "visual":
        images = services.profile_images(profile)
        return {
            "logo_slots": [
                {
                    "role": role,
                    "label": BrandProfileAsset.Role(role).label,
                    "image": images[role][0] if images[role] else None,
                    "dark": role in services.DARK_SLOTS,
                }
                for role in services.LOGO_SLOTS
            ],
            "logos": images["logo"],
            "visual_references": images["reference"],
            "mascot_images": images["mascot"],
            **_mascot_context(profile, images["mascot"]),
            "can_add_image": {role: len(images[role]) < limit for role, limit in services.ASSET_LIMITS.items()},
            "type_specimens": services.type_specimens(profile),
        }
    references = list(profile.reference_texts.all())
    return {
        "references": references,
        "can_add_reference": len(references) < services.MAX_REFERENCE_TEXTS,
        "min_references": services.MIN_REFERENCE_TEXTS,
        "current_focus": services.current_focus(profile),
        "focus_state": "upcoming" if profile.focus_from and profile.focus_from > timezone.localdate() else "",
        "contacts": services.contact_links(profile),
    }


@login_required
@require_team_member
@require_GET
def index(request, workspace_id):
    profile = _profile(request, workspace_id)
    tab = request.GET.get("tab")
    if tab not in services.TABS:
        tab = "essentials"
    cards = services.essentials(profile)
    can_edit = _can_edit(request)
    context = {
        "workspace": profile.workspace,
        "profile": profile,
        "tab": tab,
        "tabs": list(services.TABS.items()),
        "done": {card["key"]: card["done"] for card in cards},
        "completeness": services.completeness(cards),
        "missing": [card for card in cards if not card["done"]],
        "review": services.review_state(profile),
        "can_edit": can_edit,
        "brand_facts": services.brand_facts(profile.workspace),
        # Suggestions are for whoever can answer them.
        "pending_suggestions": suggestions.pending(profile) if can_edit else [],
        **_tab_context(request, profile, tab),
    }
    if request.htmx and request.GET.get("partial") == "body":
        return render(request, "brand_profile/partials/_body.html", context)
    if can_edit:
        # The gallery window opens on the profile's own folder, where what is sent there lands.
        context["brand_folder_id"] = str(services.media_folder(profile.workspace).id)
    return render(request, "brand_profile/index.html", context)


def _mascot_context(profile, images) -> dict:
    """The mascot as the visual tab shows it: each expression with the image it points to, when it still exists."""
    mascot = services.mascot_or_blank(profile)
    by_id = {str(image["asset_id"]): image for image in images}
    return {
        "mascot": mascot,
        "mascot_exists": not mascot._state.adding,
        "mascot_expressions": [
            {**expression, "image": by_id.get(str(expression.get("asset_id") or ""))}
            for expression in mascot.expressions
        ],
    }


@login_required
@require_workspace_role(EDIT_ROLE)
@require_http_methods(["GET", "POST"])
def card_edit(request, workspace_id, card):
    """One card's edit window, and its save."""
    form_class = CARD_FORMS.get(card)
    if form_class is None:
        raise Http404
    profile = _profile(request, workspace_id)
    form = form_class(request.POST or None, instance=services.card_instance(profile, form_class))
    if request.method == "POST" and form.is_valid():
        form.save()
        return _saved(_("Profile saved."))
    return _form_window(
        request,
        form,
        title=services.CARD_TITLES[card],
        action=reverse("brand_profile:card_edit", kwargs={"workspace_id": workspace_id, "card": card}),
    )


@login_required
@require_workspace_role(EDIT_ROLE)
@require_http_methods(["GET", "POST"])
def mascot_edit(request, workspace_id):
    """The window with the whole mascot, every section of it, and the save of them all at once.

    ``section`` in the address names the section the window opens on.
    """
    profile = _profile(request, workspace_id)
    form = WholeMascotForm(
        request.POST or None, instance=services.mascot_for(profile), focus=request.GET.get("section", "")
    )
    if request.method == "POST" and form.is_valid():
        form.save()
        return _saved(_("Profile saved."))
    return _form_window(
        request,
        form,
        title=services.CARD_TITLES["mascot"],
        action=reverse("brand_profile:mascot_edit", kwargs={"workspace_id": workspace_id}),
    )


@login_required
@require_workspace_role(EDIT_ROLE)
@require_http_methods(["GET", "POST"])
def item_edit(request, workspace_id, kind, item_id=None):
    """The window that adds an item of ``kind`` to the profile or changes one of the brand's."""
    form_class = ITEM_FORMS.get(kind)
    if form_class is None:
        raise Http404
    profile = _profile(request, workspace_id)
    item = _item(profile, kind, item_id) if item_id else None
    form = form_class(request.POST or None, instance=item, profile=profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        return _saved(_("Saved."))
    kwargs = {"workspace_id": workspace_id, "kind": kind, **({"item_id": item_id} if item_id else {})}
    return _form_window(
        request,
        form,
        title=services.ITEM_TITLES[kind],
        action=reverse(f"brand_profile:{'item_edit' if item_id else 'item_add'}", kwargs=kwargs),
    )


@login_required
@require_workspace_role(EDIT_ROLE)
@require_permission("create_posts")
@require_GET
def pillars(request, workspace_id):
    """The edit window with the brand's content categories, which the profile calls its pillars.

    They are added, changed and removed through the composer's own category
    routes; the window fetches itself again after each change.
    """
    profile = _profile(request, workspace_id)
    categories = profile.workspace.content_categories.annotate(post_count=Count("posts"))
    context = {"workspace": profile.workspace, "categories": categories}
    return render(request, "brand_profile/partials/_pillars_window.html", context)


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def item_delete(request, workspace_id, kind, item_id):
    _item(_profile(request, workspace_id), kind, item_id).delete()
    return _saved(_("Removed."))


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def offer_move(request, workspace_id, item_id, direction):
    """Move an offer one place up or down its list."""
    if direction not in ("up", "down"):
        raise Http404
    offer = get_object_or_404(BrandOffer, pk=item_id, profile=_profile(request, workspace_id))
    services.move_offer(offer, direction)
    return toast_response(tone="success", title=_("Order changed."), events={PROFILE_CHANGED: True})


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def offer_duplicate(request, workspace_id, item_id):
    offer = get_object_or_404(BrandOffer, pk=item_id, profile=_profile(request, workspace_id))
    try:
        services.duplicate_offer(offer, ITEM_FORMS["offering"].limit)
    except services.ProfileError as error:
        return _refused(error)
    return _saved(_("Offer duplicated."))


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def persona_photo(request, workspace_id, item_id):
    """Give a persona the gallery image named in ``asset``; without one, take its photo away."""
    persona = get_object_or_404(BrandPersona, pk=item_id, profile=_profile(request, workspace_id))
    try:
        services.set_persona_photo(persona, request.POST.get("asset", "").split(",")[0])
    except services.ProfileError as error:
        return _refused(error)
    return _saved(_("Saved."))


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def asset_add(request, workspace_id, role):
    """Show the gallery images named in ``asset`` (ids separated by commas) in the profile, under ``role``."""
    profile = _profile(request, workspace_id)
    try:
        services.add_assets(profile, role, request.POST.get("asset", "").split(","))
    except services.ProfileError as error:
        return _refused(error)
    return _saved(_("Saved."))


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def asset_remove(request, workspace_id, link_id):
    """Take an image out of the profile; it stays in the gallery."""
    link = get_object_or_404(BrandProfileAsset, pk=link_id, profile=_profile(request, workspace_id))
    try:
        services.remove_asset(link)
    except services.ProfileError as error:
        return _refused(error)
    return _saved(_("Removed."))


def _suggestion(request, workspace_id, suggestion_id) -> BrandProfileSuggestion:
    """A suggestion of this brand still waiting for an answer, for a section the profile has."""
    suggestion = get_object_or_404(
        BrandProfileSuggestion,
        pk=suggestion_id,
        profile=_profile(request, workspace_id),
        status=BrandProfileSuggestion.Status.PENDING,
    )
    if suggestion.section not in CARD_FORMS and suggestion.section not in ITEM_FORMS:
        raise Http404
    return suggestion


@login_required
@require_workspace_role(EDIT_ROLE)
@require_http_methods(["GET", "POST"])
def suggestion_review(request, workspace_id, suggestion_id):
    """A suggestion in its section's form, to change before accepting; the save accepts it."""
    suggestion = _suggestion(request, workspace_id, suggestion_id)
    profile = suggestion.profile
    if request.method == "POST":
        edited = suggestions.section_form(profile, suggestion.section, request.POST)
        form = suggestions.accept(suggestion, request.user, edited)
        if form.is_valid():
            return _saved(_("Suggestion accepted."))
    else:
        form = suggestions.bound_form(profile, suggestion.section, suggestion.values)
    return _form_window(
        request,
        form,
        title=suggestions.section_title(suggestion.section),
        action=reverse(
            "brand_profile:suggestion_review", kwargs={"workspace_id": workspace_id, "suggestion_id": suggestion_id}
        ),
    )


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def suggestion_accept(request, workspace_id, suggestion_id):
    """Accept a suggestion as the agent proposed it."""
    suggestion = _suggestion(request, workspace_id, suggestion_id)
    form = suggestions.accept(suggestion, request.user)
    if not form.is_valid():
        # The profile changed since it was proposed (a list filled up, say): the person fixes it in the form.
        return _refused(_("This suggestion no longer fits as it is. Open it to adjust before accepting."))
    return _saved(_("Suggestion accepted."))


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def suggestion_dismiss(request, workspace_id, suggestion_id):
    suggestions.dismiss(_suggestion(request, workspace_id, suggestion_id), request.user)
    return _saved(_("Suggestion dismissed."))


@login_required
@require_workspace_role(EDIT_ROLE)
@require_POST
def mark_reviewed(request, workspace_id):
    services.mark_reviewed(_profile(request, workspace_id))
    return _saved(_("Profile marked as reviewed."))
