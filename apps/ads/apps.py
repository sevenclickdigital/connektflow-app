from django.apps import AppConfig

CAMPAIGN_SYNC_SECONDS = 3600


class AdsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.ads"
    verbose_name = "Ads"

    def ready(self):
        from django.db.models.signals import post_migrate

        post_migrate.connect(self._register_tasks, sender=self)

    @staticmethod
    def _register_tasks(sender, **kwargs):
        from apps.common.background import register_recurring_task

        from .tasks import sync_all_ads_campaigns

        register_recurring_task(
            sync_all_ads_campaigns, repeat=CAMPAIGN_SYNC_SECONDS, verbose_name="sync_all_ads_campaigns"
        )
