"""Data for the operator dashboard: KPIs against the previous period, daily series, what needs attention."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import accumulate

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db.models import Count, Exists, OuterRef, Q
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.core.models import ApiQuota, AuditLog, Job
from apps.core.paid import month_spend
from apps.domains.models import Domain
from apps.infra.models import Server
from apps.monitoring.models import Alert, DailySiteStat
from apps.monitoring.stats import SUMS, figures, totals
from apps.sites.models import Site
from apps.wayback.models import WaybackSnapshotPlan

PERIODS = (7, 30, 90)
SITES_DOWN_SHOWN = 50  # the rest are on Monitoring (state=down)


def _days(start: date, n: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


def _midnight(day: date) -> datetime:
    """The local day's start as an aware datetime: compared with a column as is, so its index is used (a
    `__date` lookup wraps the column in a function and scans the table)."""
    return timezone.make_aware(datetime.combine(day, time.min))


def _uptime(stats) -> dict:
    agg = totals(stats)
    return {
        "checks": agg["n"],
        "uptime_pct": round(100 * agg["ok"] / agg["n"], 2) if agg["n"] else None,
        "avg_response_ms": round(agg["ms"]) if agg["ms"] is not None else None,
    }


def _jobs(qs) -> dict:
    agg = qs.aggregate(ok=Count("id", filter=Q(status=Job.Status.SUCCEEDED)),
                       failed=Count("id", filter=Q(status=Job.Status.FAILED)))  # fmt: skip
    done = agg["ok"] + agg["failed"]
    return {**agg, "success_pct": round(100 * agg["ok"] / done, 1) if done else None}


def _unresolved_failures(jobs, since, limit=8) -> list[Job]:
    """Recent failed jobs that still matter: not fixed by a later successful run of the same job on the same
    object, and whose object (site, server...) still exists."""
    fixed = Job.objects.filter(content_type=OuterRef("content_type"), object_id=OuterRef("object_id"),
                               job_type=OuterRef("job_type"), status=Job.Status.SUCCEEDED,
                               created_at__gt=OuterRef("created_at"))  # fmt: skip
    failed = (jobs.filter(status=Job.Status.FAILED, finished_at__gte=since).exclude(Exists(fixed))
              .select_related("content_type").order_by("-finished_at"))  # fmt: skip
    return [j for j in failed[:50] if j.target is not None][:limit]


def cached_build(days: int, user, project: int | None) -> dict:
    """build(), kept DASHBOARD_CACHE_SECONDS: every open Dashboard asks every 30 s and the answer is ~30 queries.
    Admins see the same platform, so they share one entry; an operator's is their own."""
    from apps.projects.access import is_admin

    ttl = settings.DASHBOARD_CACHE_SECONDS
    if not ttl:
        return build(days, user, project)
    key = f"dashboard:{'admin' if is_admin(user) else user.pk}:{project or ''}:{days}"
    data = cache.get(key)
    if data is None:
        data = build(days, user, project)
        cache.set(key, data, ttl)
    return data


def build(days: int, user=None, project: int | None = None) -> dict:
    """Admins see the whole platform; an operator sees their projects' sites, domains and jobs only, and none
    of the infrastructure, money and security sections. With a project, the sites, domains and jobs are that
    project's; infrastructure stays platform-wide."""
    from apps.projects.access import domains_for, is_admin, jobs_for, jobs_on, sites_for

    admin = user is None or is_admin(user)
    all_sites = Site.objects.all() if admin else sites_for(user)
    all_domains = Domain.objects.all() if admin else domains_for(user)
    all_jobs = Job.objects.all() if admin else jobs_for(user)
    stats = DailySiteStat.objects.all() if admin else DailySiteStat.objects.filter(site__in=all_sites)
    if project is not None:
        all_sites = all_sites.filter(domain__project_id=project)
        all_domains = all_domains.filter(project_id=project)
        all_jobs = jobs_on(all_sites, all_domains)
        stats = DailySiteStat.objects.filter(site__in=all_sites)
    days = days if days in PERIODS else 30
    now = timezone.now()
    today = timezone.localdate(now)  # days are local (TIME_ZONE), as TruncDate and DailySiteStat count them
    start = today - timedelta(days=days - 1)
    prev_start = start - timedelta(days=days)
    dates = _days(start, days)
    since, since_prev = _midnight(start), _midnight(prev_start)

    # --- daily series ---------------------------------------------------------------------------
    jobs_rows = (
        all_jobs.filter(finished_at__gte=since, status__in=[Job.Status.SUCCEEDED, Job.Status.FAILED])
        .annotate(d=TruncDate("finished_at")).values("d", "status").annotate(n=Count("id"))
    )  # fmt: skip
    jobs_by_day = {(r["d"], r["status"]): r["n"] for r in jobs_rows}
    checks_by_day = {r["day"]: figures(r) for r in stats.filter(day__gte=start).values("day").annotate(**SUMS)
                     .order_by()}  # fmt: skip
    # Live sites per day: those live before the window, plus the ones that went live each day (summed in SQL).
    live = all_sites.filter(status=Site.Status.LIVE, went_live_at__isnull=False)
    live_before = live.filter(went_live_at__lt=since).count()
    went_live_on = dict(live.filter(went_live_at__gte=since).annotate(d=TruncDate("went_live_at")).order_by()
                        .values("d").annotate(n=Count("id")).values_list("d", "n"))  # fmt: skip
    live_by_day = list(accumulate(went_live_on.get(d, 0) for d in dates))
    daily = []
    for i, d in enumerate(dates):
        c = checks_by_day.get(d)
        daily.append({
            "date": d.isoformat(),
            "jobs_succeeded": jobs_by_day.get((d, Job.Status.SUCCEEDED), 0),
            "jobs_failed": jobs_by_day.get((d, Job.Status.FAILED), 0),
            "uptime_pct": round(100 * c["ok"] / c["n"], 2) if c and c["n"] else None,
            "avg_response_ms": round(c["ms"]) if c and c["ms"] is not None else None,
            "sites_live": live_before + live_by_day[i],
        })  # fmt: skip

    # --- KPIs, this period vs the one before ------------------------------------------------------
    period = Q(day__gte=start)
    before = Q(day__gte=prev_start, day__lt=start)
    jobs_now = all_jobs.filter(finished_at__gte=since)
    jobs_before = all_jobs.filter(finished_at__gte=since_prev, finished_at__lt=since)
    sites_live = all_sites.filter(status=Site.Status.LIVE)
    kpis = {
        "sites_live": sites_live.count(),
        "sites_total": all_sites.count(),
        "went_live": sites_live.filter(went_live_at__gte=since).count(),
        "went_live_before": sites_live.filter(went_live_at__gte=since_prev, went_live_at__lt=since).count(),
        "uptime": _uptime(stats.filter(period)),
        "uptime_before": _uptime(stats.filter(before)),
        "jobs": _jobs(jobs_now),
        "jobs_before": _jobs(jobs_before),
        "jobs_active": all_jobs.filter(status__in=[Job.Status.RUNNING, Job.Status.PENDING]).count(),
        "jobs_waiting": all_jobs.filter(status=Job.Status.WAITING).count(),
    }

    # --- what needs a person ----------------------------------------------------------------------
    servers = Server.objects.exclude(status=Server.Status.DELETED).select_related("provider").with_load()
    servers = list(servers) if admin else []
    soon = today + timedelta(days=30)
    attention = {
        "alerts": [
            {"severity": a.severity, "message": a.message, "opened_at": a.opened_at}
            for a in (Alert.objects.filter(resolved_at__isnull=True) if admin else Alert.objects.none())[:10]
        ],  # fmt: skip
        "sites_down": [
            {"id": s.id, "domain": s.domain.name, "problems": (s.last_health or {}).get("problems", [])}
            for s in sites_live.filter(last_health__ok=False)
            .select_related("domain")
            .only("last_health", "domain__name")
            .order_by("domain__name")[:SITES_DOWN_SHOWN]
        ],  # fmt: skip
        "sites_down_total": sites_live.filter(last_health__ok=False).count(),
        "domains_expiring": [
            {
                "name": d.name,
                "expires_at": d.expires_at,
                "days_left": (d.expires_at - today).days,
                "site_id": getattr(getattr(d, "site", None), "id", None),
            }
            for d in all_domains.filter(expires_at__lte=soon).select_related("site").order_by("expires_at")[:10]
        ],  # fmt: skip
        "reviews": [
            {"site_id": p.site_id, "domain": p.site.domain.name}
            for p in WaybackSnapshotPlan.objects.filter(
                review_status="needs_review", site__in=all_sites
            ).select_related("site__domain")[:10]
        ],  # fmt: skip
        "failed_jobs": [
            {"id": j.id, "job_type": j.job_type, "object": j.object_repr, "error": (j.error or "")[:160]}
            for j in _unresolved_failures(all_jobs, now - timedelta(hours=24))
        ],  # fmt: skip
        "servers_insecure": [
            {
                "name": s.name,
                "failing": [c["label"] for c in s.security.get("checks", []) if not c.get("ok")]
                or [s.security.get("error", "")],
            }
            for s in servers
            if s.security and s.security.get("ok") is False
        ],  # fmt: skip
    }

    # --- infrastructure, money, security ----------------------------------------------------------
    staff = get_user_model().objects.filter(is_active=True, is_staff=True)
    with_2fa = staff.filter(otp__confirmed_at__isnull=False).count()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    buckets = {q.bucket: q.monthly_limit for q in ApiQuota.objects.all()}
    spent_buckets = set(
        AuditLog.objects.filter(created_at__gte=month_start, amount__isnull=False)
        .exclude(details__bucket=None).values_list("details__bucket", flat=True)
    )  # fmt: skip
    return {
        "days": days,
        "daily": daily,
        "kpis": kpis,
        "attention": attention,
        "sites_by_status": dict(all_sites.order_by().values_list("status").annotate(n=Count("id"))),
        "domains_by_status": dict(all_domains.order_by().values_list("status").annotate(n=Count("id"))),
        "servers": [
            {
                "id": s.id,
                "name": s.name,
                "provider": s.provider.name,
                "status": s.status,
                "sites": s.site_count,
                "capacity": s.capacity,
                "monthly_cost": str(s.monthly_cost),
                "security_ok": (s.security or {}).get("ok"),
                "tunnel": s.uses_tunnel,
            }
            for s in servers
        ],  # fmt: skip
        "monthly_cost": str(sum((s.monthly_cost for s in servers), Decimal("0"))),
        "spend": [
            {"bucket": b, "spent": str(month_spend(b)), "limit": str(buckets[b]) if b in buckets else None}
            for b in sorted(set(buckets) | spent_buckets)
            if admin
        ],  # fmt: skip
        "is_admin": admin,
        "security": None
        if not admin
        else {
            "operators": staff.count(),
            "operators_2fa": with_2fa,
            "servers": len(servers),
            "servers_audit_ok": sum(1 for s in servers if (s.security or {}).get("ok")),
        },
        "recent_jobs": [
            {
                "id": j.id,
                "job_type": j.job_type,
                "status": j.status,
                "object": j.object_repr,
                "created_at": j.created_at,
            }
            for j in all_jobs.order_by("-created_at")[:8]
        ],  # fmt: skip
    }
