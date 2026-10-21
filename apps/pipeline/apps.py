from django.apps import AppConfig


class PipelineConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.pipeline"

    def ready(self):
        from . import launch, move, remove  # noqa: F401  registers pipelines
