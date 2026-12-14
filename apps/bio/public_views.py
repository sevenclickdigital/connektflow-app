"""The public side of a link-in-bio page. No session, no tenant context: only the address."""

import uuid

from csp.decorators import csp_update
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from apps.accounts.impersonation import client_ip
from apps.billing.services import is_workspace_locked

from . import services, themes
from .blocks import default_settings
from .models import BioBlock, BioEvent, BioPage


def _published_page(slug: str) -> BioPage:
    """The page at ``slug`` when visitors may see it, else 404.

    Unpublished, of an archived brand or of one whose subscription lapsed all
    answer the same way, so an address tells nothing about a brand's state.
    """
    page = (
        BioPage.objects.select_related("workspace")
        .filter(slug=slug.lower(), is_published=True, workspace__is_archived=False)
        .first()
    )
    if page is None or is_workspace_locked(page.workspace):
        raise Http404
    return page


def _visitor(group, request):
    return client_ip(request) or "unknown"


# The players a music block opens and the map of an address block, beside the video host the app already allows.
PLAYER_FRAMES = ("https://open.spotify.com", "https://widget.deezer.com", "https://www.google.com")
# What Google asks a page to allow for Analytics without its advertising features: where the tag
# is fetched from and where it sends what it measured (images from any https host are already allowed).
ANALYTICS_SCRIPTS = ("https://www.googletagmanager.com",)
ANALYTICS_CALLS = ("https://www.googletagmanager.com", "https://*.google-analytics.com", "https://*.google.com")


@require_GET
def page(request, slug):
    bio_page = _published_page(slug)
    services.record_event(request, bio_page, BioEvent.Type.VIEW)
    context = services.render_context(bio_page, base_path=request.path.rstrip("/"))
    sources = {"FRAME_SRC": PLAYER_FRAMES}
    if context["subscribe_form"]:
        # The "Subscribe" window posts to another tool's form. Chrome and Safari hold the redirect
        # that answers a form to this rule too, and a tool sends the visitor on to an address of
        # the brand's choosing, so naming the form's host would not be enough.
        sources["FORM_ACTION"] = ("https:",)
    if context["analytics_id"]:
        sources["SCRIPT_SRC"] = ANALYTICS_SCRIPTS
        sources["CONNECT_SRC"] = ANALYTICS_CALLS
    return csp_update(**sources)(render)(request, "bio/public.html", context)


@csrf_exempt
@ratelimit(key=_visitor, rate="120/m", block=True)
@require_POST
def click(request, slug):
    """Count a click. The block comes from the page itself; what it is called never from the visitor."""
    bio_page = _published_page(slug)
    block = BioBlock.objects.filter(page=bio_page, pk=_uuid_or_none(request.POST.get("block")), is_enabled=True).first()
    if block is not None:
        target = block.type
        if block.type == BioBlock.Type.SOCIAL:
            network = request.POST.get("network", "")
            target = f"social:{network}" if network in services.NETWORKS else "social"
        services.record_event(request, bio_page, BioEvent.Type.CLICK, block=block, target=target)
    return HttpResponse(status=204)


@ratelimit(key=_visitor, rate="30/m", block=True)
@require_GET
def post(request, slug, platform_post_id):
    """Open one of the brand's posts on its network, from the "latest posts" block."""
    bio_page = _published_page(slug)
    link = services.post_destination(bio_page, platform_post_id)
    # Nothing to open (the post is gone, or its network gave no link): back to the page.
    return redirect(link or request.path.rsplit("/post/", 1)[0])


# No session to protect: the visitor is anonymous and the page may be on a host
# with no cookie of ours. The limits and the hidden field are what hold spam back.
@csrf_exempt
@ratelimit(key=_visitor, rate="5/m", block=True)
@ratelimit(key=_visitor, rate="30/d", block=True)
@require_POST
def contact(request, slug):
    """Receive a contact form of the page and make its sender a contact of the brand."""
    bio_page = _published_page(slug)
    block = BioBlock.objects.filter(
        page=bio_page, pk=_uuid_or_none(request.POST.get("block")), type=BioBlock.Type.FORM, is_enabled=True
    ).first()
    if block is None:
        raise Http404
    ask = {**default_settings(block.type), **block.settings}["ask"]
    return _receive_contact(request, bio_page, ask=ask, tags=[services.FORM_CONTACT_TAG])


@csrf_exempt
@ratelimit(key=_visitor, rate="5/m", block=True)
@ratelimit(key=_visitor, rate="30/d", block=True)
@require_POST
def subscribe(request, slug):
    """Receive the "Subscribe" window of a page that offers it: name and e-mail become a contact of the brand.

    A page whose window posts to another tool's form receives nothing here.
    """
    bio_page = _published_page(slug)
    header = themes.clean_header(bio_page.header)
    if not header["subscribe"] or themes.outside_form(header):
        raise Http404
    return _receive_contact(request, bio_page, ask="email", tags=[services.FORM_CONTACT_TAG, services.SUBSCRIBER_TAG])


def _receive_contact(request, bio_page, *, ask, tags):
    # A field people never see: only a script fills it, and it is told all went well.
    if request.POST.get("website"):
        return JsonResponse({"ok": True})
    try:
        services.submit_contact(bio_page, request.POST, ask=ask, tags=tags)
    except services.BioError as error:
        return JsonResponse({"error": str(error)}, status=400)
    return JsonResponse({"ok": True})


def _uuid_or_none(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def not_found(request, exception=None):
    """The link-in-bio host's 404: nothing of the app's chrome, which does not exist there."""
    return render(request, "bio/not_found.html", status=404)
