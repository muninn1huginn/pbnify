from django.apps import AppConfig


class InterlinkingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.interlinking"
    verbose_name = "Internal Linking"

    def ready(self):
        from . import pipeline  # noqa: F401 - registers the internal_linking pipeline
