from django.apps import AppConfig


class MigrationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.migration"
    label = "site_migration"  # "migration" would read as Django's own migrations

    def ready(self):
        from . import pipeline  # noqa: F401 - registers the migration_import pipeline
