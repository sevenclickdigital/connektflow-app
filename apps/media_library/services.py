"""Business logic for media library operations."""

import contextlib
import io
import logging
import math
import os
import subprocess
import tempfile
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import connection
from django.db.models import Q, Sum
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, override, pgettext_lazy

from .models import MediaAsset, MediaAssetVersion, MediaFolder
from .validators import validate_file

logger = logging.getLogger(__name__)

# Where a stock photo came from and who to credit; a copy made from it keeps them.
STOCK_CREDIT_FIELDS = ("source", "source_url", "attribution", "author_name", "author_url")


class ProtectedAssetError(Exception):
    """Raised when trying to delete an asset referenced by scheduled posts."""

    def __init__(self, referencing_posts=None):
        self.referencing_posts = referencing_posts or []
        super().__init__("Asset is referenced by scheduled posts.")


def check_folder_depth(parent_folder):
    """Validate that adding a child to parent_folder won't exceed 3 levels."""
    if parent_folder is None:
        return 0
    depth = 1
    current = parent_folder
    while current.parent_folder_id:
        depth += 1
        current = current.parent_folder
        if depth >= 3:
            raise ValidationError("Folders cannot be nested more than 3 levels deep.")
    return depth


def create_folder(organization, workspace, name, parent_folder=None):
    """Create a new media folder.

    Sibling names are checked here because the database constraint cannot do
    it at the top level: ``unique_folder_name_per_parent`` includes
    ``parent_folder``, and PostgreSQL never treats two NULL parents as equal.
    """
    if parent_folder:
        check_folder_depth(parent_folder)
    if MediaFolder.objects.filter(workspace=workspace, parent_folder=parent_folder, name=name).exists():
        raise ValidationError(_("A folder with this name already exists here."))
    folder = MediaFolder(
        organization=organization,
        workspace=workspace,
        parent_folder=parent_folder,
        name=name,
    )
    folder.full_clean()
    folder.save()
    return folder


# The folders the app files its own media in, by the part of the app that uses each.
# They sit at the top level and are named in the site's language.
SYSTEM_FOLDERS = {
    "posts": pgettext_lazy("media folder", "Posts"),
    "tasks": gettext_lazy("Tasks"),
    "brand": gettext_lazy("Brand"),
    "audio": pgettext_lazy("media folder", "Audio"),
    "bio": gettext_lazy("Link in bio"),
}


def _system_folder_names() -> dict[str, str]:
    """Each system folder's name, written in the site's language so every member finds the same folder."""
    with override(settings.LANGUAGE_CODE):
        return {key: str(name) for key, name in SYSTEM_FOLDERS.items()}


def system_folder(workspace, key):
    """The workspace's folder for one part of the app (a key of ``SYSTEM_FOLDERS``), created when it is missing.

    Looked up by name, so a folder the team renamed is not found again and a
    new one is made.
    """
    name = _system_folder_names()[key]
    folder = (
        MediaFolder.objects.filter(workspace=workspace, parent_folder__isnull=True, name=name)
        .order_by("created_at")
        .first()
    )
    if folder is None:
        folder = MediaFolder.objects.create(organization=workspace.organization, workspace=workspace, name=name)
    return folder


def ensure_system_folders(workspace):
    """Create the system folders the workspace does not have yet, so the library always lists them."""
    names = _system_folder_names().values()
    existing = set(
        MediaFolder.objects.filter(workspace=workspace, parent_folder__isnull=True, name__in=names).values_list(
            "name", flat=True
        )
    )
    MediaFolder.objects.bulk_create(
        MediaFolder(organization=workspace.organization, workspace=workspace, name=name)
        for name in names
        if name not in existing
    )


def create_asset(
    organization,
    workspace,
    uploaded_file,
    uploaded_by,
    folder=None,
    *,
    alt_text: str = "",
    title: str = "",
    tags: list[str] | None = None,
):
    """Create a new media asset from an uploaded file.

    The stored mime_type is taken from a magic-byte sniff, NOT from the
    client-supplied Content-Type header — defends against attackers uploading
    e.g. an SVG/HTML payload labelled as image/jpeg, which on local-storage
    deployments would be served back with the spoofed type and execute script
    in the viewer's browser.

    The *stored filename* gets the same treatment, because the sniff alone does
    not close that hole: a file whose first bytes are a valid PNG header sails
    through validation, and if it is still named "poc.html" on disk then both
    django.views.static.serve and Caddy's file_server will hand it back as
    text/html. ``filename`` keeps the uploader's name for display; the key on
    disk gets the extension the bytes justify.

    Enforces BOTH storage caps before persisting — the org-level one and the
    workspace's billed quota. Raises ``StorageQuotaExceededError`` (org,
    mapped to HTTP 413 by the API layer) or ``WorkspaceStorageExceededError``
    (workspace) when the upload would push usage over a cap.
    """
    from .quotas import enforce_upload_quotas
    from .validators import (  # local import to avoid validator import cycle on the test path
        sniff_mime,
        storage_filename,
    )

    file_type, errors = validate_file(uploaded_file)
    if errors:
        raise ValidationError(errors)

    enforce_upload_quotas(organization, workspace, getattr(uploaded_file, "size", 0) or 0)

    sniffed_mime = sniff_mime(uploaded_file) or ""

    display_name = uploaded_file.name
    uploaded_file.name = storage_filename(display_name, sniffed_mime)

    asset = MediaAsset(
        organization=organization,
        workspace=workspace,
        folder=folder,
        filename=display_name,
        file=uploaded_file,
        media_type=file_type,
        mime_type=sniffed_mime,
        file_size=uploaded_file.size,
        uploaded_by=uploaded_by,
        processing_status=MediaAsset.ProcessingStatus.PENDING,
        alt_text=alt_text or "",
        title=title or "",
        tags=list(tags) if tags else [],
    )
    asset.save()
    return asset


#: The longest audio kept. A message people listen to, not a recording of a meeting.
MAX_AUDIO_SECONDS = 10 * 60
#: How long the converter may take on one file.
AUDIO_CONVERSION_TIMEOUT = 60


def convert_to_m4a(source_path, target_path) -> float:
    """Write the sound of ``source_path`` to ``target_path`` as AAC in MP4. Returns its seconds.

    Any picture in the file is dropped. Raises ``ValidationError`` when the
    file holds no sound that can be read, or runs longer than
    ``MAX_AUDIO_SECONDS``.
    """
    unreadable = ValidationError(_("This file has no audio that can be read."))
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(source_path),
                "-vn",
                "-map",
                "0:a:0",
                "-t",
                str(MAX_AUDIO_SECONDS + 1),
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-ar",
                "44100",
                "-movflags",
                "+faststart",
                str(target_path),
            ],
            capture_output=True,
            timeout=AUDIO_CONVERSION_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("Audio conversion did not finish: %s", type(exc).__name__)
        raise unreadable from exc
    if result.returncode != 0 or not os.path.exists(target_path) or not os.path.getsize(target_path):
        raise unreadable
    seconds = float(extract_video_metadata(target_path).get("duration_seconds") or 0)
    if seconds <= 0:
        raise unreadable
    if seconds > MAX_AUDIO_SECONDS:
        raise ValidationError(_("The audio is longer than %(minutes)d minutes.") % {"minutes": MAX_AUDIO_SECONDS // 60})
    return seconds


def create_audio_asset(organization, workspace, uploaded_file, uploaded_by, folder=None, *, title: str = ""):
    """Create an audio asset from a recording or an audio file, converted to M4A.

    Audio does not come in through ``create_asset``: what a browser records is
    a WebM or an MP4, which the first bytes cannot tell from a video, and the
    messaging APIs take neither as recorded. So the file is only checked to be
    a container that may hold sound, and the converter decides the rest; what
    is stored is always our own M4A, never the bytes that were sent.

    Enforces the same storage caps as ``create_asset`` and raises the same
    errors. The asset is ready when this returns.
    """
    from .quotas import enforce_upload_quotas
    from .validators import (
        AUDIO_EXTENSION,
        AUDIO_MIME,
        MAX_AUDIO_UPLOAD_BYTES,
        sniff_audio_container,
        storage_filename,
    )

    size = getattr(uploaded_file, "size", 0) or 0
    if size > MAX_AUDIO_UPLOAD_BYTES:
        raise ValidationError(
            _("The audio is larger than %(size)d MB.") % {"size": MAX_AUDIO_UPLOAD_BYTES // (1024 * 1024)}
        )
    if not sniff_audio_container(uploaded_file):
        raise ValidationError(_("This file has no audio that can be read."))
    enforce_upload_quotas(organization, workspace, size)

    with tempfile.TemporaryDirectory() as workdir:
        source_path = os.path.join(workdir, "source")
        target_path = os.path.join(workdir, f"audio.{AUDIO_EXTENSION}")
        with open(source_path, "wb") as source:
            for chunk in uploaded_file.chunks():
                source.write(chunk)
        seconds = convert_to_m4a(source_path, target_path)
        with open(target_path, "rb") as converted:
            content = ContentFile(converted.read())

    stem = (title or os.path.splitext(uploaded_file.name or "")[0] or "audio").strip()[:200]
    display_name = f"{stem}.{AUDIO_EXTENSION}"
    asset = MediaAsset(
        organization=organization,
        workspace=workspace,
        folder=folder,
        filename=display_name,
        media_type=MediaAsset.MediaType.AUDIO,
        mime_type=AUDIO_MIME,
        file_size=content.size,
        duration=seconds,
        uploaded_by=uploaded_by,
        title=stem,
        source="upload",
        processing_status=MediaAsset.ProcessingStatus.COMPLETED,
    )
    asset.file.save(storage_filename(display_name, AUDIO_MIME, extension=AUDIO_EXTENSION), content, save=False)
    asset.save()
    return asset


def create_pending_upload(
    *,
    organization,
    workspace,
    created_by,
    declared_filename: str,
    content_type: str,
    requested_media_type: str,
):
    """Choose a server key, presign a direct upload, and persist a PendingUpload.

    Backs the MCP ``request_media_upload`` tool: the agent uploads bytes straight
    to object storage with the returned presigned POST, then calls
    ``finalize_media_upload``. ``max_bytes`` is derived from the requested
    media_type purely to cap the edge POST — it is NOT trusted for the final
    asset, whose real size/type ``inspect_uploaded_object`` re-derives from the
    stored bytes at finalize.

    Returns ``(pending_upload, presigned_dict)``.
    """
    from datetime import timedelta

    from django.utils import timezone

    from .models import PendingUpload
    from .storage import generate_storage_key, presign_upload
    from .validators import MAX_FILE_SIZES

    max_bytes = int(MAX_FILE_SIZES.get(requested_media_type, MAX_FILE_SIZES["image"]))
    storage_key = generate_storage_key(declared_filename)
    expires_in = int(getattr(settings, "MEDIA_LIBRARY_PRESIGN_EXPIRE", 900))
    presigned = presign_upload(
        storage_key,
        content_type=content_type or "application/octet-stream",
        max_bytes=max_bytes,
        expires_in=expires_in,
    )
    pending = PendingUpload.objects.create(
        organization=organization,
        workspace=workspace,
        created_by=created_by,
        storage_key=storage_key,
        declared_content_type=content_type or "",
        declared_filename=declared_filename,
        max_bytes=max_bytes,
        expires_at=timezone.now() + timedelta(seconds=expires_in),
    )
    return pending, presigned


class _HeadProbe:
    """File-like over head bytes plus a ``size`` attribute.

    Lets ``validate_file`` — which sniffs via ``read``/``seek`` and size-checks via
    ``.size`` — validate an object whose real size came from a storage HEAD rather
    than a local upload, so the presigned path reuses the exact allowlist + per-type
    size policy as the REST/base64 uploads instead of duplicating it.
    """

    def __init__(self, head: bytes, size: int):
        self._buf = io.BytesIO(head)
        self.size = size

    def read(self, n=-1):
        return self._buf.read(n)

    def seek(self, *args):
        return self._buf.seek(*args)


def inspect_uploaded_object(pending) -> dict:
    """Validate an out-of-band-uploaded object SERVER-SIDE; return its metadata.

    The validation chokepoint for presigned uploads, mirroring ``create_asset``'s
    guarantees for bytes the server never received directly: it re-derives the
    size (HEAD) and the MIME (range-GET + magic-byte sniff) from the stored
    object — never trusting the agent's declared values — runs the same
    ``validate_file`` allowlist + per-type size policy the REST/base64 uploads
    use, and enforces both storage quotas (org and workspace). On any
    validation/quota failure the orphaned object is deleted (best-effort, so the
    cleanup error can't mask the real reason) before re-raising.

    Does NO database writes and acquires no lock, so the caller runs it OUTSIDE
    the finalize transaction — keeping the per-row lock off the remote round-trips.
    Returns ``{"size": int, "media_type": str, "mime": str}``.
    """
    import contextlib

    from apps.billing.storage_usage import WorkspaceStorageExceededError

    from .quotas import StorageQuotaExceededError, enforce_upload_quotas
    from .storage import delete_object, head_object_size, read_object_head_bytes
    from .validators import sniff_mime

    key = pending.storage_key
    size = head_object_size(key)
    if not size:
        # None → object missing (upload never completed); 0 → empty/incomplete.
        # Guarding 0 here also avoids a 416 InvalidRange on the range-GET below.
        raise FileNotFoundError("Uploaded object not found or empty; the upload may not have completed.")

    try:
        head = read_object_head_bytes(key, 32)
        # Reuse the shared validate_file chokepoint (allowlist + per-type cap) so
        # the presigned path can't drift from REST/base64 uploads. ``.size`` is the
        # real HEAD-derived size, so the cap is enforced on the actual object.
        file_type, errors = validate_file(_HeadProbe(head, size))
        if errors:
            raise ValidationError(errors)
        mime = sniff_mime(io.BytesIO(head)) or ""
        enforce_upload_quotas(pending.organization, pending.workspace, size)
    except (ValidationError, StorageQuotaExceededError, WorkspaceStorageExceededError):
        with contextlib.suppress(Exception):
            delete_object(key)
        raise

    return {"size": size, "media_type": file_type, "mime": mime}


def register_uploaded_asset(
    *, pending, inspected, uploaded_by, folder=None, alt_text: str = "", title: str = "", tags=None
):
    """Create a ``MediaAsset`` for an already-stored object from validated metadata.

    ``inspected`` is the dict returned by :func:`inspect_uploaded_object`. This
    does only DB work (no remote I/O), so the caller can wrap it in a short row
    lock. The asset points at the existing key WITHOUT re-uploading: assigning a
    *string* to the FileField leaves it committed, so ``save()`` writes only the
    path column — ``storage.save()`` (a re-upload of bytes) is never called.
    """
    asset = MediaAsset(
        organization=pending.organization,
        workspace=pending.workspace,
        folder=folder,
        filename=pending.declared_filename,
        media_type=inspected["media_type"],
        mime_type=inspected["mime"],
        file_size=inspected["size"],
        uploaded_by=uploaded_by,
        processing_status=MediaAsset.ProcessingStatus.PENDING,
        alt_text=alt_text or "",
        title=title or "",
        tags=list(tags) if tags else [],
    )
    asset.file = pending.storage_key
    asset.save()
    return asset


def create_version(asset, file, change_description, created_by):
    """Create a new version of an asset."""
    latest = asset.versions.order_by("-version_number").first()
    next_version = (latest.version_number + 1) if latest else 1

    version = MediaAssetVersion(
        media_asset=asset,
        version_number=next_version,
        file=file,
        change_description=change_description,
        file_size=file.size if hasattr(file, "size") else 0,
        created_by=created_by,
    )
    version.save()

    asset.current_version = version
    asset.save(update_fields=["current_version", "updated_at"])
    return version


def restore_version(asset, version, restored_by):
    """Restore a previous version by creating a new version from its file."""
    new_version = create_version(
        asset=asset,
        file=version.file,
        change_description=f"Restored from version {version.version_number}",
        created_by=restored_by,
    )
    # Update asset's main file and metadata to match restored version
    asset.file = version.file
    asset.thumbnail = version.thumbnail
    asset.file_size = version.file_size
    asset.width = version.width
    asset.height = version.height
    asset.duration = version.duration or 0
    asset.save(
        update_fields=[
            "file",
            "thumbnail",
            "file_size",
            "width",
            "height",
            "duration",
            "updated_at",
        ]
    )
    return new_version


def delete_asset(asset):
    """Delete a media asset, checking for post references first."""
    # Check for post references (placeholder for when posts app exists)
    # When the composer/posts app is built, this will query:
    # PostMedia.objects.filter(media_asset=asset, post__status="scheduled")
    referencing_posts = _check_post_references(asset)
    if referencing_posts:
        raise ProtectedAssetError(referencing_posts)

    # Delete the file and thumbnail from storage
    if asset.file:
        asset.file.delete(save=False)
    if asset.thumbnail:
        asset.thumbnail.delete(save=False)

    # Delete version files
    for version in asset.versions.all():
        if version.file:
            version.file.delete(save=False)
        if version.thumbnail:
            version.thumbnail.delete(save=False)

    asset.delete()


# Names per background task: bounded work per run, and a failed batch is
# retried on its own.
STORED_FILE_REMOVAL_BATCH = 500


def _stored_file_columns():
    """Every column that names a file under a public media prefix and belongs to a tenant."""
    from apps.workspaces.models import Workspace

    return (
        (MediaAsset, "file"),
        (MediaAsset, "thumbnail"),
        (MediaAssetVersion, "file"),
        (MediaAssetVersion, "thumbnail"),
        (Workspace, "icon"),
    )


def tenant_stored_files(workspace_ids, *, organization_id=None) -> list[str]:
    """Storage names of the files the given workspaces (and organization) own.

    Deleting a workspace or an organization cascades over the rows and leaves
    the files, and nothing can find a file once its row is gone — so the caller
    collects the names with this before deleting and hands them to
    ``schedule_stored_file_removal``.
    """
    from apps.workspaces.models import Workspace

    owned = Q(workspace_id__in=workspace_ids)
    if organization_id is not None:
        owned |= Q(organization_id=organization_id)
    assets = MediaAsset.objects.filter(owned)

    names: set[str] = set()
    for row in assets.values_list("file", "thumbnail").iterator():
        names.update(row)
    for row in MediaAssetVersion.objects.filter(media_asset__in=assets).values_list("file", "thumbnail").iterator():
        names.update(row)
    names.update(Workspace.objects.filter(id__in=workspace_ids).values_list("icon", flat=True))
    names.discard("")
    return sorted(names)


def schedule_stored_file_removal(names) -> None:
    """Queue the removal of ``names`` from storage on the worker.

    Call it inside the transaction that deletes the rows: the task rows commit
    or roll back with the deletion, so files are never removed for a tenant
    that is still there.
    """
    from .tasks import remove_stored_files

    names = list(names)
    for start in range(0, len(names), STORED_FILE_REMOVAL_BATCH):
        remove_stored_files(names[start : start + STORED_FILE_REMOVAL_BATCH])


def delete_stored_files(names) -> dict:
    """Delete ``names`` from storage, skipping any a row still points at.

    A version shares its file with the asset until it is edited, so a name can
    outlive one of its rows. A storage failure is logged and counted, and the
    rest of the list is still attempted.

    Returns ``{"deleted", "kept", "errors"}``.
    """
    from .storage import delete_object

    wanted = set(names)
    still_used: set[str] = set()
    for model, field in _stored_file_columns():
        still_used.update(model.objects.filter(**{f"{field}__in": wanted}).values_list(field, flat=True))

    result = {"deleted": 0, "kept": len(wanted & still_used), "errors": 0}
    for name in sorted(wanted - still_used):
        try:
            delete_object(name)
            result["deleted"] += 1
        except Exception:
            result["errors"] += 1
            logger.exception("Could not delete stored file %s of a deleted tenant", name)
    return result


def _check_post_references(asset):
    """Check if an asset is referenced by any scheduled or publishing posts.

    Returns a list of post descriptions if referenced, empty list otherwise.
    """
    from apps.composer.models import PostMedia

    # Status now lives on PlatformPost — a Post is "in flight" if any of its
    # children are scheduled or publishing.
    scheduled_refs = (
        PostMedia.objects.filter(
            media_asset=asset,
            post__platform_posts__status__in=("scheduled", "publishing"),
        )
        .select_related("post")
        .distinct()
    )
    return [{"id": str(ref.post_id), "caption": (ref.post.caption or "")[:80]} for ref in scheduled_refs]


class ImageTooLargeError(Exception):
    """An image would cost more memory to decode than we are willing to spend."""


@contextlib.contextmanager
def open_image(file_path_or_file, *, draft_size=None, enforce_limit=True):
    """Open an image, bound its decode cost, and close it afterwards.

    Every Pillow entry point in this module goes through here, because on a
    512 MB dyno the decode — not the file — is what kills the process. A 20 MB
    upload (``MEDIA_LIBRARY_MAX_IMAGE_SIZE``) says nothing about pixel count,
    and Pillow's own bomb check only *warns* between 1x and 2x its
    ``MAX_IMAGE_PIXELS``, so its default leaves a window that decodes to over
    500 MB.

    ``Image.open`` reads the header only, so both the draft and the guard run
    before a single pixel is decoded.

    ``draft_size`` is the size the caller ultimately wants, and asks the JPEG
    decoder to downscale during the read (DCT scaling at 1/2, 1/4, 1/8). An
    8000x6000 JPEG then decodes at roughly 1000x750, and the guard sees that
    reduced size — the honest measure of what the file costs us. We draft to
    twice the requested size, which is what ``Image.thumbnail`` does with its
    default ``reducing_gap=2.0``, so the later resample has the same source
    data to work with and output quality is unchanged. (``thumbnail`` calls
    ``draft`` itself; the second call is a documented no-op, guarded by
    ``if self.decoderconfig: return None``.)

    ``draft`` is defined on JpegImageFile only and documented as a no-op
    elsewhere, so PNG/WebP/GIF fall through to a full-size check — which is
    right, because those genuinely do decode full-size.

    ``enforce_limit=False`` opens without the ceiling, for callers that only
    read header attributes. ``Image.open`` decodes nothing, so reading
    ``img.size`` off a 500-megapixel file is free — refusing to answer would
    just mean storing 0x0 for an image whose dimensions we are holding.

    Raises ``ImageTooLargeError`` rather than returning None: the caller has to
    tell "this file is too big" from "Pillow could not read this", and the
    media asset needs a real reason to show the user.
    """
    from PIL import Image

    max_pixels = getattr(settings, "MEDIA_LIBRARY_MAX_IMAGE_PIXELS", 30_000_000)
    # Deliberately NOT assigning Image.MAX_IMAGE_PIXELS from that number.
    # Pillow evaluates its own ceiling inside Image.open(), before draft() has
    # had a chance to reduce anything, so pinning it here would reject large
    # JPEGs on their header dimensions — exactly the files draft() makes cheap.
    # Pillow's default stays as the outer backstop; the check below is the
    # operative limit, and it runs on the drafted size.

    if hasattr(file_path_or_file, "seek"):
        file_path_or_file.seek(0)

    try:
        opened = Image.open(file_path_or_file)
    except Image.DecompressionBombError as exc:
        # Pillow's own backstop fired first (above 2x MAX_IMAGE_PIXELS). Speak
        # with one voice so callers only have to handle our exception.
        raise ImageTooLargeError(str(exc)) from exc

    with opened as img:
        if draft_size is not None:
            img.draft("RGB", (draft_size[0] * 2, draft_size[1] * 2))
        pixels = img.width * img.height
        if enforce_limit and pixels > max_pixels:
            raise ImageTooLargeError(
                f"Image is {img.width}x{img.height} ({pixels / 1_000_000:.1f} megapixels); "
                f"the limit is {max_pixels / 1_000_000:g} megapixels."
            )
        yield img


def extract_image_metadata(file_path_or_file):
    """Extract dimensions from an image file using Pillow.

    Deliberately exempt from the pixel ceiling, and not drafted. Reading
    ``img.size`` decodes nothing, so there is no memory to save by refusing —
    and refusing would be actively wrong, since the width and height we would
    withhold are the very numbers the guard just read to make its decision.
    Enforcing here stored 0x0 on assets whose thumbnails generated fine, because
    the thumbnail path drafts the image down and this one does not, so the two
    judged the same file against different pixel counts.
    """
    try:
        with open_image(file_path_or_file, enforce_limit=False) as img:
            width, height = img.size
        return {"width": width, "height": height}
    except Exception:
        logger.exception("Failed to extract image metadata")
        return {}


#: What shows behind a transparent image in its thumbnail (a JPEG, so the colour is
#: part of the file): the ``--neutral-400`` token, a middle tone on which a white logo
#: and a black one both read. The library's cards wear the same tone under an image
#: shown without a thumbnail.
THUMBNAIL_MATTE = (203, 213, 225)

#: The image types whose files can be transparent.
TRANSPARENT_MIME_TYPES = ("image/png", "image/webp", "image/gif")


def rebuild_transparent_thumbnails() -> tuple[int, int]:
    """Make again the thumbnail of every image that may be transparent, over ``THUMBNAIL_MATTE``.

    For the thumbnails made over another colour. Each is written back under the
    name it had, since a version of the asset may point at the same file.
    Returns how many were rebuilt and how many could not be.
    """
    done = failed = 0
    assets = MediaAsset.objects.filter(mime_type__in=TRANSPARENT_MIME_TYPES).exclude(thumbnail="").exclude(file="")
    for asset in assets.iterator(chunk_size=200):
        try:
            thumbnail = generate_image_thumbnail(asset.file)
        except ImageTooLargeError:
            thumbnail = None
        if thumbnail is None:
            failed += 1
            logger.warning("Thumbnail of media asset %s could not be rebuilt", asset.id)
            continue
        storage, name = asset.thumbnail.storage, asset.thumbnail.name
        try:
            storage.delete(name)
            saved = storage.save(name, thumbnail)
        except Exception:
            # One file the storage refuses must not stop the others; it is counted and named.
            failed += 1
            logger.exception("Thumbnail of media asset %s could not be stored again", asset.id)
            continue
        if saved != name:
            MediaAsset.objects.filter(pk=asset.pk).update(thumbnail=saved)
        done += 1
    return done, failed


def generate_image_thumbnail(file_path_or_file):
    """Generate a thumbnail from an image file using Pillow.

    Order matters here, and it used to be wrong. Flattening alpha or converting
    a colour space BEFORE the resize does that work at full resolution — a
    white background allocated at the source's size, then pasted onto, all to
    produce a 400x400 JPEG. Shrinking first makes both operations free.
    Measured on a 6000x4000 RGBA PNG: peak RSS +196 MB before, +104 MB after.

    It also keeps ``thumbnail()``'s own internal ``draft()`` call effective.
    Converting first replaces the JpegImageFile with a plain Image, and the DCT
    downscale is lost with it — which is what made CMYK JPEGs so expensive.
    """
    try:
        from PIL import Image

        thumb_size = getattr(settings, "MEDIA_LIBRARY_THUMBNAIL_SIZE", (400, 400))

        with open_image(file_path_or_file, draft_size=thumb_size) as src:
            # Palette images resample badly — Pillow forces NEAREST on mode "P"
            # — so promote to RGBA first. That is the one conversion worth
            # doing at full size, and it is 4 bytes/px against the 8 the old
            # order cost.
            img = src.convert("RGBA") if src.mode == "P" else src

            img.thumbnail(thumb_size, Image.LANCZOS)

            # Now at thumbnail size, so flattening and converting are free.
            if img.mode in ("RGBA", "LA"):
                background = Image.new("RGB", img.size, THUMBNAIL_MATTE)
                background.paste(img, mask=img.split()[-1])
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")

            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=85)
            return ContentFile(buffer.getvalue(), name="thumbnail.jpg")
    except ImageTooLargeError:
        # Propagates on purpose, unlike every other failure here. "Too large" is
        # determinate and worth telling the user about, so the caller can fail
        # the asset; returning None would mark it COMPLETED with no thumbnail,
        # no dimensions and nothing on screen to explain either.
        raise
    except Exception:
        logger.exception("Failed to generate image thumbnail")
        return None


def extract_video_metadata(file_path):
    """Extract video metadata using ffprobe."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            return {}

        import json

        data = json.loads(result.stdout)
        metadata = {}

        # Extract duration from format
        if "format" in data and "duration" in data["format"]:
            metadata["duration_seconds"] = float(data["format"]["duration"])

        # Extract dimensions from video stream
        for stream in data.get("streams", []):
            if stream.get("codec_type") == "video":
                metadata["width"] = stream.get("width")
                metadata["height"] = stream.get("height")
                break

        return metadata
    except Exception:
        logger.exception("Failed to extract video metadata")
        return {}


def generate_video_thumbnail(file_path):
    """Generate a thumbnail from a video file using ffmpeg."""
    fd = None
    thumb_path = None
    try:
        fd, thumb_path = tempfile.mkstemp(suffix=".jpg", prefix="connektflow_thumb_")
        # Close the fd immediately - ffmpeg will write to the path directly
        os.close(fd)
        fd = None

        result = subprocess.run(
            [
                "ffmpeg",
                "-i",
                str(file_path),
                "-ss",
                "00:00:01",
                "-vframes",
                "1",
                "-vf",
                "scale=400:-1",
                "-y",
                thumb_path,
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode == 0:
            with open(thumb_path, "rb") as f:
                return ContentFile(f.read(), name="thumbnail.jpg")
        return None
    except Exception:
        logger.exception("Failed to generate video thumbnail")
        return None
    finally:
        # Clean up temp file
        if thumb_path:
            import contextlib

            with contextlib.suppress(OSError):
                os.unlink(thumb_path)


def extract_video_frames(source, timestamps, *, width=160, timeout=None):
    """Extract one JPEG per timestamp from a video using ffmpeg input-seeking.

    ``source`` is a local path or an http(s) URL (ffmpeg seeks remote inputs
    via byte-range requests, so this stays cheap even for object storage).
    Putting ``-ss`` before ``-i`` makes ffmpeg jump to the nearest keyframe
    without decoding the whole file. Returns a list aligned with
    ``timestamps``; entries are JPEG ``bytes`` or ``None`` on failure.
    """
    import contextlib

    per_frame_timeout = timeout or getattr(settings, "MEDIA_LIBRARY_FFMPEG_TIMEOUT", 300)
    frames = []
    for t in timestamps:
        fd, out_path = tempfile.mkstemp(suffix=".jpg", prefix="connektflow_frame_")
        os.close(fd)
        try:
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-ss",
                    f"{max(0.0, float(t)):.3f}",
                    "-i",
                    str(source),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale={int(width)}:-1",
                    "-q:v",
                    "5",
                    "-y",
                    out_path,
                ],
                capture_output=True,
                timeout=per_frame_timeout,
            )
            if result.returncode == 0 and os.path.getsize(out_path) > 0:
                with open(out_path, "rb") as f:
                    frames.append(f.read())
            else:
                frames.append(None)
        except Exception:
            logger.exception("Failed to extract video frame at %ss", t)
            frames.append(None)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(out_path)
    return frames


def apply_image_edits(file_path_or_file, operations):
    """Apply image edits (crop, resize, rotate, flip) using Pillow.

    operations: dict with optional keys:
        crop: {x, y, width, height} in pixels
        rotate: degrees (90, 180, 270)
        flip: "horizontal" or "vertical"
        resize: {width, height} in pixels
    """
    from PIL import Image

    # No draft here: crop and rotate operate on the original pixels, so this
    # path genuinely needs full resolution and the guard's full-size check is
    # the right one. ``ImageTooLargeError`` propagates to the caller, which
    # fails the version rather than taking the dyno down with it.
    with open_image(file_path_or_file) as src:
        # Crop first when we have one — every later step then works on a
        # smaller buffer.
        crop = operations.get("crop")
        if crop:
            left = int(crop["x"])
            top = int(crop["y"])
            right = left + int(crop["width"])
            bottom = top + int(crop["height"])
            img = src.crop((left, top, right, bottom))
        else:
            img = src

        # Apply rotation
        rotate = operations.get("rotate")
        if rotate:
            img = img.rotate(-int(rotate), expand=True)

        # Apply flip
        flip = operations.get("flip")
        if flip == "horizontal":
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
        elif flip == "vertical":
            img = img.transpose(Image.FLIP_TOP_BOTTOM)

        # Apply resize
        resize = operations.get("resize")
        if resize:
            img = img.resize((int(resize["width"]), int(resize["height"])), Image.LANCZOS)

        # Save to buffer. Inside the ``with`` on purpose: when ``operations`` is
        # empty, ``img`` IS the opened image, and leaving the block closes its
        # file pointer before it has ever been loaded.
        if img.mode in ("RGBA", "LA", "P"):
            format_str = "PNG"
            ext = "png"
        else:
            if img.mode != "RGB":
                img = img.convert("RGB")
            format_str = "JPEG"
            ext = "jpg"

        buffer = io.BytesIO()
        img.save(buffer, format=format_str, quality=90)
        return ContentFile(buffer.getvalue(), name=f"edited.{ext}"), img.size


def crop_into_new_asset(asset, *, workspace, x, y, width, height, uploaded_by, derived_from=None):
    """A new image asset holding ``asset`` cropped to the given pixel box (``edited_copy``).

    ``derived_from`` records the attachment the copy stands in for in a post
    format (defaults to ``asset``); see ``MediaAsset.derived_from``.

    Raises ``ValueError`` for a box outside the image and ``ImageTooLargeError``
    for an image too large to edit; quota errors propagate from ``create_asset``.
    """
    with open_image(asset.file) as src:
        image_width, image_height = src.size
    if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > image_width or y + height > image_height:
        raise ValueError("Crop box outside the image.")

    return edited_copy(
        asset,
        {"crop": {"x": x, "y": y, "width": width, "height": height}},
        organization=workspace.organization,
        workspace=workspace,
        uploaded_by=uploaded_by,
        derived_from=derived_from or asset,
    )


def edited_copy(asset, operations, *, organization, workspace, uploaded_by, derived_from=None):
    """A new version of ``asset`` with ``operations`` applied (``apply_image_edits``).

    The source is never changed: posts that use it keep publishing what they
    showed, and every edit stays available as its own version. The copy points
    at the group's original (``MediaAsset.original``), lands in ``workspace``
    (``None`` for the organization's shared library) in the source's folder
    when the source lives there, keeps its alt text, title, tags and
    stock-photo credit, and goes through ``create_asset``, so it is sniffed and
    counted against the storage quotas like any upload.

    Raises ``ImageTooLargeError`` for an image too large to edit; quota errors
    propagate from ``create_asset``.
    """
    edited, (new_width, new_height) = apply_image_edits(asset.file, operations)
    stem = os.path.splitext(asset.filename or "image")[0]
    edited.name = f"{stem}-{new_width}x{new_height}{os.path.splitext(edited.name)[1]}"

    copy = create_asset(
        organization,
        workspace,
        edited,
        uploaded_by,
        folder=asset.folder if asset.workspace_id == (workspace.id if workspace else None) else None,
        alt_text=asset.alt_text,
        title=asset.title,
        tags=asset.tags,
    )
    copy.width = new_width
    copy.height = new_height
    copy.derived_from = derived_from
    copy.original_id = asset.original_id_or_self
    # A copy of a stock photo still owes its photographer the credit.
    for field in STOCK_CREDIT_FIELDS:
        setattr(copy, field, getattr(asset, field))
    copy.save(update_fields=["width", "height", "derived_from", "original", *STOCK_CREDIT_FIELDS])

    # Like every other upload: thumbnail, metadata, and the pending status
    # cleared. Left pending, the library polls the card forever.
    from .tasks import process_media_asset

    process_media_asset(str(copy.id))
    return copy


def trim_video(input_path, output_path, start_seconds, end_seconds, *, crf=23, fit_for_phone=False, on_progress=None):
    """Write ``start_seconds``..``end_seconds`` of a video to ``output_path`` as H.264/AAC MP4.

    Re-encoded rather than stream-copied: a copy can only cut on a keyframe, so
    a 60 s cut could come out at 61 s and still be refused as a Story. ``-ss``
    before ``-i`` seeks fast and, with a re-encode, frame-accurately. 8-bit
    4:2:0 is what Instagram and YouTube take (a phone's HDR video is 10-bit);
    the rotation is applied to the pixels, and audio is kept when there is any.
    ``crf`` trades size for quality (higher is smaller).

    ``fit_for_phone`` also brings the picture down to at most 1080 px on its
    short side and 30 frames a second, which is all a Story or a Short shows:
    a 4K or 60 fps phone video otherwise stays over a size limit however it is
    compressed, and takes several times as long to encode. Off for a library
    trim, which keeps the resolution it was given. Encoding uses
    ``MEDIA_LIBRARY_FFMPEG_THREADS`` threads.

    ``on_progress(fraction)`` is called as ffmpeg reports how much of the
    stretch it has written (``-progress``), from 0 to 1. Raises
    ``RuntimeError`` when ffmpeg fails and ``subprocess.TimeoutExpired`` past
    ``MEDIA_LIBRARY_FFMPEG_TIMEOUT``.
    """
    import time

    timeout = getattr(settings, "MEDIA_LIBRARY_FFMPEG_TIMEOUT", 300)
    length = float(end_seconds) - float(start_seconds)
    command = [
        "ffmpeg",
        "-y",
        "-nostats",
        "-loglevel",
        "error",
        "-progress",
        "pipe:1",
        "-ss",
        f"{float(start_seconds):.3f}",
        "-i",
        str(input_path),
        "-t",
        f"{length:.3f}",
        "-map",
        "0:v:0",
        "-map",
        "0:a?",
        *(PHONE_FIT_ARGS if fit_for_phone else ()),
        "-threads",
        str(getattr(settings, "MEDIA_LIBRARY_FFMPEG_THREADS", 2)),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        str(int(crf)),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    deadline = time.monotonic() + timeout
    # stderr goes to a file: only errors are logged there, but a pipe nobody
    # reads while stdout is being consumed could still fill and stall ffmpeg.
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, text=True)
        try:
            for line in process.stdout:
                if time.monotonic() > deadline:
                    raise subprocess.TimeoutExpired(command, timeout)
                key, _sep, value = line.strip().partition("=")
                if on_progress and key == "out_time_us" and value.isdigit() and length > 0:
                    on_progress(min(1.0, int(value) / 1_000_000 / length))
            process.wait(timeout=max(1.0, deadline - time.monotonic()))
        except BaseException:
            process.kill()
            process.wait()
            raise
        if process.returncode != 0:
            errors.seek(0)
            raise RuntimeError(f"FFmpeg trim failed: {errors.read()[-2000:].decode(errors='replace')}")


# ``trim_video(fit_for_phone=True)``: the short side at most 1080 px (the even
# size closest to the aspect, by -2), at most 30 frames a second.
PHONE_FIT_ARGS = (
    "-vf",
    "scale=w='if(lte(iw,ih),min(iw,1080),-2)':h='if(lte(iw,ih),-2,min(ih,1080))'",
    "-fpsmax",
    "30",
)


# The shortest stretch the trimmer cuts, in seconds.
MIN_TRIM_SECONDS = 1.0


class VideoTrimError(Exception):
    """A trim that can't be made; ``code`` is stored in ``MediaAsset.processing_error``."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def processing_error_message(code):
    """The sentence shown for a ``MediaAsset.processing_error`` code."""
    messages = {
        "trim_range": _("The stretch chosen is outside the video. Choose it again."),
        "trim_too_large": _(
            "Even compressed, the video is still larger than this destination takes. "
            "Choose a shorter stretch, or publish it in another format."
        ),
        "trim_quota": _("Storage quota exceeded. Free up space or upgrade your plan."),
        "trim_timeout": _("The video took too long to trim. Try a shorter stretch, or try again later."),
        "trim_source": _("The original video could not be read. Upload it again and try once more."),
        "trim_stalled": _("The video processing stopped before it finished. Try again."),
    }
    return messages.get(code) or _("The video could not be trimmed. Try again.")


def validate_trim_range(start, end, *, duration, max_seconds=None):
    """``(start, end)`` as floats, or raise ``ValueError`` with the sentence to show.

    ``duration`` is the video's length as measured (0 when unknown, which only
    skips the check against it: the trim task checks the real length again).
    ``max_seconds`` is the longest stretch the destination takes, or None.
    """
    try:
        start, end = float(start), float(end)
    except (TypeError, ValueError):
        raise ValueError(_("Choose the stretch of the video to keep.")) from None
    if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end <= start:
        raise ValueError(_("Choose the stretch of the video to keep."))
    if duration and end > duration + 0.05:
        raise ValueError(_("The stretch chosen is outside the video. Choose it again."))
    if end - start < MIN_TRIM_SECONDS:
        raise ValueError(_("Keep at least one second of the video."))
    if max_seconds and end - start > max_seconds + 0.05:
        raise ValueError(
            _("Keep at most %(limit)d seconds: that is the longest this destination takes.") % {"limit": max_seconds}
        )
    return start, end


def start_video_trim(
    asset,
    *,
    organization,
    workspace,
    start,
    end,
    uploaded_by,
    max_seconds=None,
    max_bytes=None,
    fit_for_phone=False,
    platform_post_ids=(),
):
    """A new video asset that will hold ``start``..``end`` of ``asset``, trimmed in the background.

    Like ``crop_into_new_asset``, the source is never touched: other posts may
    use it, and the full video stays in the library. The copy is created at
    once, empty and ``processing``, in ``workspace`` (None for the shared
    library) and the source's folder when it lives there, and
    ``tasks.trim_video_copy`` fills it. Once it is ready, the
    ``platform_post_ids`` rows publish it in place of the source
    (``composer.services.set_format_crop``); until then they keep the source.

    ``max_seconds`` / ``max_bytes`` are what the destination takes, checked
    here against the stored length and again by the task on the real file.
    ``fit_for_phone`` is passed on to ``trim_video`` (a post format's copy).
    Raises ``ValueError`` with the sentence to show for an invalid stretch.
    """
    from .tasks import trim_video_copy

    if asset.media_type != MediaAsset.MediaType.VIDEO or not asset.file:
        raise ValueError(_("Only videos can be trimmed."))
    start, end = validate_trim_range(start, end, duration=asset.duration, max_seconds=max_seconds)

    stem = os.path.splitext(asset.filename or "video")[0]
    copy = MediaAsset.objects.create(
        organization=organization,
        workspace=workspace,
        folder=asset.folder if asset.workspace_id == (workspace.id if workspace else None) else None,
        filename=f"{stem}-{int(start)}-{math.ceil(end)}s.mp4",
        media_type=MediaAsset.MediaType.VIDEO,
        mime_type="video/mp4",
        uploaded_by=uploaded_by,
        processing_status=MediaAsset.ProcessingStatus.PROCESSING,
        alt_text=asset.alt_text,
        title=asset.title,
        tags=list(asset.tags or []),
        derived_from=asset,
        original_id=asset.original_id_or_self,
    )
    trim_video_copy(
        str(copy.id),
        start,
        end,
        max_seconds=max_seconds,
        max_bytes=max_bytes,
        fit_for_phone=fit_for_phone,
        platform_post_ids=[str(i) for i in platform_post_ids],
    )
    return copy


# Minimum asset age (days) the orphaned-media sweep considers — the single source
# shared by the management command's default and the recurring background task.
ORPHANED_MEDIA_MIN_AGE_DAYS = 14


def sweep_orphaned_media(
    *, min_age_days=ORPHANED_MEDIA_MIN_AGE_DAYS, batch_size=100, dry_run=False, log=None, should_continue=None
):
    """Detect and delete media assets not referenced by any post, idea, task art, or template.

    Orphans are ``MediaAsset`` rows older than ``min_age_days`` that no foreign
    key or JSON field points at. Shared by the ``cleanup_orphaned_media``
    management command and the recurring background task so the two never drift.

    Args:
        min_age_days: only consider assets older than this (default 14).
        batch_size: delete in batches of this many.
        dry_run: when True, report candidates without deleting.
        log: optional ``callable(str)`` for progress lines (defaults to the
            module logger at debug level).
        should_continue: optional ``callable() -> bool``; deletion stops early
            when it returns False (lets the command honor SIGINT/SIGTERM).

    Returns a dict: ``{orphaned, deleted, skipped, errors, bytes}``.
    """
    emit = log or (lambda msg: logger.debug("%s", msg))
    keep_going = should_continue or (lambda: True)

    cutoff = timezone.now() - timedelta(days=min_age_days)
    emit(f"Scanning assets older than {min_age_days} days (cutoff: {cutoff:%Y-%m-%d %H:%M})")

    referenced = _fk_referenced_asset_ids() | _json_referenced_asset_ids()
    emit(f"Referenced assets: {len(referenced)}")

    orphaned_qs = MediaAsset.objects.filter(created_at__lt=cutoff).exclude(id__in=referenced)
    orphaned_ids = list(orphaned_qs.values_list("id", flat=True))
    total = len(orphaned_ids)
    total_bytes = orphaned_qs.aggregate(total=Sum("file_size"))["total"] or 0

    result = {"orphaned": total, "deleted": 0, "skipped": 0, "errors": 0, "bytes": total_bytes}

    if total == 0:
        emit("No orphaned assets found.")
        return result

    emit(f"Orphaned candidates: {total} (~{total_bytes / (1024 * 1024):.1f} MB)")

    if dry_run:
        for asset in MediaAsset.objects.filter(id__in=orphaned_ids[:50]):
            emit(
                f"  Would delete: {asset.id} ({asset.filename}, {asset.media_type}, "
                f"{asset.file_size / (1024 * 1024):.1f} MB, created {asset.created_at:%Y-%m-%d})"
            )
        if total > 50:
            emit(f"  ... and {total - 50} more")
        return result

    for i in range(0, total, batch_size):
        if not keep_going():
            emit("Interrupted, stopping...")
            break
        for asset in MediaAsset.objects.filter(id__in=orphaned_ids[i : i + batch_size]):
            if not keep_going():
                break
            try:
                asset_info = f"{asset.id} ({asset.filename})"
                delete_asset(asset)
                result["deleted"] += 1
                emit(f"Deleted: {asset_info}")
            except ProtectedAssetError:
                result["skipped"] += 1
                emit(f"Skipped (protected): {asset.id}")
            except Exception as exc:
                result["errors"] += 1
                emit(f"Error deleting {asset.id}: {exc}")

    emit(
        f"Complete: {result['deleted']} deleted, {result['skipped']} skipped, "
        f"{result['errors']} errors (of {total} orphaned)"
    )
    return result


def _fk_referenced_asset_ids():
    """Collect all asset IDs referenced via foreign keys."""
    from apps.composer.models import Idea, IdeaMedia, PostMedia
    from apps.tasks.models import Task, TaskChecklistItem

    referenced = set()
    referenced.update(PostMedia.objects.values_list("media_asset_id", flat=True))
    referenced.update(IdeaMedia.objects.values_list("media_asset_id", flat=True))
    referenced.update(Idea.objects.filter(media_asset__isnull=False).values_list("media_asset_id", flat=True))
    # Arts delivered on a task's checklist, which may not be in any post yet.
    referenced.update(
        TaskChecklistItem.objects.filter(media_asset__isnull=False).values_list("media_asset_id", flat=True)
    )
    # Reference images picked for an art request's briefing.
    referenced.update(Task.references.through.objects.values_list("mediaasset_id", flat=True))
    return referenced


def _json_referenced_asset_ids():
    """Collect all asset IDs embedded in JSON fields."""
    if connection.vendor == "postgresql":
        return _json_referenced_asset_ids_postgres()
    return _json_referenced_asset_ids_python()


def _json_referenced_asset_ids_postgres():
    """Extract asset IDs from JSON fields using PostgreSQL jsonb functions."""
    referenced = set()

    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT DISTINCT platform_extra->>'thumbnail_asset_id'
            FROM composer_platform_post
            WHERE platform_extra IS NOT NULL
              AND platform_extra->>'thumbnail_asset_id' IS NOT NULL
        """)
        for (val,) in cursor.fetchall():
            referenced.add(_to_uuid(val))

        cursor.execute("""
            SELECT DISTINCT platform_extra->>'cover_image_asset_id'
            FROM composer_platform_post
            WHERE platform_extra IS NOT NULL
              AND platform_extra->>'cover_image_asset_id' IS NOT NULL
        """)
        for (val,) in cursor.fetchall():
            referenced.add(_to_uuid(val))

        cursor.execute("""
            SELECT DISTINCT elem::text
            FROM composer_platform_post,
                 jsonb_array_elements_text(platform_specific_media) AS elem
            WHERE platform_specific_media IS NOT NULL
              AND jsonb_typeof(platform_specific_media) = 'array'
        """)
        for (val,) in cursor.fetchall():
            referenced.add(_to_uuid(val))

        cursor.execute("""
            SELECT DISTINCT elem::text
            FROM composer_post_template,
                 jsonb_array_elements_text(template_data->'media_asset_ids') AS elem
            WHERE template_data IS NOT NULL
              AND template_data ? 'media_asset_ids'
              AND jsonb_typeof(template_data->'media_asset_ids') = 'array'
        """)
        for (val,) in cursor.fetchall():
            referenced.add(_to_uuid(val))

    referenced.discard(None)
    return referenced


def _json_referenced_asset_ids_python():
    """Extract asset IDs from JSON fields by iterating in Python (SQLite fallback)."""
    from apps.composer.models import PlatformPost, PostTemplate

    referenced = set()

    for pp in PlatformPost.objects.exclude(platform_extra=None).only("platform_extra"):
        extra = pp.platform_extra or {}
        if extra.get("thumbnail_asset_id"):
            referenced.add(_to_uuid(extra["thumbnail_asset_id"]))
        if extra.get("cover_image_asset_id"):
            referenced.add(_to_uuid(extra["cover_image_asset_id"]))

    for pp in PlatformPost.objects.exclude(platform_specific_media=None).only("platform_specific_media"):
        if isinstance(pp.platform_specific_media, list):
            for val in pp.platform_specific_media:
                referenced.add(_to_uuid(val))

    for tmpl in PostTemplate.objects.exclude(template_data=None).only("template_data"):
        data = tmpl.template_data or {}
        for val in data.get("media_asset_ids", []):
            referenced.add(_to_uuid(val))

    referenced.discard(None)
    return referenced


def _to_uuid(val):
    """Safely convert a string to UUID, returning None on failure."""
    if not val:
        return None
    try:
        return uuid.UUID(str(val))
    except (ValueError, AttributeError):
        return None
