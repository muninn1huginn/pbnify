from celery import shared_task


@shared_task
def sync_hreflang_copies() -> dict:
    """Every few minutes: hreflang copies behind their main site's release are redeployed (apps.sites.hreflang)."""
    from .hreflang import sync_all

    return sync_all()
