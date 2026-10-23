from django.apps import AppConfig


class PublishingConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.publishing"
    verbose_name = "Publishing"

    def ready(self):
        from apps.aigen.prompts import register_default
        from apps.aigen.providers import register_fake

        from . import answers, pipeline  # noqa: F401 - registers the publishing_write pipeline
        from .prompts import ARTICLE, DEFAULTS, IDEAS

        for purpose, default in DEFAULTS.items():
            register_default(purpose, *default)
        register_fake(ARTICLE, answers.fake_article)
        register_fake(IDEAS, answers.fake_ideas)
