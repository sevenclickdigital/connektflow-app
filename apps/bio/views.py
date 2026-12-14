"""The link-in-bio editor: the screen, its preview and the saves it makes as the person types."""

from __future__ import annotations

import json

from csp.decorators import csp_replace, csp_update
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.impersonation import refuse_during_takeover
from apps.members.decorators import require_permission

from . import blocks as block_kinds
from . import services, themes
from .layouts import LAYOUTS
from .models import BioBlock

# The page is the brand's public face next to its channels, so it is edited by
# whoever manages those.
EDIT_PERMISSION = "manage_social_accounts"

# Options the editor does not offer; a page that already has one keeps it.
UNOFFERED_OPTIONS = {"photo": ("background",)}


def _page(request, workspace_id):
    workspace = request.workspace
    if workspace is None or str(workspace.id) != str(workspace_id):
        raise PermissionDenied
    return services.page_for(workspace)


def _block(page, block_id) -> BioBlock:
    return get_object_or_404(BioBlock, pk=block_id, page=page)


def _json(request) -> dict:
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise services.BioError(_("The request could not be read."))
    return payload


def _error(message, status=400):
    return JsonResponse({"error": str(message)}, status=status)


def _block_state(block: BioBlock, picture_urls: dict[str, str] | None = None) -> dict:
    """A block as the editor keeps it. ``picture_urls`` spares the lookup when the caller has the page's."""
    if picture_urls is None:
        picture_urls = services.pictures(block.page, [block])
    block_settings = {**block_kinds.default_settings(block.type), **block.settings}
    return {
        "id": str(block.id),
        "type": block.type,
        "is_enabled": block.is_enabled,
        "settings": block_settings,
        "title": services.block_title(block),
        # Where each of the block's pictures can be seen; one the gallery no longer has is left out.
        "images": {
            asset_id: picture_urls[asset_id]
            for asset_id in block_kinds.image_ids(block.type, block_settings)
            if asset_id in picture_urls
        },
    }


def _block_types() -> list[dict]:
    """The table of block kinds as the editor reads it: what to offer and which fields to draw."""
    kinds = []
    for key, spec in block_kinds.BLOCK_TYPES.items():
        fields = []
        for field in spec["fields"]:
            entry: dict = {
                name: str(field[name]) for name in ("key", "kind", "label", "placeholder", "help") if field.get(name)
            }
            entry["limit"] = field.get("limit", 0)
            entry["min"], entry["max"], entry["unit"] = field.get("min", 0), field.get("max", 0), field.get("unit", "")
            entry["when"] = dict(zip(("key", "value"), field["when"], strict=True)) if field.get("when") else None
            entry["optional"] = bool(field.get("optional"))
            entry["options"] = [{"key": option, "label": str(label)} for option, label in field.get("options", [])]
            fields.append(entry)
        kinds.append(
            {
                "key": key,
                "label": str(spec["label"]),
                "hint": str(spec["hint"]),
                "clicks": bool(spec.get("clicks")),
                "items": spec.get("items", ""),
                "fields": fields,
            }
        )
    return kinds


def _layout_choices() -> list[dict]:
    return [
        {
            "key": key,
            "label": str(layout["label"]),
            "description": str(layout["description"]),
            "blocks": [str(block_kinds.BLOCK_TYPES[block_type]["label"]) for block_type, _settings in layout["blocks"]],
        }
        for key, layout in LAYOUTS.items()
    ]


def _page_state(page) -> dict:
    return {
        "slug": page.slug,
        "is_published": page.is_published,
        "title": page.title,
        "headline": page.headline,
        "avatar_url": services.avatar_url(page),
        "has_own_avatar": bool(page.avatar_id),
        "background_url": services.background_url(page),
        "header": themes.clean_header(page.header),
        "seo": services.seo_state(page),
        "template": page.template if page.template in themes.TEMPLATES else themes.DEFAULT_TEMPLATE,
        "theme": themes.resolve(page.template, page.theme),
        "customized": bool(themes.clean_theme(page.theme)),
        "public_url": services.public_url(page),
    }


def _template_choices() -> list[dict]:
    choices = []
    for key, template in themes.TEMPLATES.items():
        style = str(themes.css_variables(themes.resolve(key, None)))
        choices.append({"key": key, "label": str(template["label"]), "style": style})
    return choices


@login_required
@require_permission(EDIT_PERMISSION)
@require_GET
def overview(request, workspace_id):
    """Where "Link in bio" opens: the page's numbers, its address and the way into the editor."""
    page = _page(request, workspace_id)
    try:
        days = int(request.GET.get("days", ""))
    except ValueError:
        days = services.STATS_DAYS
    numbers = services.overview(page, days)
    base_url = services.public_base_url()
    return render(
        request,
        "bio/overview.html",
        {
            "workspace": request.workspace,
            "page": page,
            "numbers": numbers,
            "periods": services.STATS_PERIODS,
            "has_blocks": page.blocks.exists(),
            "bio_address": {
                "page": {"slug": page.slug, "is_published": page.is_published, "public_url": services.public_url(page)},
                "save_url": reverse("bio:save", kwargs={"workspace_id": workspace_id}),
                "series": numbers["series"],
            },
            "bio_labels": {"error": _("Could not save. Try again."), "visits": _("Visits"), "clicks": _("Clicks")},
            # "segue.bio/" in front of the address field: the public base without its scheme.
            "address_prefix": base_url.split("://", 1)[-1] + "/",
        },
    )


@login_required
@require_permission(EDIT_PERMISSION)
@require_GET
def editor(request, workspace_id):
    page = _page(request, workspace_id)
    blocks = list(page.blocks.all())
    picture_urls = services.pictures(page, blocks)
    config = {
        "page": _page_state(page),
        "blocks": [_block_state(block, picture_urls) for block in blocks],
        "stats": services.stats(page),
        "templates": _template_choices(),
        "font_groups": [
            {
                "label": str(label),
                "fonts": [
                    {"key": key, "label": str(font["label"])}
                    for key, font in themes.FONTS.items()
                    if font["group"] == group
                ],
            }
            for group, label in themes.FONT_GROUPS.items()
        ],
        "surfaces": [{"key": key, "label": str(label)} for key, label in themes.SURFACES.items()],
        "radius": dict(zip(("min", "max"), themes.RADIUS_RANGE, strict=True)),
        "spacing": {name: {"min": least, "max": most} for name, (least, most, _start) in themes.SPACING.items()},
        "image_sliders": {
            name: {"min": least, "max": most} for name, (least, most, _start) in themes.IMAGE_SLIDERS.items()
        },
        "background_choices": {
            name: [
                {"key": key, "label": str(label)}
                for key, label in options.items()
                if key not in UNOFFERED_OPTIONS.get(name, ())
            ]
            for name, options in themes.BACKGROUND_CHOICES.items()
        },
        "gradient_origins": {key: css for key, (_label, css) in themes.BACKGROUND_POSITIONS.items()},
        "motion_styles": [{"key": key, "label": str(label)} for key, label in themes.MOTIONS.items()],
        "gradient_presets": [{"first": first, "second": second} for first, second in themes.GRADIENT_PRESETS],
        "header_choices": {
            name: [
                {"key": key, "label": str(label)}
                for key, label in options.items()
                if key not in UNOFFERED_OPTIONS.get(name, ())
            ]
            for name, options in themes.HEADER_CHOICES.items()
        },
        "networks": [
            {"key": key, "label": str(spec["label"]), "placeholder": str(spec["placeholder"]), "color": spec["color"]}
            for key, spec in services.NETWORKS.items()
        ],
        "block_types": _block_types(),
        "layouts": _layout_choices(),
        "limits": {
            "blocks": services.MAX_BLOCKS,
            "social_items": block_kinds.MAX_SOCIAL_ITEMS,
            "faq_items": block_kinds.MAX_FAQ_ITEMS,
            "gallery_items": block_kinds.MAX_GALLERY_ITEMS,
            "subscribe_extras": themes.MAX_SUBSCRIBE_EXTRAS,
        },
        "urls": {
            "preview": reverse("bio:preview", kwargs={"workspace_id": workspace_id}),
            "save": reverse("bio:save", kwargs={"workspace_id": workspace_id}),
            "avatar": reverse("bio:avatar", kwargs={"workspace_id": workspace_id}),
            "blocks": reverse("bio:block_add", kwargs={"workspace_id": workspace_id}),
            "order": reverse("bio:block_order", kwargs={"workspace_id": workspace_id}),
            "layout": reverse("bio:layout_apply", kwargs={"workspace_id": workspace_id}),
        },
    }
    return render(
        request,
        "bio/editor.html",
        {
            "workspace": request.workspace,
            "bio_config": config,
            # The gallery folder the picture window opens on, where what is sent there lands.
            "bio_folder": services.media_folder(request.workspace),
            "subscriber_tag": services.SUBSCRIBER_TAG,
            # Every text the editor's script shows: it holds no wording of its own.
            "bio_labels": {
                "saving": _("Saving..."),
                "saved": _("Saved"),
                "error": _("Could not save. Try again."),
                "confirm_remove": _("Remove this block from your page?"),
                "confirm_template": _("Apply this look?"),
            },
        },
    )


@login_required
@require_permission(EDIT_PERMISSION)
@require_GET
@xframe_options_sameorigin
@csp_replace(FRAME_ANCESTORS="'self'")
# The map of an address block is drawn with the page, so the preview frames it too.
@csp_update(FRAME_SRC=("https://www.google.com",))
def preview(request, workspace_id):
    """The page as the editor frames it: published or not, hidden blocks dimmed, nothing counted."""
    page = _page(request, workspace_id)
    return render(request, "bio/public.html", services.render_context(page, editor=True))


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def save(request, workspace_id):
    """Apply a partial change to the page: any of its texts, its address, its template or its theme."""
    page = _page(request, workspace_id)
    try:
        payload = _json(request)
        if "slug" in payload:
            page.slug = services.clean_slug(payload["slug"], page=page)
        if "is_published" in payload:
            # Putting a page in front of the public is the customer's own decision.
            if payload["is_published"] and not page.is_published:
                refuse_during_takeover(request)
            page.is_published = bool(payload["is_published"])
        if "title" in payload:
            page.title = str(payload["title"] or "").strip()[:80]
        if "headline" in payload:
            page.headline = str(payload["headline"] or "").strip()[:160]
        if "template" in payload:
            if payload["template"] not in themes.TEMPLATES:
                raise services.BioError(_("Unknown template."))
            # A template is a whole look: what was adjusted over the previous one goes with it.
            page.template = payload["template"]
            page.theme = {}
        if payload.get("reset_theme"):
            page.theme = {}
        if isinstance(payload.get("header"), dict):
            page.header = themes.clean_header(payload["header"], page.header)
        if isinstance(payload.get("theme"), dict):
            page.theme = services.with_theme(page, payload["theme"])
        if isinstance(payload.get("seo"), dict):
            page.seo = services.with_seo(page, payload["seo"])
    except services.BioError as error:
        return _error(error)
    try:
        with transaction.atomic():
            page.save()
    except IntegrityError:
        # Another brand took the address between the check and the save.
        return _error(_("This address is already in use. Choose another one."))
    return JsonResponse({"page": _page_state(page)})


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def avatar(request, workspace_id):
    """Show a file of the gallery as the page's picture, or remove it so the brand's logo shows again."""
    page = _page(request, workspace_id)
    asset_id = request.POST.get("asset")
    if not asset_id and request.POST.get("remove") != "1":
        return _error(_("Choose an image from the gallery."))
    try:
        services.set_avatar(page, asset_id or None)
    except services.BioError as error:
        return _error(error)
    return JsonResponse({"page": _page_state(page)})


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def block_add(request, workspace_id):
    page = _page(request, workspace_id)
    try:
        block = services.add_block(page, _json(request).get("type"))
    except services.BioError as error:
        return _error(error)
    return JsonResponse({"block": _block_state(block)})


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def block_update(request, workspace_id, block_id):
    page = _page(request, workspace_id)
    block = _block(page, block_id)
    try:
        payload = _json(request)
        services.update_block(block, patch=payload.get("settings"), is_enabled=payload.get("is_enabled"))
    except services.BioError as error:
        return _error(error)
    return JsonResponse({"block": _block_state(block)})


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def block_image(request, workspace_id, block_id):
    """Show files of the gallery in a block (``item`` names the place, or the gallery picture to replace), or remove a picture."""
    page = _page(request, workspace_id)
    block = _block(page, block_id)
    asset_ids = request.POST.getlist("asset")
    try:
        if asset_ids:
            services.set_block_images(block, asset_ids, item_id=request.POST.get("item", ""))
        elif request.POST.get("remove") == "1":
            services.remove_block_image(block, request.POST.get("item", ""))
        else:
            raise services.BioError(_("Choose an image from the gallery."))
    except services.BioError as error:
        return _error(error)
    return JsonResponse({"block": _block_state(block)})


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def block_delete(request, workspace_id, block_id):
    page = _page(request, workspace_id)
    _block(page, block_id).delete()
    return JsonResponse({"ok": True})


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def layout_apply(request, workspace_id):
    """Add a ready-made set of blocks to the end of the page, or in place of its blocks (`replace`)."""
    page = _page(request, workspace_id)
    data = _json(request)
    try:
        added = services.apply_layout(page, data.get("key"), replace=data.get("replace") is True)
    except services.BioError as error:
        return _error(error)
    return JsonResponse({"blocks": [_block_state(block) for block in added]})


@login_required
@require_permission(EDIT_PERMISSION)
@require_POST
def block_order(request, workspace_id):
    page = _page(request, workspace_id)
    try:
        services.reorder_blocks(page, _json(request).get("ids"))
    except services.BioError as error:
        return _error(error, status=409)
    return JsonResponse({"ok": True})
