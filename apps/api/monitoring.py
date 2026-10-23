"""The Monitoring page: what is down now, uptime and response time per site, and what expires soon.

Alerts are platform-wide (one per incident: a site, a whole server, a batch of expiring domains). An operator
sees those that touch their own sites and domains, with only their own names in the affected list.
"""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from apps.domains.models import Domain
from apps.monitoring.models import Alert, DailySiteStat
from apps.monitoring.stats import SUMS, figures, totals
from apps.notifications import catalog
from apps.notifications.events import resolve
from apps.projects.access import domains_for, is_admin, sites_for

from .permissions import IsAdmin

PERIODS = (7, 30, 90)
EXPIRY_DAYS = 90  # how far ahead the expiry list looks
REGISTERED = [Domain.Status.PURCHASED, Domain.Status.CONFIGURED, Domain.Status.LIVE]


def _pct(ok: int, n: int) -> float | None:
    return round(100 * ok / n, 2) if n else None


def _alerts(user, site_ids: set[int], names: set[str], since):
    rows = Alert.objects.filter(Q(resolved_at__isnull=True) | Q(resolved_at__gte=since))
    admin = is_admin(user)
    out = []
    for a in rows[:500]:
        affected = list(a.affected or [])
        if not admin:
            part = a.key.split(":")
            own_site = part[0] == "site" and len(part) > 1 and part[1].isdigit() and int(part[1]) in site_ids
            affected = [n for n in affected if n in names]
            if not own_site and not affected:
                continue
        out.append({"id": a.pk, "key": a.key, "severity": a.severity, "message": a.message, "affected": affected,
                    "opened_at": a.opened_at, "resolved_at": a.resolved_at})  # fmt: skip
    return out


def build(user, days: int, project: int | None) -> dict:
    days = days if days in PERIODS else 7
    now = timezone.now()
    since = now - timedelta(days=days)
    sites = sites_for(user).exclude(status="archived")
    domains = domains_for(user)
    if project is not None:
        sites = sites.filter(domain__project_id=project)
        domains = domains.filter(project_id=project)
    watched = list(sites.filter(server__isnull=False).select_related("domain", "server")
                   .only("status", "last_health", "domain__name", "server__name").order_by("domain__name"))  # fmt: skip
    ids = [s.pk for s in watched]
    # Whole days, from the daily sums: a page reads days × sites rows, never the raw checks.
    start = timezone.localdate(now) - timedelta(days=days - 1)
    stats = DailySiteStat.objects.filter(site__in=sites.filter(server__isnull=False), day__gte=start)
    per_site = {r["site_id"]: figures(r) for r in stats.values("site_id").annotate(**SUMS).order_by()}
    daily: dict[int, dict] = {}
    for site_id, day, n, ok in stats.values_list("site_id", "day", "checks", "ok"):
        daily.setdefault(site_id, {})[day] = _pct(ok, n)
    dates = [start + timedelta(days=i) for i in range(days)]
    rows = []
    for s in watched:
        health = s.last_health or {}
        agg = per_site.get(s.pk, {})
        rows.append({
            "id": s.pk, "domain": s.domain.name, "status": s.status, "server": s.server.name,
            "up": health.get("ok"), "status_code": health.get("status_code"), "response_ms": health.get("response_ms"),
            "ssl_days_left": health.get("ssl_days_left"), "problems": health.get("problems", []),
            "checked_at": health.get("checked_at"),
            "uptime_pct": _pct(agg.get("ok", 0), agg.get("n", 0)), "checks": agg.get("n", 0),
            "avg_response_ms": round(agg["ms"]) if agg.get("ms") is not None else None,
            "daily": [daily.get(s.pk, {}).get(d) for d in dates],
        })  # fmt: skip

    total = totals(stats)
    today = timezone.localdate(now)
    soon = today + timedelta(days=EXPIRY_DAYS)
    expiring = [
        {"kind": "domain", "name": d.name, "date": d.expires_at, "days_left": (d.expires_at - today).days,
         "auto_renew": d.auto_renew, "site_id": getattr(getattr(d, "site", None), "id", None)}
        for d in domains.filter(status__in=REGISTERED, expires_at__isnull=False, expires_at__lte=soon)
        .select_related("site").order_by("expires_at")
    ] + [
        {"kind": "ssl", "name": r["domain"], "date": None, "days_left": r["ssl_days_left"], "auto_renew": True,
         "site_id": r["id"]}
        for r in rows if r["ssl_days_left"] is not None and r["ssl_days_left"] <= 30
    ]  # fmt: skip
    expiring.sort(key=lambda e: e["days_left"])
    names = {s.domain.name for s in watched} | set(domains.values_list("name", flat=True))
    alerts = _alerts(user, set(ids), names, since)
    known = [r for r in rows if r["up"] is not None]
    return {
        "days": days,
        "dates": dates,
        "summary": {
            "sites": len(rows),
            "up": sum(1 for r in known if r["up"]),
            "down": sum(1 for r in known if not r["up"]),
            "unchecked": len(rows) - len(known),
            "uptime_pct": _pct(total["ok"], total["n"]),
            "avg_response_ms": round(total["ms"]) if total["ms"] is not None else None,
            "checks": total["n"],
            "open_alerts": sum(1 for a in alerts if a["resolved_at"] is None),
            "expiring_30": sum(1 for e in expiring if e["days_left"] <= 30),
        },
        "alerts": alerts,
        "sites": rows,
        "expiring": expiring,
    }


@api_view(["GET"])
def monitoring(request):
    days = request.query_params.get("days", "7")
    project = request.query_params.get("project", "")
    project_id = int(project) if project.isdigit() else None
    return Response(build(request.user, int(days) if days.isdigit() else 7, project_id))


@api_view(["POST"])
@permission_classes([IsAdmin])
def resolve_alert(request, pk: int):
    """Close an alert by hand (the next failing check opens a new one)."""
    from apps.core.models import AuditLog

    alert = Alert.objects.filter(pk=pk, resolved_at__isnull=True).first()
    if alert is None:
        return Response({"detail": "No such open alert"}, status=status.HTTP_404_NOT_FOUND)
    alert.resolved_at = timezone.now()
    alert.save(update_fields=["resolved_at"])
    if catalog.EVENT_TYPES.get(alert.event_type) and catalog.get(alert.event_type).incident:
        resolve(alert.event_type, dedup_key=alert.key, message=f"Closed by hand by {request.user.username}")
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="alert_resolved", key=alert.key)
    return Response({"id": alert.pk, "resolved_at": alert.resolved_at})
