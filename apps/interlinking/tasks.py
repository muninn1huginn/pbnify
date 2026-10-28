from celery import shared_task


@shared_task
def scheduled_runs() -> int:
    """Hourly: a run in its mode for every live site whose schedule is due (InterlinkSettings.schedule_hours). A
    scheduled run has nobody behind it: an auto run leaves its links as drafts, never publishing them. Its scan also
    checks that applied links are live (engine.mark_live)."""
    from datetime import timedelta

    from django.core.exceptions import ValidationError
    from django.db.models import Max
    from django.utils import timezone

    from apps.sites.models import Site

    from . import services
    from .models import InterlinkSettings, LinkRun

    started = 0
    now = timezone.now()
    # (site, mode, hours) only: the settings' JSON fields of 10 000 sites took seconds to read
    plans = list(InterlinkSettings.objects.filter(enabled=True, schedule_hours__gt=0, site__status=Site.Status.LIVE)
                 .values_list("site_id", "mode", "schedule_hours"))  # fmt: skip
    # each site's latest run of each kind in one query (a query a site: 13 s for 10 000 sites)
    longest = max((hours for _, _, hours in plans), default=0)
    last = {(r["site_id"], r["kind"]): r["at"] for r in
            LinkRun.objects.filter(created_at__gte=now - timedelta(hours=longest)).values("site_id", "kind")
            .annotate(at=Max("created_at")).order_by()}  # fmt: skip
    due = {site_id: mode for site_id, mode, hours in plans
           if (at := last.get((site_id, mode))) is None or at < now - timedelta(hours=hours)}  # fmt: skip
    for site in Site.objects.filter(pk__in=due).select_related("domain"):
        try:
            services.start(site, due[site.pk], None)
        except ValidationError:
            continue  # a run is going, or the site cannot be read now: the next hour asks again
        started += 1
    return started
