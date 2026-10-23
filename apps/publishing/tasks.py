from celery import shared_task


@shared_task
def tick() -> dict:
    """Every half hour: plan, write, publish and look for the posts of every plan (apps.publishing.schedule)."""
    from .schedule import tick as run

    return run()
