"""The audio step: what the gallery keeps, who may put an audio there, and how it is sent.

The converter (FFmpeg) is mocked at ``services.convert_to_m4a``, the provider
at ``providers.get_provider`` as in ``test_message_rules``.
"""

from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.automations import actions, engine
from apps.automations import flow as flow_compiler
from apps.automations.models import AutomationLog, AutomationRule
from apps.automations.tests.test_message_rules import _provider, account, make_dm, workspace  # noqa: F401
from apps.media_library.models import MediaAsset, MediaFolder
from apps.media_library.validators import sniff_audio_container
from apps.members.models import WorkspaceMembership
from apps.workspaces.models import Workspace
from providers.meta_messaging import build_send_payload

WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 60
AUDIO_URL = "https://media.example.com/media_library/2026/12/abc-welcome.m4a"


def _fake_convert(source_path, target_path):
    with open(target_path, "wb") as target:
        target.write(b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 40)
    return 12.4


@pytest.fixture
def owner_client(client, user, organization, workspace):  # noqa: F811
    from apps.members.models import OrgMembership

    OrgMembership.objects.get_or_create(
        user=user, organization=organization, defaults={"org_role": OrgMembership.OrgRole.OWNER}
    )
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.OWNER
    )
    client.force_login(user)
    return client


def _url(name, workspace):  # noqa: F811
    return reverse(f"automations:{name}", kwargs={"workspace_id": workspace.id})


def _upload(client, workspace, content=WEBM, name="voice.webm", title="Welcome"):  # noqa: F811
    with patch("apps.media_library.services.convert_to_m4a", side_effect=_fake_convert) as convert:
        response = client.post(
            _url("flow_audio_upload", workspace),
            {"file": SimpleUploadedFile(name, content, content_type="audio/webm"), "title": title},
        )
    return response, convert


# --- The gallery ----------------------------------------------------------------


@pytest.mark.django_db
def test_a_recording_is_kept_as_m4a_in_the_folder_of_the_flows(owner_client, workspace):  # noqa: F811
    response, _convert = _upload(owner_client, workspace)

    assert response.status_code == 200, response.content
    item = response.json()["item"]
    asset = MediaAsset.objects.get(pk=item["id"])
    assert asset.workspace == workspace
    assert asset.media_type == MediaAsset.MediaType.AUDIO
    assert asset.mime_type == "audio/mp4"
    assert asset.file.name.endswith(".m4a") and asset.filename == "Welcome.m4a"
    assert asset.duration == 12.4 and item["duration"] == 12
    assert asset.processing_status == MediaAsset.ProcessingStatus.COMPLETED
    assert asset.folder == MediaFolder.objects.get(workspace=workspace, parent_folder__isnull=True)
    assert item["url"].startswith("http") and item["title"] == "Welcome"

    _upload(owner_client, workspace, title="Second")
    assert MediaFolder.objects.filter(workspace=workspace).count() == 1

    listed = owner_client.get(_url("flow_audio", workspace)).json()["items"]
    assert [entry["title"] for entry in listed] == ["Second", "Welcome"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "content", [b"<html><script>alert(1)</script></html>" + b" " * 30, b"\x89PNG\r\n\x1a\n" + b"\x00" * 40, b"tiny"]
)
def test_a_file_that_is_not_audio_is_refused_before_the_converter_sees_it(owner_client, workspace, content):  # noqa: F811
    response, convert = _upload(owner_client, workspace, content=content, name="x.html")

    assert response.status_code == 400
    convert.assert_not_called()
    assert not MediaAsset.objects.exists()


@pytest.mark.django_db
def test_a_file_with_no_sound_in_it_is_refused(owner_client, workspace):  # noqa: F811
    with patch("apps.media_library.services.convert_to_m4a", side_effect=ValidationError("no audio")):
        response = owner_client.post(_url("flow_audio_upload", workspace), {"file": SimpleUploadedFile("v.webm", WEBM)})

    assert response.status_code == 400
    assert not MediaAsset.objects.exists()


def test_the_containers_a_browser_records_into_are_taken():
    from io import BytesIO

    for head in (WEBM, b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 30, b"OggS" + b"\x00" * 30, b"ID3" + b"\x00" * 30):
        assert sniff_audio_container(BytesIO(head))
    assert sniff_audio_container(BytesIO(b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 20))
    assert not sniff_audio_container(BytesIO(b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 20))
    assert not sniff_audio_container(BytesIO(b"%PDF-1.7" + b"\x00" * 30))


@pytest.mark.django_db
def test_a_viewer_may_not_put_an_audio_in_the_gallery(client, user, organization, workspace):  # noqa: F811
    from apps.members.models import OrgMembership

    OrgMembership.objects.get_or_create(
        user=user, organization=organization, defaults={"org_role": OrgMembership.OrgRole.MEMBER}
    )
    WorkspaceMembership.objects.create(
        user=user, workspace=workspace, workspace_role=WorkspaceMembership.WorkspaceRole.VIEWER
    )
    client.force_login(user)

    response, convert = _upload(client, workspace)

    assert response.status_code == 403
    convert.assert_not_called()


@pytest.mark.django_db
def test_the_audios_of_another_workspace_are_not_listed_or_written(owner_client, workspace, organization):  # noqa: F811
    other = Workspace.objects.create(name="Other WS", organization=organization)
    MediaAsset.objects.create(
        organization=organization,
        workspace=other,
        filename="theirs.m4a",
        file="media_library/2026/12/theirs.m4a",
        media_type=MediaAsset.MediaType.AUDIO,
        title="Theirs",
    )

    assert owner_client.get(_url("flow_audio", workspace)).json()["items"] == []
    response, _convert = _upload(owner_client, other)
    assert response.status_code in (403, 404)
    assert MediaAsset.objects.filter(workspace=other).count() == 1


# --- The gallery window, on the audios ------------------------------------------


def _asset(workspace, media_type, name, folder=None):  # noqa: F811
    return MediaAsset.objects.create(
        organization=workspace.organization,
        workspace=workspace,
        filename=name,
        file=f"media_library/2026/12/{name}",
        media_type=media_type,
        title=name,
        folder=folder,
        processing_status=MediaAsset.ProcessingStatus.COMPLETED,
    )


@pytest.mark.django_db
def test_the_gallery_window_opens_in_the_folder_of_the_flows_with_audios_only(owner_client, workspace, organization):  # noqa: F811
    other = Workspace.objects.create(name="Other WS", organization=organization)
    _asset(workspace, MediaAsset.MediaType.IMAGE, "photo.png")
    loose = _asset(workspace, MediaAsset.MediaType.AUDIO, "loose.m4a")
    _asset(other, MediaAsset.MediaType.AUDIO, "theirs.m4a")
    filed, _convert = _upload(owner_client, workspace)
    filed_id = filed.json()["asset_id"]
    folder = MediaFolder.objects.get(workspace=workspace)

    opened = owner_client.get(_url("flow_audio_picker", workspace))

    assert opened.status_code == 200
    assert opened.context["current_folder"] == str(folder.id) and opened.context["picker_target"] == "audio"
    assert [str(asset.id) for asset in opened.context["page"]] == [filed_id]

    everything = owner_client.get(_url("flow_audio_picker", workspace), HTTP_HX_TARGET="picker-asset-grid")
    assert {str(asset.id) for asset in everything.context["page"]} == {filed_id, str(loose.id)}


@pytest.mark.django_db
def test_opening_the_gallery_window_makes_the_folder_once(owner_client, workspace):  # noqa: F811
    owner_client.get(_url("flow_audio_picker", workspace))
    folders = MediaFolder.objects.filter(workspace=workspace).count()
    owner_client.get(_url("flow_audio_picker", workspace))

    assert MediaFolder.objects.filter(workspace=workspace, name="Áudio").count() == 1
    assert MediaFolder.objects.filter(workspace=workspace).count() == folders


@pytest.mark.django_db
def test_an_audio_handed_over_by_the_gallery_is_read_by_its_id(owner_client, workspace, organization):  # noqa: F811
    other = Workspace.objects.create(name="Other WS", organization=organization)
    mine = _asset(workspace, MediaAsset.MediaType.AUDIO, "mine.m4a")
    _asset(workspace, MediaAsset.MediaType.AUDIO, "second.m4a")
    theirs = _asset(other, MediaAsset.MediaType.AUDIO, "theirs.m4a")
    image = _asset(workspace, MediaAsset.MediaType.IMAGE, "photo.png")

    def read(value):
        return owner_client.get(_url("flow_audio", workspace), {"id": value}).json()["items"]

    assert [item["id"] for item in read(str(mine.id))] == [str(mine.id)]
    assert read(str(theirs.id)) == [] and read(str(image.id)) == [] and read("not-an-id") == []


@pytest.mark.django_db
def test_an_audio_sent_in_the_gallery_window_goes_to_the_folder_open_there(owner_client, workspace, organization):  # noqa: F811
    other = Workspace.objects.create(name="Other WS", organization=organization)
    chosen = MediaFolder.objects.create(organization=organization, workspace=workspace, name="Campaign")
    foreign = MediaFolder.objects.create(organization=organization, workspace=other, name="Theirs")

    def send(folder_id):
        with patch("apps.media_library.services.convert_to_m4a", side_effect=_fake_convert):
            response = owner_client.post(
                _url("flow_audio_upload", workspace),
                {"file": SimpleUploadedFile("voice.webm", WEBM, content_type="audio/webm"), "folder_id": folder_id},
            )
        assert response.status_code == 200, response.content
        assert response.json()["media_type"] == "audio"
        return MediaAsset.objects.get(pk=response.json()["asset_id"]).folder

    assert send(str(chosen.id)) == chosen
    own = send(str(foreign.id))
    assert own.workspace == workspace and own not in (chosen, foreign)
    assert send("not-an-id") == own


# --- The step in a flow ---------------------------------------------------------


def _graph(*, trigger="trigger_message", audio_url=AUDIO_URL):
    return {
        "nodes": [
            {"id": "trigger", "type": trigger, "x": 0, "y": 0, "data": {"keywords": [], "match_mode": "contains"}},
            {
                "id": "voice",
                "type": "send_audio",
                "x": 0,
                "y": 200,
                "data": {"audio_url": audio_url, "audio_name": "W"},
            },
        ],
        "edges": [{"from": "trigger", "to": "voice"}],
    }


def test_the_payload_of_an_audio_carries_the_audio_alone():
    payload = build_send_payload(
        "person-1", "ignored", buttons=[{"type": "url", "title": "x", "url": "https://x.io"}], audio_url=AUDIO_URL
    )

    assert payload["message"] == {"attachment": {"type": "audio", "payload": {"url": AUDIO_URL}}}
    assert payload["recipient"] == {"id": "person-1"}


def test_a_flow_with_only_an_audio_may_be_switched_on_and_an_empty_one_is_said():
    compiled = flow_compiler.compile_graph(_graph(), public_replies=False)
    assert compiled.can_act and compiled.warnings == []

    empty = flow_compiler.compile_graph(_graph(audio_url=""), public_replies=False)
    assert not empty.can_act and empty.warnings


@pytest.mark.django_db
def test_a_message_flow_sends_the_audio_to_who_wrote(account):  # noqa: F811
    graph = _graph()
    compiled = flow_compiler.compile_graph(graph, public_replies=False)
    AutomationRule.objects.create(
        workspace=account.workspace,
        social_account=account,
        name="Voice",
        trigger_type=AutomationRule.TriggerType.MESSAGE,
        is_active=True,
        once_per_sender_per_post=False,
        public_reply_enabled=False,
        private_reply_enabled=compiled.private_reply_enabled,
        private_reply_texts=compiled.private_reply_texts,
        graph=graph,
    )
    message = make_dm(account, "hello")

    with _provider() as sent:
        actions.run_for_message(str(message.id))

    assert len(sent) == 1
    assert sent[0]["extra"]["audio_url"] == AUDIO_URL and sent[0]["extra"]["sender_id"] == "person-1"
    assert sent[0]["text"] == ""
    assert AutomationLog.objects.get().outcome == AutomationLog.Outcome.SENT


def test_an_audio_cannot_open_the_conversation_with_who_commented():
    """The private reply to a comment takes no attachment: the step stops and says why."""
    from types import SimpleNamespace

    run = SimpleNamespace(pk="run-1", recipient_id="", comment_id="c-1", social_account=None)
    context = {"details": []}
    node = _graph()["nodes"][1]

    with patch("providers.get_provider") as provider:
        assert engine._send_node(node, run, context) is False

    provider.assert_not_called()
    assert context["details"] == [engine.AUDIO_FIRST_DETAIL]
