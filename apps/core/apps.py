import sys

from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"

    def ready(self):
        from django.conf import settings

        # Only the dev server without a worker: never in tests, shells, migrations or under Celery.
        if settings.CELERY_TASK_ALWAYS_EAGER and not settings.TESTING and "runserver" in sys.argv:
            from . import devrunner

            devrunner.start()
