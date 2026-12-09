from django.db import migrations

# The folder the automations file their audios in, by the site's language: old name -> new name.
RENAMES = {
    "Áudios de automação": "Áudio",
    "Automation audios": "Audio",
}


def rename_audio_folders(apps, schema_editor):
    """Give the audios' folder its new name, unless the workspace already has a top-level folder called that."""
    MediaFolder = apps.get_model("media_library", "MediaFolder")
    for old, new in RENAMES.items():
        taken = MediaFolder.objects.filter(parent_folder__isnull=True, name=new).values("workspace_id")
        renamed = set()
        for folder in (
            MediaFolder.objects.filter(parent_folder__isnull=True, name=old, workspace__isnull=False)
            .exclude(workspace_id__in=taken)
            .order_by("created_at")
        ):
            # Top-level names are not unique in the database, so a workspace may hold two: the first one is renamed.
            if folder.workspace_id in renamed:
                continue
            renamed.add(folder.workspace_id)
            folder.name = new
            folder.save(update_fields=["name"])


class Migration(migrations.Migration):
    dependencies = [
        ("media_library", "0009_audio_media_type"),
    ]

    operations = [
        migrations.RunPython(rename_audio_folders, migrations.RunPython.noop),
    ]
