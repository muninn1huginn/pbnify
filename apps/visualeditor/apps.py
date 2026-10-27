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
        from .design_ai import DEFAULTS as DESIGN_DEFAULTS
        from .design_ai import ENGINE as DESIGN
        from .design_ai import PURPOSE as DESIGN_PURPOSE
        from .design_ai import fake_answer as design_fake
        from .design_ai import plan as design_plan

        for purpose, default in {**DEFAULTS, **DESIGN_DEFAULTS}.items():
            register_default(purpose, *default)
        register_fake(PURPOSE, fake_answer)
        register_planner(ENGINE, plan)  # the AI Editor's runs of the "visual" engine
        register_fake(DESIGN_PURPOSE, design_fake)
        register_planner(DESIGN, design_plan)  # …and of the "design" engine: the site's design tokens
        from .assistant import batch  # noqa: F401  (its part in a request for several pages: engine "visual")
