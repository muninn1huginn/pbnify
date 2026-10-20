from django.apps import AppConfig


class WaybackConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.wayback"

    def ready(self):
        from . import pipeline  # noqa: F401  registers pipelines
