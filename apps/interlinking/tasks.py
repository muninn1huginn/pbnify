from celery import shared_task


@shared_task
def scheduled_runs() -> int:
    """Hourly: a run in its mode for every live site whose schedule is due (InterlinkSettings.schedule_hours). A
    scheduled run has nobody behind it: an auto run leaves its links as drafts, never publishing them. Its scan also
    checks that applied links are live (engine.mark_live)."""
    from datetime import timedelta

    from django.core.exceptions import ValidationError
    from django.utils import timezone

    from apps.sites.models import Site

    from . import services
    from .models import InterlinkSettings, LinkRun

    started = 0
    for cfg in InterlinkSettings.objects.filter(enabled=True, schedule_hours__gt=0, site__status=Site.Status.LIVE
                                                ).select_related("site__domain"):  # fmt: skip
        since = timezone.now() - timedelta(hours=cfg.schedule_hours)
        if LinkRun.objects.filter(site=cfg.site, kind=cfg.mode, created_at__gte=since).exists():
            continue
        try:
            services.start(cfg.site, cfg.mode, None)
        except ValidationError:
            continue  # a run is going, or the site cannot be read now: the next hour asks again
        started += 1
    return started
