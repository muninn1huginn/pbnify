from django.apps import AppConfig


class CmsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.cms"
    verbose_name = "Content"

    def ready(self):
        from apps.aieditor.planner import register_planner
        from apps.aigen.prompts import register_default
        from apps.aigen.providers import register_fake

        from .sitecss_ai import DEFAULTS, ENGINE, PURPOSE, fake_answer, plan

        for purpose, default in DEFAULTS.items():
            register_default(purpose, *default)
        register_fake(PURPOSE, fake_answer)
        register_planner(ENGINE, plan)  # the AI Editor's runs of the "css" engine: a restored site's own CSS
