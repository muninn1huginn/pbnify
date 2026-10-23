from celery import shared_task


@shared_task
def verify_published():
    """Once a day: the live check of every published placement (LinkPlacementSettings.daily_verify)."""
    from apps.core.jobs import create_job
    from apps.core.tasks import enqueue_job

    from .models import LinkPlacementSettings, Placement
    from .pipeline import VERIFY

    if not LinkPlacementSettings.current().daily_verify:
        return 0
    placements = Placement.objects.filter(in_site=True, status=Placement.Status.PUBLISHED)
    for placement in placements:
        enqueue_job(create_job(VERIFY, placement), queue="monitoring")
    return placements.count()
