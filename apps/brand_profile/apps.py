from django.apps import AppConfig


class BrandProfileConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.brand_profile"
    verbose_name = "Brand profile"

    def ready(self):
        from django.db.models.signals import post_migrate

        post_migrate.connect(self._register_tasks, sender=self)

    @staticmethod
    def _register_tasks(sender, **kwargs):
        from apps.brand_profile.tasks import REVIEW_REMINDER_INTERVAL_SECONDS, send_brand_profile_review_reminders
        from apps.common.background import register_recurring_task

        register_recurring_task(
            send_brand_profile_review_reminders,
            repeat=REVIEW_REMINDER_INTERVAL_SECONDS,
            verbose_name="send_brand_profile_review_reminders",
        )
