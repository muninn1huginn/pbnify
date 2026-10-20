"""Everything the site Overview shows about where the site lives: domain, registrar, DNS, server, launch path."""

from django.utils import timezone

from apps.core.models import Job
from apps.dns.live import last_check
from apps.domains.models import Domain
from apps.infra.models import Server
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


def _server(site: Site) -> dict | None:
    if site.server_id is None:
        return None
    server = Server.objects.with_load().select_related("provider").get(pk=site.server_id)
    return {
        "id": server.pk, "name": server.name, "status": server.status,
        "provider": _provider(server.provider),
        "ipv4": server.ipv4, "ipv6": server.ipv6, "region": server.region, "asn": server.asn,
        "site_count": server.site_count, "capacity": server.capacity, "monthly_cost": server.monthly_cost,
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


def site_overview(site: Site) -> dict:
    domain = site.domain
    dns = _dns(domain)
    return {
        "domain": _domain(domain),
        "dns": dns,
        "server": _server(site),
        "launch_path": _launch_path(site, domain, dns),
    }
