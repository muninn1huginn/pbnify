from celery import shared_task


@shared_task
def sync_registrars() -> dict:
    """Daily: expiry, auto-renew and renewal prices of the domains, from every registrar that can list them."""
    from .sync import sync_all

    return {name: r.get("updated", 0) for name, r in sync_all().items()}


@shared_task
def check_domain_health() -> dict:
    """Daily, after the registrar sync: every registered domain as the registry sees it (apps.domains.health)."""
    from .health import check_all

    return check_all()
