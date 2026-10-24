from django.apps import AppConfig


class MigrationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.migration"
    label = "site_migration"  # "migration" would read as Django's own migrations

    def ready(self):
        from apps.aigen.prompts import register_default
        from apps.aigen.providers import register_fake

        from . import pipeline  # noqa: F401 - registers the migration_* pipelines
        from .prompts import DEFAULTS, PURPOSE
        from .rewrite import fake_answer as fake_rewrite
        from .translate import fake_answer

        for purpose, default in DEFAULTS.items():
            register_default(purpose, *default)
        register_fake(PURPOSE["translate"], fake_answer)
        register_fake(PURPOSE["rewrite"], fake_rewrite)
