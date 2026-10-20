from collections import defaultdict
from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from apps.deploy.services import health_check
from apps.domains.models import Domain
from apps.sites.models import Site

from .alerts import open_alert, resolve_alert
from .models import SiteCheck


def check_site(site) -> dict:
    """One health probe, kept as a SiteCheck row (the uptime history) and as site.last_health."""
    result = health_check(site)
    SiteCheck.objects.create(
        site=site,
        ok=result["ok"],
        status_code=result.get("status_code"),
        response_ms=result.get("response_ms"),
        ssl_days_left=result.get("ssl_days_left"),
        error="; ".join(result.get("problems", []))[:500],
    )
    return result


@shared_task
def check_all_sites():
    """Hourly probe of live sites; failures are grouped by server so one dead node = one alert.

    Stage 6 replaces this sequential loop with async batches and multi-location probes.
    """
    failed_by_server = defaultdict(list)
    totals = defaultdict(int)
    for site in Site.objects.filter(status=Site.Status.LIVE).select_related("server__provider", "domain"):
        result = check_site(site)
        totals[site.server_id] += 1
        key = f"site:{site.pk}:down"
        if result["ok"]:
            resolve_alert(key)
        else:
            failed_by_server[site.server_id].append(site.domain.name)
    for server_id, total in totals.items():
        failed = failed_by_server.get(server_id, [])
        server_key = f"server:{server_id}:down"
        if failed and len(failed) == total:
            open_alert(server_key, f"Server #{server_id}: all {total} sites are down", failed, "critical")
        else:
            resolve_alert(server_key)
            for name in failed:
                site_id = Site.objects.get(domain__name=name).pk
                open_alert(f"site:{site_id}:down", f"Site {name} is down", [name])
    return {"checked": sum(totals.values()), "failed": sum(len(v) for v in failed_by_server.values())}


@shared_task
def check_domain_expiry():
    today = timezone.now().date()
    for days, severity in ((7, "critical"), (30, "warning")):
        soon = Domain.objects.filter(
            expires_at__lte=today + timedelta(days=days),
            expires_at__gte=today,
            status__in=[Domain.Status.LIVE, Domain.Status.CONFIGURED, Domain.Status.PURCHASED],
        )
        names = list(soon.values_list("name", flat=True))
        if names:
            open_alert(
                f"domains:expiring:{days}d:{today}",
                f"{len(names)} domains expire in ≤{days} days",
                names,
                severity,
            )
    SiteCheck.objects.filter(checked_at__lt=timezone.now() - timedelta(days=90)).delete()
