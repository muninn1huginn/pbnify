from celery import shared_task


@shared_task
def tick() -> dict:
    """Every 5 minutes: plan, write, publish and check the posts of every plan (apps.publishing.schedule)."""
    from .schedule import tick as run

    return run()
