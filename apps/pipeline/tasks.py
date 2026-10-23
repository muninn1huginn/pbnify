from celery import shared_task


@shared_task
def remove_failover_leftovers() -> dict:
    """Hourly: sites moved off a dead server are removed from it once it answers again (with the deploy key)."""
    from apps.infra.failover import remove_leftovers

    return remove_leftovers()
