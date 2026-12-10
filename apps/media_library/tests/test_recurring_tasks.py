"""What the media library keeps on the worker's schedule."""

import pytest
from background_task.models import Task
from django.apps import apps
from django.utils import timezone


@pytest.mark.django_db
def test_the_sweep_that_deleted_unused_files_leaves_the_schedule():
    """A library file is never deleted for being unused, so the row a database still has goes."""
    Task.objects.create(
        task_name="apps.media_library.tasks.run_orphaned_media_sweep",
        task_params="[[], {}]",
        task_hash="sweep",
        verbose_name="run_orphaned_media_sweep",
        run_at=timezone.now(),
        repeat=86400,
    )
    config = apps.get_app_config("media_library")

    config._register_tasks(sender=config)

    names = set(Task.objects.values_list("verbose_name", flat=True))
    assert "run_orphaned_media_sweep" not in names
    assert {"sweep_pending_uploads", "fail_stalled_video_trims"} <= names
