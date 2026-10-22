from django.apps import AppConfig


class AigenConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.aigen"
    verbose_name = "AI Generator"

    def ready(self):
        from . import services  # noqa: F401 - registers the aigen_run / aigen_regenerate pipelines
