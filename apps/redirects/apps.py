from django.apps import AppConfig


class RedirectsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.redirects"
    verbose_name = "Redirects"

    def ready(self):
        from . import pipeline  # noqa: F401 - registers the redirects_deploy pipeline
