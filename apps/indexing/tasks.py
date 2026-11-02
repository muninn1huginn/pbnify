from celery import shared_task


@shared_task
def check_indexing() -> dict:
    """Every 10 minutes: a run when the admins' schedule says so (apps.indexing.checks.run_if_scheduled)."""
    from .checks import run_if_scheduled

    return run_if_scheduled()


@shared_task
def check_site(site_id: int, force: bool = False) -> str:
    """One site's index check, unless another run checked it since it was queued (`force`: asked for by hand, checked
    whatever its last check)."""
    from apps.sites.models import Site

    from .checks import check, is_due

    site = Site.objects.select_related("domain").filter(pk=site_id, status=Site.Status.LIVE).first()
    if site is None or (not force and not is_due(site)):
        return "skipped"
    return check(site).state
