import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from apps.deploy.services import probe, record_health
from apps.domains.models import Domain
from apps.infra.models import Server
from apps.notifications.targets import audience_of_domains
from apps.sites.models import Site

from .alerts import open_alert, resolve_alert
from .models import Alert, SiteCheck

log = logging.getLogger(__name__)
CERT_EVERY = timedelta(hours=20)  # a certificate's expiry moves by days: read it about once a day
SSL_WARN_DAYS, SSL_CRITICAL_DAYS = 14, 3  # Caddy renews at 30 days left: below 14 the renewal is failing
WRITE_BATCH = 200  # sites written per transaction by the hourly check


def _check_row(site, result: dict) -> SiteCheck:
    return SiteCheck(
        site=site,
        ok=result["ok"],
        status_code=result.get("status_code"),
        response_ms=result.get("response_ms"),
        ssl_days_left=result.get("ssl_days_left"),
        error="; ".join(result.get("problems", []))[:500],
    )


def _record(site, result: dict) -> dict:
    """site.last_health and one SiteCheck row (the uptime history, also counted into DailySiteStat)."""
    record_health(site, result)
    _check_row(site, result).save()
    return result


def _write(batch: list[tuple]) -> None:
    """A batch's results in three statements: the sites' last_health, the checks, their days (a statement or more
    per site and write cost ~1.4 ms a site, 30-50 s an hour at 20 000). If that fails, site by site, so one bad
    write does not lose the others."""
    now = timezone.now()
    try:
        with transaction.atomic():
            for site, result in batch:
                site.last_health, site.updated_at = result, now
            Site.objects.bulk_update([site for site, _ in batch], ["last_health", "updated_at"])
            SiteCheck.create_all([_check_row(site, result) for site, result in batch])
        return
    except Exception:  # noqa: BLE001 - the results are written one by one instead
        log.exception("writing %d checks at once failed: writing them one by one", len(batch))
    for site, result in batch:
        try:
            with transaction.atomic():
                _record(site, result)
        except Exception:  # noqa: BLE001 - one site's bad write must not stop the others' results and alerts
            log.exception("recording the check of %s failed", site)


def check_site(site) -> dict:
    """One health probe now (the "Check now" button), kept like the hourly ones."""
    return _record(site, probe(site))


def _cert_due(site, now) -> bool:
    checked = (site.last_health or {}).get("ssl_checked_at")
    try:
        return not checked or now - datetime.fromisoformat(checked) >= CERT_EVERY
    except ValueError:
        return True


def _probe(site, read_cert: bool) -> dict:
    try:
        return probe(site, read_cert=read_cert)
    except Exception as exc:  # noqa: BLE001 - one broken site must not lose the others' results
        log.exception("probe of %s failed", site)
        return {"ok": False, "status_code": None, "problems": [f"probe failed: {exc}"[:300]],
                "checked_at": timezone.now().isoformat()}  # fmt: skip


RUN_LOCK = "monitoring:check_all_sites"


@shared_task
def check_all_sites():
    """Hourly probe of live sites, one run at a time: a run that outlasts the hour (a big outage) makes the next one
    skip, not run beside it and probe every site twice."""
    if not cache.add(RUN_LOCK, timezone.now().isoformat(), timeout=2 * 3600):  # the timeout frees a crashed run's lock
        log.warning("the previous uptime run is still going: this one is skipped")
        return {"skipped": True}
    try:
        return _check_all_sites()
    finally:
        cache.delete(RUN_LOCK)


def _check_all_sites():
    """MONITOR_CONCURRENCY at a time; failures are grouped by server so one dead node is one alert. Probes run in
    threads and touch no database; results are written here, in this thread."""
    sites = list(Site.objects.filter(status=Site.Status.LIVE).select_related("server__provider", "domain"))
    now = timezone.now()
    # Healthy sites resolve only what is open: an UPDATE per site and key found nothing to close 38 000 times an
    # hour at 20 000 sites. An alert opened meanwhile (Check now) is resolved by the next run.
    open_keys = set(Alert.objects.filter(resolved_at__isnull=True).values_list("key", flat=True))

    def resolve(key: str, event_type: str) -> None:
        if key in open_keys:
            resolve_alert(key, event_type=event_type)

    with ThreadPoolExecutor(max_workers=settings.MONITOR_CONCURRENCY) as pool:
        results = list(pool.map(lambda s: _probe(s, _cert_due(s, now)), sites))
    failed_by_server = defaultdict(list)
    totals = defaultdict(int)
    pairs = list(zip(sites, results, strict=True))
    # One transaction and three statements per WRITE_BATCH sites (_write), not a commit or a statement per write.
    for start in range(0, len(pairs), WRITE_BATCH):
        batch = pairs[start : start + WRITE_BATCH]
        with transaction.atomic():
            _write(batch)
            for site, result in batch:
                totals[site.server_id] += 1
                if result["ok"]:
                    resolve(f"site:{site.pk}:down", "monitoring.site_down")
                else:
                    failed_by_server[site.server_id].append(site)
                _check_certificate(site, result, resolve)
    servers = Server.objects.in_bulk([pk for pk in totals if pk])
    for server_id, total in totals.items():
        failed = failed_by_server.get(server_id, [])
        server_key = f"server:{server_id}:down"
        if failed and len(failed) == total:
            # Admins (the server is theirs) and everyone whose site is on it: a dead server is their outage too.
            people = list(audience_of_domains([s.domain for s in failed]).values_list("pk", flat=True))
            open_alert(server_key, f"Server #{server_id}: all {total} sites are down",
                       [s.domain.name for s in failed], "critical", event_type="monitoring.server_down",
                       obj=servers.get(server_id), recipients=people, target_url="/monitoring",
                       names=False)  # fmt: skip
        else:
            resolve(server_key, "monitoring.server_down")
            for site in failed:
                open_alert(f"site:{site.pk}:down", f"Site {site.domain.name} is down", [site.domain.name],
                           event_type="monitoring.site_down", obj=site)  # fmt: skip
    from apps.infra.failover import run as failover

    try:
        moved = failover()  # a server down for PlacementPolicy.failover_after_hours: its sites go elsewhere
        if moved.get("moved") or moved.get("blocked"):
            log.warning("failover: %s", moved)
    except Exception:  # noqa: BLE001 - the probes' results are recorded whatever failover does
        log.exception("failover failed")
    return {"checked": len(sites), "failed": sum(len(v) for v in failed_by_server.values())}


def _check_certificate(site, result: dict, resolve) -> None:
    """A certificate close to expiry means Caddy's renewal is failing: an alert until a check sees a fresh one."""
    days = result.get("ssl_days_left")
    if days is None:
        return
    key = f"site:{site.pk}:ssl"
    if days <= SSL_WARN_DAYS:
        severity = "critical" if days <= SSL_CRITICAL_DAYS else "warning"
        open_alert(key, f"Certificate of {site.domain.name} expires in {days} day(s)", [site.domain.name], severity,
                   event_type="ssl.expiring", obj=site)  # fmt: skip
    else:
        resolve(key, "ssl.expiring")


def _tell_projects_of_expiring(domains, days: int, severity: str, today) -> None:
    """The operators of each project (owner, members) about their own expiring domains only: one notification a
    project, naming none of another project's (admins have the alert's)."""
    from collections import defaultdict

    from apps.notifications.events import emit

    by_project = defaultdict(list)
    for domain in domains.exclude(project__isnull=True).only("name", "project_id"):
        by_project[domain.project_id].append(domain)
    for project_id, own in by_project.items():
        people = list(audience_of_domains(own).filter(is_superuser=False).values_list("pk", flat=True))
        if not people:
            continue
        names = sorted(d.name for d in own)
        shown = ", ".join(names[:10]) + (f" … (+{len(names) - 10})" if len(names) > 10 else "")
        emit("domains.expiring", dedup_key=f"domains:expiring:{days}d:{today}:project:{project_id}",
             title=f"{len(names)} of your domains expire in ≤{days} days", message=shown, severity=severity,
             target_url="/monitoring", recipients=people, metadata={"affected": names[:50]})  # fmt: skip


@shared_task
def check_domain_expiry():
    """Domains that will be lost unless someone renews them (Domain.lapsing: auto-renew off). One with auto-renew
    on renews itself; if it did not, it is past its expiry and the health check reports it (domains.at_risk)."""
    today = timezone.localdate()
    for days, severity in ((7, "critical"), (30, "warning")):
        soon = Domain.objects.filter(
            expires_at__lte=today + timedelta(days=days),
            expires_at__gte=today,
            status__in=Domain.REGISTERED,
            auto_renew=False,
        )
        names = list(soon.values_list("name", flat=True))
        if names:
            # The alert (Monitoring shows each person their own names) and its notification: admins
            open_alert(
                f"domains:expiring:{days}d:{today}",
                f"{len(names)} domains expire in ≤{days} days",
                names,
                severity,
                event_type="domains.expiring",
            )
            _tell_projects_of_expiring(soon, days, severity, today)
    SiteCheck.objects.filter(
        checked_at__lt=timezone.now() - timedelta(days=settings.MONITOR_CHECK_RETENTION_DAYS)
    ).delete()


@shared_task
def check_backups() -> dict:
    """Hourly: is there a database dump, not empty, from the last BACKUP_MAX_AGE_HOURS? A critical incident until
    there is (a silent backup failure is found the day the backup is needed). Skipped where the dumps are not
    mounted (dev, tests)."""
    from pathlib import Path

    from apps.notifications.events import emit, resolve

    folder = Path(settings.BACKUP_DIR) if settings.BACKUP_DIR else None
    if folder is None or not folder.is_dir():
        return {"checked": False}
    dumps = [(p.stat().st_mtime, p.stat().st_size, p.name) for p in folder.glob("*.dump")]
    good = [d for d in dumps if d[1] > 0]
    newest = max(good) if good else None
    age_h = (timezone.now().timestamp() - newest[0]) / 3600 if newest else None
    if newest and age_h <= settings.BACKUP_MAX_AGE_HOURS:
        resolve("system.backup_missing", dedup_key="backups")
        return {"checked": True, "ok": True, "newest": newest[2], "age_hours": round(age_h, 1),
                "offsite": _check_offsite(folder)}  # fmt: skip
    if newest:
        why = f"the newest good dump, {newest[2]}, is {age_h:.0f} h old"
    else:
        why = f"no usable dump in {folder} ({len(dumps)} file(s), all empty)" if dumps else f"no dump in {folder}"
    emit("system.backup_missing", dedup_key="backups", target_url="/monitoring",
         title="No fresh database backup", message=f"The daily pg_dump is missing: {why}. See the backup service's "
         "log (docker compose logs backup).")  # fmt: skip
    return {"checked": True, "ok": False, "why": why, "offsite": _check_offsite(folder)}


def _check_offsite(folder) -> dict:
    """The copy off this host, as deploy/backup-offsite.sh last told it: fresh, and its restore checked lately.
    Not set up is said on Monitoring only, never notified (the owner's choice, not a fault); stale or failing is a
    critical incident, an unchecked restore a warning."""
    import json
    from datetime import datetime

    from apps.notifications.events import emit, resolve, withdraw
    from apps.notifications.models import Severity

    try:
        state = json.loads((folder / "offsite.json").read_text())
    except (OSError, ValueError):
        return {"checked": False}  # the service is not running here
    now = timezone.now()

    def age(field: str):
        try:
            return now - datetime.fromisoformat(state.get(field, "").replace("Z", "+00:00"))
        except ValueError:
            return None

    copied, verified = age("last_ok"), age("verified_at")
    why, severity = "", Severity.CRITICAL
    if not state.get("configured"):
        withdraw("system.offsite_backup_missing", dedup_key="offsite-backups")  # one from before: closed quietly
        return {"checked": True, "ok": False, "configured": False,
                "why": "not set up: every backup is on this one host. Set RESTIC_REPOSITORY and RESTIC_PASSWORD "
                       "(docs/BACKUPS.md)"}  # fmt: skip
    if copied is None or copied.total_seconds() > settings.BACKUP_MAX_AGE_HOURS * 3600:
        when = f"the last copy is {copied.total_seconds() / 3600:.0f} h old" if copied else "no copy made yet"
        why = f"{when}{': ' + state['error'] if state.get('error') else ''}"
    elif verified is None or verified.days >= settings.BACKUP_VERIFY_MAX_AGE_DAYS:
        why = f"its restore has not been checked for {verified.days} days" if verified else "its restore is unchecked"
        why += f": {state['error']}" if state.get("error") else ""
        severity = Severity.WARNING
    if not why:
        resolve("system.offsite_backup_missing", dedup_key="offsite-backups")
        return {"checked": True, "ok": True, "copied": state.get("dump", "")}
    emit("system.offsite_backup_missing", dedup_key="offsite-backups", target_url="/monitoring", severity=severity,
         title="No fresh backup off this host", message=f"The copy of the database dumps off this host: {why}. "
         "See docker compose logs backup-offsite.")  # fmt: skip
    return {"checked": True, "ok": False, "why": why}
