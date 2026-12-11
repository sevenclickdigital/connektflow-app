"""Uploads must not choose the Content-Type they are later served with.

``validate_file`` sniffs magic bytes, which settles what a file *is*. It says
nothing about what the file is *named*, and both ``django.views.static.serve``
and Caddy's ``file_server`` derive ``Content-Type`` from the stored suffix. A
PNG/HTML polyglot — real PNG header, ``<script>`` further in — uploaded as
``poc.html`` therefore passed validation and came back as ``text/html`` from the
app's own origin, which on the Caddy path carries no CSP header either.
"""

import io
import shutil
import tempfile
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.media_library.services import create_asset
from apps.media_library.validators import (
    ALL_ALLOWED_MIMES,
    CANONICAL_EXTENSION,
    TEXT_SNIFF_BYTES,
    sniff_mime,
    storage_filename,
)
from apps.organizations.models import Organization
from apps.workspaces.models import Workspace

TEMP_MEDIA_ROOT = tempfile.mkdtemp(prefix="bb-test-upload-names-")

PNG_HEADER = b"\x89PNG\r\n\x1a\n"
# Valid PNG magic, then markup. sniff_mime() only reads the header.
POLYGLOT = PNG_HEADER + b"\x00" * 8 + b"<script>alert(document.domain)</script>"


def tearDownModule():
    shutil.rmtree(TEMP_MEDIA_ROOT, ignore_errors=True)


def test_every_allowed_mime_has_a_canonical_extension():
    """A gap here would silently fall back to .bin and break the upload."""
    assert set(CANONICAL_EXTENSION) == ALL_ALLOWED_MIMES


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        ("poc.html", "poc.png"),
        ("poc.svg", "poc.png"),
        ("holiday snap.PNG", "holiday_snap.png"),
        ("archive.tar.gz", "archive.tar.png"),
        (".htaccess", "htaccess.png"),
        ("", "upload.png"),
    ],
)
def test_storage_filename_replaces_the_clients_extension(original, expected):
    prefix, _, name = storage_filename(original, "image/png").partition("-")

    assert name == expected
    assert len(prefix) == 16


def test_storage_filename_cannot_be_guessed_from_the_original_name():
    """Media is served without a session, so the address is the only lock."""
    assert storage_filename("logo.png", "image/png") != storage_filename("logo.png", "image/png")


def test_storage_filename_cannot_escape_the_upload_directory():
    assert "/" not in storage_filename("../../etc/passwd", "image/png")


@pytest.mark.django_db
@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
def test_polyglot_upload_is_stored_under_a_png_suffix():
    user = User.objects.create_user(
        email="uploader@example.com",
        password="testpass123",
        tos_accepted_at=timezone.now(),
    )
    org = Organization.objects.create(name="Test Org")
    workspace = Workspace.objects.create(organization=org, name="Test Workspace")

    asset = create_asset(
        org,
        workspace,
        SimpleUploadedFile("poc.html", POLYGLOT, content_type="image/png"),
        user,
    )

    assert Path(asset.file.name).suffix == ".png"
    assert not asset.file.name.endswith(".html")
    # The uploader's own name survives for display; only the key changed.
    assert asset.filename == "poc.html"
    assert asset.mime_type == "image/png"


MARKDOWN = "# Roteiro\n\nTexto com acentuação e <b>HTML</b> no meio.\n".encode()


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("notes.md", MARKDOWN, "text/markdown"),
        ("NOTES.Markdown", MARKDOWN, "text/markdown"),
        # Text alone is never enough: only a Markdown name lets it through.
        ("page.html", MARKDOWN, None),
        ("notes.txt", MARKDOWN, None),
        ("notes", MARKDOWN, None),
        # A Markdown name over bytes that are not text.
        ("notes.md", b"\x00\x01\x02binary", None),
        ("notes.md", b"\xff\xfe\xfa not utf-8", None),
        ("notes.md", b"   \n", None),
        # A cut multi-byte character at the sniff limit is still text.
        ("long.md", b"a" * (TEXT_SNIFF_BYTES - 1) + "ç".encode(), "text/markdown"),
    ],
)
def test_markdown_is_recognised_by_its_name_and_text_content(name, content, expected):
    assert sniff_mime(io.BytesIO(content), name) == expected


def test_text_is_not_recognised_without_a_filename():
    """The image-only fields call sniff_mime without a name; text stays out there."""
    assert sniff_mime(io.BytesIO(MARKDOWN)) is None


@pytest.mark.django_db
@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
def test_markdown_upload_is_stored_as_a_document_under_an_md_suffix():
    user = User.objects.create_user(email="md@example.com", password="testpass123", tos_accepted_at=timezone.now())
    org = Organization.objects.create(name="Test Org")
    workspace = Workspace.objects.create(organization=org, name="Test Workspace")

    asset = create_asset(org, workspace, SimpleUploadedFile("Roteiro.markdown", MARKDOWN, content_type=""), user)

    assert asset.media_type == "document"
    assert asset.mime_type == "text/markdown"
    assert Path(asset.file.name).suffix == ".md"
    assert asset.filename == "Roteiro.markdown"
