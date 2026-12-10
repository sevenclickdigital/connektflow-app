from django.apps import AppConfig


class MediaLibraryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.media_library"
    verbose_name = "Media Library"

    def ready(self):
        from django.db.models.signals import post_migrate

        post_migrate.connect(self._register_tasks, sender=self)

    @staticmethod
    def _register_tasks(sender, **kwargs):
        from apps.common.background import register_recurring_task, unregister_recurring_task
        from apps.media_library.tasks import (
            PENDING_UPLOAD_SWEEP_INTERVAL_SECONDS,
            STALLED_TRIM_SWEEP_INTERVAL_SECONDS,
            fail_stalled_video_trims,
            sweep_pending_uploads,
        )

        # Reap expired, never-finalized presigned uploads.
        register_recurring_task(
            sweep_pending_uploads,
            repeat=PENDING_UPLOAD_SWEEP_INTERVAL_SECONDS,
            verbose_name="sweep_pending_uploads",
        )
        # Settle video trims whose media worker died or never ran.
        register_recurring_task(
            fail_stalled_video_trims,
            repeat=STALLED_TRIM_SWEEP_INTERVAL_SECONDS,
            verbose_name="fail_stalled_video_trims",
        )
        # A file in the library is the brand's content and is never deleted for
        # being unused: the logo, a link-in-bio picture and an automation's
        # audio are held by id from places no sweep can list. A database that
        # once scheduled such a sweep still has its row.
        unregister_recurring_task("run_orphaned_media_sweep")
