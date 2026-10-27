from django.apps import AppConfig


class VisualEditorConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.visualeditor"
    label = "visualeditor"

    def ready(self):
        from apps.aieditor.planner import register_planner
        from apps.aigen.prompts import register_default
        from apps.aigen.providers import register_fake

        from .assistant.planner import fake_answer, plan
        from .assistant.prompts import DEFAULTS, PURPOSE
        from .assistant.services import ENGINE

        for purpose, default in DEFAULTS.items():
            register_default(purpose, *default)
        register_fake(PURPOSE, fake_answer)
        register_planner(ENGINE, plan)  # the AI Editor's runs of the "visual" engine
