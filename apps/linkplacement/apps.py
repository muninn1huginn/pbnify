from django.apps import AppConfig


class LinkPlacementConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.linkplacement"
    verbose_name = "Link Placement"

    def ready(self):
        from apps.aigen.prompts import register_default
        from apps.aigen.providers import register_fake

        from . import answers, pipeline  # noqa: F401 - registers the link_placement_* pipelines
        from .prompts import DEFAULTS, PURPOSE

        for purpose, default in DEFAULTS.items():
            register_default(purpose, *default)
        register_fake(PURPOSE["homepage"], answers.fake_insert)
        register_fake(PURPOSE["existing_page"], answers.fake_insert)
        register_fake(PURPOSE["new_page"], answers.fake_new_page)
