from django.apps import AppConfig


class AiEditorConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.aieditor"
    label = "aieditor"

    def ready(self):
        from apps.aigen.prompts import register_default
        from apps.aigen.providers import register_fake

        from . import pipeline  # noqa: F401 - registers the site_edit pipeline
        from .planner import fake_answer
        from .prompts import DEFAULTS, PURPOSE

        for purpose, default in DEFAULTS.items():
            register_default(purpose, *default)
        register_fake(PURPOSE, fake_answer)
