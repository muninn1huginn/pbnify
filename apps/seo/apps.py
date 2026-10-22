from django.apps import AppConfig


class SeoConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.seo"
    verbose_name = "SEO research"

    def ready(self):
        from . import services  # noqa: F401 - registers the seo_research pipeline
