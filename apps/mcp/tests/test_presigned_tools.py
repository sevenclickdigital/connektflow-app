"""MCP tools for a file sent outside the call: request_media_upload + finalize_media_upload.

Reuses the OAuth harness from ``test_oauth_auth``. The presigned flow
monkeypatches the ``apps.media_library.storage`` seam (the four object ops +
``is_s3_backend``) so it runs without a live bucket. Test storage is local, so
without the patch the bytes go to the app's own upload address — exercised with
real files by ``TestUploadThroughTheApp``.
"""

from __future__ import annotations

import io
import json
from datetime import timedelta
from urllib.parse import urlparse

import pytest
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from apps.mcp.protocol import INVALID_PARAMS
from apps.mcp.tests.test_oauth_auth import (
    _make_user_with_workspace,
    _mint_oauth_token,
    _post,
    _rpc,
    _SecureClient,
)
from apps.media_library import storage as ml_storage
from apps.media_library import tasks as ml_tasks
from apps.media_library.models import MediaAsset, MediaFolder, PendingUpload
from apps.members.models import WorkspaceMembership

MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"

OWNER = WorkspaceMembership.WorkspaceRole.OWNER
VIEWER = WorkspaceMembership.WorkspaceRole.VIEWER


def _client(user):
    return _SecureClient(HTTP_AUTHORIZATION=f"Bearer {_mint_oauth_token(user)}")


def _call(client, name, arguments):
    return _post(client, _rpc("tools/call", {"name": name, "arguments": arguments}))


def _text(body):
    return json.loads(body["result"]["content"][0]["text"])


@pytest.fixture
def s3_seam(monkeypatch):
    """Make the presigned tools behave as if S3/R2 storage is configured."""
    monkeypatch.setattr(ml_storage, "is_s3_backend", lambda: True)
    monkeypatch.setattr(ml_storage, "supports_presigned_post", lambda: True)
    monkeypatch.setattr(
        ml_storage,
        "presign_upload",
        lambda key, *, content_type, max_bytes, expires_in: {
            "method": "POST",
            "url": "https://r2.example.com/bucket",
            "fields": {"key": key, "Content-Type": content_type},
        },
    )
    monkeypatch.setattr(ml_storage, "head_object_size", lambda key: 5_000_000)
    monkeypatch.setattr(ml_storage, "read_object_head_bytes", lambda key, n=32: MP4[:n])
    monkeypatch.setattr(ml_storage, "delete_object", lambda key: None)
    # Record (rather than run) processing enqueues so tests can assert finalize
    # actually queues the background task instead of silently stubbing it out.
    process_calls: list = []
    monkeypatch.setattr(ml_tasks, "process_media_asset", lambda *a, **k: process_calls.append(a[0] if a else None))
    monkeypatch.process_calls = process_calls
    return monkeypatch


def _request_upload(client):
    status, body = _call(
        client,
        "request_media_upload",
        {"filename": "clip.mp4", "media_type": "video", "content_type": "video/mp4"},
    )
    assert status == 200, body
    return _text(body)


@pytest.mark.django_db
class TestRequestMediaUpload:
    def test_returns_presigned_post_and_creates_pending(self, s3_seam):
        user, ws, _sa = _make_user_with_workspace("req-oauth@example.com", OWNER)
        payload = _request_upload(_client(user))

        assert payload["url"]
        assert "fields" in payload
        assert payload["method"] == "POST"
        pending = PendingUpload.objects.get(id=payload["upload_id"])
        assert pending.workspace_id == ws.id
        assert pending.finalized_at is None

    def test_a_bucket_without_presigned_post_gets_the_apps_address(self, monkeypatch):
        """R2 answers presigned POST with 501, so the bytes go through the app instead."""
        monkeypatch.setattr(ml_storage, "is_s3_backend", lambda: True)
        monkeypatch.setattr(ml_storage, "supports_presigned_post", lambda: False)
        user, _ws, _sa = _make_user_with_workspace("req-nopost@example.com", OWNER)

        _status, body = _call(_client(user), "request_media_upload", {"filename": "clip.mp4", "media_type": "video"})

        payload = _text(body)
        assert urlparse(payload["url"]).path.startswith("/api/v1/media/uploads/")
        assert payload["fields"] == {}

    def test_rejects_disallowed_content_type(self, s3_seam):
        # content_type is pinned into the POST policy and becomes the stored
        # object's Content-Type, so a non-allowlisted (e.g. renderable) type is
        # rejected up front rather than failing opaquely at the storage edge.
        user, _ws, _sa = _make_user_with_workspace("ct-oauth@example.com", OWNER)
        _status, body = _call(
            _client(user),
            "request_media_upload",
            {"filename": "x.html", "media_type": "image", "content_type": "text/html"},
        )
        assert body["error"]["code"] == INVALID_PARAMS
        assert "content_type" in body["error"]["message"]


@pytest.mark.django_db
class TestFinalizeMediaUpload:
    def test_happy_path_registers_asset_in_oauth_workspace(self, s3_seam):
        user, ws, _sa = _make_user_with_workspace("fin-oauth@example.com", OWNER)
        client = _client(user)
        upload_id = _request_upload(client)["upload_id"]

        status, body = _call(client, "finalize_media_upload", {"upload_id": upload_id})
        assert status == 200
        assert body["result"]["isError"] is False
        media = _text(body)
        assert media["media_type"] == "video"
        assert media["workspace_id"] == str(ws.id)
        assert media["processing_status"] == "pending"

        asset = MediaAsset.objects.get(id=media["id"])
        assert asset.workspace_id == ws.id
        assert asset.file.name  # points at the stored key
        # finalize must enqueue background processing exactly once for the asset.
        assert s3_seam.process_calls == [media["id"]]

    def test_cross_tenant_upload_id_is_not_found(self, s3_seam):
        user_a, _ws_a, _sa_a = _make_user_with_workspace("ten-a@example.com", OWNER)
        user_b, _ws_b, _sa_b = _make_user_with_workspace("ten-b@example.com", OWNER)
        upload_id = _request_upload(_client(user_a))["upload_id"]

        _status, body = _call(_client(user_b), "finalize_media_upload", {"upload_id": upload_id})
        assert body["error"]["code"] == INVALID_PARAMS
        assert "not found" in body["error"]["message"].lower()
        # A's pending row is untouched; no asset was created for B.
        assert not MediaAsset.objects.exists()

    def test_finalize_is_idempotent(self, s3_seam):
        user, _ws, _sa = _make_user_with_workspace("idem-oauth@example.com", OWNER)
        client = _client(user)
        upload_id = _request_upload(client)["upload_id"]

        _s1, b1 = _call(client, "finalize_media_upload", {"upload_id": upload_id})
        _s2, b2 = _call(client, "finalize_media_upload", {"upload_id": upload_id})

        assert _text(b1)["id"] == _text(b2)["id"]
        assert MediaAsset.objects.count() == 1

    def test_expired_upload_rejected(self, s3_seam):
        user, _ws, _sa = _make_user_with_workspace("exp-oauth@example.com", OWNER)
        client = _client(user)
        upload_id = _request_upload(client)["upload_id"]
        PendingUpload.objects.filter(id=upload_id).update(expires_at=timezone.now() - timedelta(seconds=1))

        _status, body = _call(client, "finalize_media_upload", {"upload_id": upload_id})
        assert body["error"]["code"] == INVALID_PARAMS
        assert "expired" in body["error"]["message"].lower()

    def test_missing_object_reports_incomplete_upload(self, s3_seam):
        user, _ws, _sa = _make_user_with_workspace("miss-oauth@example.com", OWNER)
        client = _client(user)
        upload_id = _request_upload(client)["upload_id"]
        # Simulate the agent never completing the PUT.
        s3_seam.setattr(ml_storage, "head_object_size", lambda key: None)

        _status, body = _call(client, "finalize_media_upload", {"upload_id": upload_id})
        assert body["error"]["code"] == INVALID_PARAMS
        assert "not found" in body["error"]["message"].lower()

    def test_finalize_after_asset_deleted_does_not_recreate(self, s3_seam):
        user, _ws, _sa = _make_user_with_workspace("del-oauth@example.com", OWNER)
        client = _client(user)
        upload_id = _request_upload(client)["upload_id"]
        asset_id = _text(_call(client, "finalize_media_upload", {"upload_id": upload_id})[1])["id"]
        # Asset deleted later → PendingUpload.media_asset becomes NULL (SET_NULL).
        MediaAsset.objects.filter(id=asset_id).delete()

        _status, body = _call(client, "finalize_media_upload", {"upload_id": upload_id})
        assert body["error"]["code"] == INVALID_PARAMS
        assert "no longer exists" in body["error"]["message"].lower()
        assert MediaAsset.objects.count() == 0


def _png(width=120, height=80) -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (width, height), "#c8553d").save(data, "PNG")
    return data.getvalue()


def _send(url, content, name="arte.png", **client_options):
    """What an agent does with the address it was given: a multipart POST that carries no credential."""
    client = _SecureClient(**client_options)
    return client.post(urlparse(url).path, {"file": SimpleUploadedFile(name, content)})


@pytest.fixture
def library(settings, tmp_path, monkeypatch):
    """Local storage in a folder of its own, with the processing enqueues recorded."""
    settings.MEDIA_ROOT = tmp_path
    queued: list = []
    monkeypatch.setattr(ml_tasks, "process_media_asset", lambda asset_id: queued.append(asset_id))
    return queued


@pytest.mark.django_db
class TestUploadThroughTheApp:
    """On a storage without presigned POST (the local disk), the app takes the bytes at an address of its own."""

    def test_a_file_goes_to_the_apps_address_and_lands_in_the_library_as_approved(self, library):
        user, ws, _sa = _make_user_with_workspace("app-upload@example.com", OWNER)
        folder = MediaFolder.objects.create(organization=ws.organization, workspace=ws, name="Mascote")
        client = _client(user)
        image = _png()

        _status, body = _call(
            client,
            "request_media_upload",
            {
                "filename": "mote-3d.png",
                "media_type": "image",
                "content_type": "image/png",
                "title": "Mote em 3D",
                "alt_text": "O mascote de frente",
                "tags": ["mascote"],
                "folder_id": str(folder.id),
            },
        )
        asked = _text(body)
        assert asked["method"] == "POST"
        assert not MediaAsset.objects.exists()

        sent = _send(asked["url"], image, name="outro-nome.png", enforce_csrf_checks=True)
        assert sent.status_code == 201, sent.content
        assert sent.json()["upload_id"] == asked["upload_id"]
        assert not MediaAsset.objects.exists()

        _status, body = _call(client, "finalize_media_upload", {"upload_id": asked["upload_id"]})
        media = _text(body)

        asset = MediaAsset.objects.get(id=media["id"])
        assert (asset.workspace_id, asset.folder_id, asset.uploaded_by_id) == (ws.id, folder.id, user.id)
        assert (asset.filename, asset.title, asset.alt_text, asset.tags) == (
            "mote-3d.png",
            "Mote em 3D",
            "O mascote de frente",
            ["mascote"],
        )
        assert (asset.media_type, asset.mime_type, asset.file_size) == ("image", "image/png", len(image))
        with asset.file.open("rb") as stored:
            assert stored.read() == image
        assert library == [media["id"]]

    def test_the_address_takes_one_file_and_only_with_its_own_ticket(self, library):
        user, _ws, _sa = _make_user_with_workspace("app-ticket@example.com", OWNER)
        asked = _text(_call(_client(user), "request_media_upload", {"filename": "a.png", "media_type": "image"})[1])
        key = PendingUpload.objects.get(id=asked["upload_id"]).storage_key
        forged = asked["url"].rsplit(":", 1)[0] + ":forged/"
        by_id_alone = asked["url"].rsplit("/", 2)[0] + f"/{asked['upload_id']}/"

        assert _send(forged, _png()).status_code == 404
        assert _send(by_id_alone, _png()).status_code == 404
        no_file = _SecureClient().post(urlparse(asked["url"]).path, {"other": "x"})
        assert no_file.status_code == 422
        assert _send(asked["url"], b"").status_code == 422
        assert not default_storage.exists(key)

        assert _send(asked["url"], _png()).status_code == 201
        again = _send(asked["url"], _png(10, 10))
        assert again.status_code == 409
        assert default_storage.size(key) == len(_png())

    def test_a_file_over_the_cap_or_sent_too_late_is_refused(self, library):
        user, _ws, _sa = _make_user_with_workspace("app-cap@example.com", OWNER)
        client = _client(user)
        asked = _text(_call(client, "request_media_upload", {"filename": "a.png", "media_type": "image"})[1])
        pending = PendingUpload.objects.filter(id=asked["upload_id"])
        pending.update(max_bytes=20)

        assert _send(asked["url"], _png()).status_code == 413

        pending.update(max_bytes=10_000_000, expires_at=timezone.now() - timedelta(seconds=1))
        assert _send(asked["url"], _png()).status_code == 404
        assert not default_storage.exists(pending.get().storage_key)

    def test_finalizing_before_the_file_arrives_says_to_send_it(self, library):
        user, _ws, _sa = _make_user_with_workspace("app-early@example.com", OWNER)
        client = _client(user)
        asked = _text(_call(client, "request_media_upload", {"filename": "a.png", "media_type": "image"})[1])

        _status, body = _call(client, "finalize_media_upload", {"upload_id": asked["upload_id"]})

        assert body["error"]["code"] == INVALID_PARAMS
        assert "Send the file to the url" in body["error"]["message"]
        assert not MediaAsset.objects.exists()

    def test_a_file_of_a_kind_the_library_refuses_is_removed(self, library):
        user, _ws, _sa = _make_user_with_workspace("app-kind@example.com", OWNER)
        client = _client(user)
        asked = _text(_call(client, "request_media_upload", {"filename": "a.png", "media_type": "image"})[1])
        key = PendingUpload.objects.get(id=asked["upload_id"]).storage_key
        assert _send(asked["url"], b"MZ\x90\x00 not an image at all").status_code == 201

        _status, body = _call(client, "finalize_media_upload", {"upload_id": asked["upload_id"]})

        assert body["error"]["code"] == INVALID_PARAMS
        assert not MediaAsset.objects.exists()
        assert not default_storage.exists(key)

    def test_another_brand_cannot_register_the_file(self, library):
        user_a, _ws_a, _sa_a = _make_user_with_workspace("app-a@example.com", OWNER)
        user_b, _ws_b, _sa_b = _make_user_with_workspace("app-b@example.com", OWNER)
        asked = _text(_call(_client(user_a), "request_media_upload", {"filename": "a.png", "media_type": "image"})[1])
        assert _send(asked["url"], _png()).status_code == 201

        _status, body = _call(_client(user_b), "finalize_media_upload", {"upload_id": asked["upload_id"]})

        assert body["error"]["code"] == INVALID_PARAMS
        assert not MediaAsset.objects.exists()

    def test_a_folder_of_another_brand_is_refused(self, library):
        user, _ws, _sa = _make_user_with_workspace("app-folder@example.com", OWNER)
        _other, other_ws, _sa = _make_user_with_workspace("app-folder-b@example.com", OWNER)
        theirs = MediaFolder.objects.create(organization=other_ws.organization, workspace=other_ws, name="Deles")

        _status, body = _call(
            _client(user),
            "request_media_upload",
            {"filename": "a.png", "media_type": "image", "folder_id": str(theirs.id)},
        )

        assert body["error"]["code"] == INVALID_PARAMS
        assert not PendingUpload.objects.exists()


@pytest.mark.django_db
class TestOneApprovalPerUpload:
    """The user says yes once, to the request; finalizing saves what that table showed."""

    @pytest.fixture(autouse=True)
    def _confirm_writes(self, settings):
        settings.MCP_CONFIRM_WRITES = True

    def test_the_request_waits_for_the_yes_and_finalize_asks_for_nothing(self, library):
        user, _ws, _sa = _make_user_with_workspace("yes-once@example.com", OWNER)
        client = _client(user)
        arguments = {"filename": "mote-3d.png", "media_type": "image", "title": "Mote em 3D"}

        preview = _text(_call(client, "request_media_upload", arguments)[1])
        assert (preview["status"], preview["saved"]) == ("awaiting_confirmation", False)
        assert "| filename | mote-3d.png |" in preview["preview_table"]
        assert "| title | Mote em 3D |" in preview["preview_table"]
        assert not PendingUpload.objects.exists()

        confirmed = {**arguments, "confirmation_token": preview["confirmation_token"]}
        asked = _text(_call(client, "request_media_upload", confirmed)[1])
        assert _send(asked["url"], _png()).status_code == 201

        media = _text(_call(client, "finalize_media_upload", {"upload_id": asked["upload_id"]})[1])
        assert MediaAsset.objects.get(id=media["id"]).title == "Mote em 3D"

    @pytest.mark.parametrize("why", ["no_permission", "content_type", "folder"])
    def test_a_request_that_cannot_go_through_is_refused_before_the_user_is_asked(self, why):
        role = VIEWER if why == "no_permission" else OWNER
        user, _ws, _sa = _make_user_with_workspace(f"refused-{why}@example.com", role)
        arguments = {"filename": "a.png", "media_type": "image"}
        if why == "content_type":
            arguments["content_type"] = "text/html"
        if why == "folder":
            arguments["folder_id"] = "6f1f0e0e-0000-4000-8000-000000000000"

        _status, body = _call(_client(user), "request_media_upload", arguments)

        assert body["error"]["code"] == INVALID_PARAMS
        assert not PendingUpload.objects.exists()

    def test_what_finalize_takes_and_says_shows_it_asks_for_nothing(self):
        from apps.mcp.tools import get_tool

        finalize = get_tool("finalize_media_upload").to_mcp_dict()
        request = get_tool("request_media_upload").to_mcp_dict()

        assert "confirmation_token" not in finalize["inputSchema"]["properties"]
        assert "explicit yes" not in finalize["description"]
        assert finalize["annotations"] == {"readOnlyHint": False}
        assert "confirmation_token" in request["inputSchema"]["properties"]

    def test_the_areas_guide_names_the_action_that_runs_at_once(self):
        user, _ws, _sa = _make_user_with_workspace("guide@example.com", OWNER)

        guide = _text(_call(_client(user), "media_read", {"action": "help"})[1])

        assert "Not finalize_media_upload, which completes what the user already approved" in guide["how_to_call"]


@pytest.mark.django_db
class TestPresignedEndToEnd:
    def test_upload_then_create_draft_all_over_oauth(self, s3_seam):
        # The headline case: large media uploaded over MCP (no REST shell key)
        # and attached to a draft, all on one OAuth connection → one workspace,
        # so create_post's workspace-scoped media lookup matches.
        from apps.composer.models import PostMedia

        user, _ws, sa = _make_user_with_workspace("e2e-oauth@example.com", OWNER)
        client = _client(user)

        upload_id = _request_upload(client)["upload_id"]
        _s, fbody = _call(client, "finalize_media_upload", {"upload_id": upload_id})
        asset_id = _text(fbody)["id"]

        status, body = _call(
            client,
            "create_draft",
            {"social_account_id": str(sa.id), "caption": "with video", "media_asset_ids": [asset_id]},
        )
        assert status == 200
        assert body["result"]["isError"] is False
        assert PostMedia.objects.filter(media_asset_id=asset_id).exists()


@pytest.mark.django_db
def test_tools_list_advertises_presigned_tools():
    user, _ws, _sa = _make_user_with_workspace("list-oauth@example.com", OWNER)
    _status, body = _post(_client(user), _rpc("tools/list"))
    tools = {t["name"]: t for t in body["result"]["tools"]}
    actions = tools["media_write"]["inputSchema"]["properties"]["action"]["enum"]
    assert {"request_media_upload", "finalize_media_upload"} <= set(actions)
