"""Everything the site Overview shows about where the site lives: domain, registrar, DNS, server, launch path."""

from datetime import timedelta

from django.db.models import Avg, Count, Q
from django.utils import timezone

from apps.core.models import Job
from apps.dns.live import last_check
from apps.domains.models import Domain
from apps.infra.models import Server
from apps.monitoring.models import Alert, SiteCheck
from apps.sites.models import Site

EXPIRY_WARNING_DAYS = 30

# Launch path shown above the cards; each stage maps to launch_site steps so a failed job points at it.
STAGES = [
    ("domain", "Domain", ("validate", "register_domain")),
    ("dns", "DNS", ("setup_dns_zone", "dns_records")),
    ("server", "Server", ("assign_server", "prepare_server")),
    ("release", "Release", ("build_and_upload", "activate")),
    ("https", "HTTPS", ("health_check",)),
    ("live", "Live", ()),
]
REGISTERED = {Domain.Status.PURCHASED, Domain.Status.CONFIGURED, Domain.Status.LIVE}


def _provider(obj) -> dict | None:
    if obj is None:
        return None
    return {"id": obj.pk, "name": obj.name, "api_type": obj.api_type, "is_active": obj.is_active}


def _domain(domain: Domain) -> dict:
    days_left = (domain.expires_at - timezone.localdate()).days if domain.expires_at else None
    return {
        "name": domain.name, "status": domain.status, "source": domain.source,
        "registrar": _provider(domain.registrar),
        "purchased_at": domain.purchased_at, "expires_at": domain.expires_at, "days_left": days_left,
        "expiry_warning": days_left is not None and days_left < EXPIRY_WARNING_DAYS,
        "auto_renew": domain.auto_renew, "whois_privacy": domain.whois_privacy,
        "purchase_price": domain.purchase_price,
    }  # fmt: skip


def _dns(domain: Domain) -> dict:
    provider = domain.dns_provider
    dashboard = ""
    if provider is not None and provider.api_type == "cloudflare" and domain.dns_zone_id:
        account = (provider.credentials or {}).get("account_id", "")
        if account:
            dashboard = f"https://dash.cloudflare.com/{account}/{domain.name}/dns/records"
    records = domain.dns_records.order_by("record_type", "name")
    return {
        "provider": _provider(provider),
        "zone_id": domain.dns_zone_id,
        "dashboard_url": dashboard,
        "nameservers": domain.nameservers or [],
        "records": [{"type": r.record_type, "name": r.name, "content": r.content, "ttl": r.ttl} for r in records],
        "live": last_check(domain),
    }


# Infrastructure details an operator does not get: how the platform reaches the server and what it costs.
ADMIN_ONLY_SERVER_FIELDS = ("ssh_address", "tunnel_id", "monthly_cost")


def _server(site: Site) -> dict | None:
    if site.server_id is None:
        return None
    server = Server.objects.with_load().select_related("provider").get(pk=site.server_id)
    return {
        "id": server.pk, "name": server.name, "status": server.status,
        "provider": _provider(server.provider),
        "ipv4": server.ipv4, "ipv6": server.ipv6, "region": server.region, "asn": server.asn,
        "site_count": server.site_count, "capacity": server.capacity, "monthly_cost": server.monthly_cost,
        "ingress": server.ingress, "tunnel_id": server.tunnel_id, "ssh_address": server.ssh_address,
    }  # fmt: skip


def _launch_path(site: Site, domain: Domain, dns: dict) -> list[dict]:
    done = {
        "domain": domain.status in REGISTERED or domain.source == Domain.Source.OWNED,
        "dns": bool(domain.dns_zone_id and dns["records"]),
        "server": site.server_id is not None,
        "release": bool(site.current_release),
        "https": bool(site.last_health.get("ok")),
        "live": site.status == Site.Status.LIVE,
    }
    job = (
        Job.objects.filter(job_type="launch_site", content_type__model="site", object_id=str(site.pk))
        .order_by("-created_at")
        .first()
    )
    failed_step = None
    if job is not None and job.status == Job.Status.FAILED:
        failed_step = job.steps.filter(status="failed").first()
    path = []
    for key, label, steps in STAGES:
        stage = {"key": key, "label": label, "state": "done" if done[key] else "pending"}
        if failed_step is not None and failed_step.name in steps:
            stage.update(state="failed", error=failed_step.error.split("\n", 1)[0][:300], job=job.pk)
        path.append(stage)
    return path


UPTIME_WINDOWS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}


def _uptime(site: Site) -> dict:
    now = timezone.now()
    checks = SiteCheck.objects.filter(site=site)
    windows = {}
    for label, span in UPTIME_WINDOWS.items():
        agg = checks.filter(checked_at__gte=now - span).aggregate(
            total=Count("id"), ok=Count("id", filter=Q(ok=True)), avg_ms=Avg("response_ms")
        )
        windows[label] = {
            "checks": agg["total"],
            "uptime_pct": round(100 * agg["ok"] / agg["total"], 2) if agg["total"] else None,
            "avg_response_ms": round(agg["avg_ms"]) if agg["avg_ms"] is not None else None,
        }
    ssl = checks.exclude(ssl_days_left=None).order_by("-checked_at").values_list("ssl_days_left", flat=True).first()
    # Few alerts are open at a time: matching in Python keeps this portable (no JSON lookups on SQLite).
    name = site.domain.name
    alerts = [
        {"severity": a.severity, "message": a.message, "opened_at": a.opened_at}
        for a in Alert.objects.filter(resolved_at__isnull=True)
        if a.key.startswith(f"site:{site.pk}:") or a.key == f"server:{site.server_id}:down" or name in a.affected
    ]
    return {"last": site.last_health or None, "windows": windows, "ssl_days_left": ssl, "open_alerts": alerts}


RELEASES_SHOWN = 15


def _releases(site: Site) -> list[dict]:
    return [
        {
            "name": r.name,
            "created_at": r.created_at,
            "activated_at": r.activated_at,
            "files": r.files,
            "size_bytes": r.size_bytes,
            "on_server": not r.pruned,
            "current": r.name == site.current_release,
            "previous": r.name == site.previous_release,
        }  # fmt: skip
        for r in site.releases.all()[:RELEASES_SHOWN]
    ]


def site_overview(site: Site, admin: bool = False) -> dict:
    domain = site.domain
    dns = _dns(domain)
    server = _server(site)
    if server and not admin:
        server = {k: v for k, v in server.items() if k not in ADMIN_ONLY_SERVER_FIELDS}
    return {
        "domain": _domain(domain),
        "dns": dns,
        "server": server,
        "uptime": _uptime(site),
        "releases": _releases(site),
        "launch_path": _launch_path(site, domain, dns),
    }
