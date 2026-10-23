from django.apps import AppConfig


class DomainsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.domains"

    def ready(self):
        from . import renewal  # noqa: F401 - registers the renew_domain pipeline
