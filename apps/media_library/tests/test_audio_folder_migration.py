"""``0010`` over libraries that already have the automations' audio folder."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from apps.media_library.models import MediaAsset, MediaFolder
from apps.workspaces.models import Workspace

APP = "media_library"
BEFORE = "0009_audio_media_type"


def _migrate(target):
    MigrationExecutor(connection).migrate([(APP, target)])


@pytest.fixture
def restore_migrations():
    yield
    _migrate(MigrationExecutor(connection).loader.graph.leaf_nodes(APP)[0][1])


@pytest.mark.django_db(transaction=True)
def test_the_audio_folder_is_renamed_with_its_files_unless_the_new_name_is_taken(
    user, organization, restore_migrations
):
    _migrate(BEFORE)
    studio = Workspace.objects.create(organization=organization, name="Studio")
    taken = Workspace.objects.create(organization=organization, name="Taken")

    def folder(workspace, name, parent=None):
        return MediaFolder.objects.create(
            organization=organization, workspace=workspace, name=name, parent_folder=parent
        )

    audios = folder(studio, "Áudios de automação")
    nested = folder(studio, "Áudios de automação", parent=folder(studio, "Marca"))
    voice = MediaAsset.objects.create(
        organization=organization,
        workspace=studio,
        uploaded_by=user,
        folder=audios,
        file="media_library/voice.m4a",
        filename="voice.m4a",
        media_type="audio",
        mime_type="audio/mp4",
    )
    kept = folder(taken, "Áudios de automação")
    folder(taken, "Áudio")

    _migrate("0010_rename_audio_folder")

    audios.refresh_from_db()
    assert audios.name == "Áudio"
    assert MediaAsset.objects.get(pk=voice.pk).folder_id == audios.pk
    nested.refresh_from_db()
    assert nested.name == "Áudios de automação"
    kept.refresh_from_db()
    assert kept.name == "Áudios de automação"
    assert MediaFolder.objects.filter(workspace=taken, parent_folder__isnull=True, name="Áudio").count() == 1
