"""Data for the operator dashboard: KPIs against the previous period, daily series, what needs attention."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from itertools import accumulate

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Exists, OuterRef, Q, Subquery, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

from apps.core.models import ApiQuota, Job
from apps.costs.charges import spent as month_spend
from apps.costs.models import Charge
from apps.domains.models import Domain
from apps.infra.models import Server
from apps.monitoring.models import Alert, DailySiteStat
from apps.monitoring.stats import SUMS, figures, totals
from apps.notifications.events import open_incidents
from apps.sites.models import Site
from apps.traffic import report as traffic_report
from apps.traffic.models import TrafficDay
from apps.wayback.models import WaybackSnapshotPlan

PERIODS = (7, 30, 90)
SITES_DOWN_SHOWN = 50  # the rest are on Monitoring (state=down)
SERVERS_SHOWN = 8  # the rest are on Servers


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


def _traffic(days_qs, period: Q, before: Q, days: int) -> dict:
    """Page views, visitors a day and verified Googlebot, this period and the one before (apps.traffic)."""
    agg = days_qs.aggregate(
        views_now=Sum("pageviews", filter=period), people_now=Sum("visitors", filter=period),
        views_before=Sum("pageviews", filter=before), people_before=Sum("visitors", filter=before),
        gb_now=Sum("googlebot", filter=period), gb_before=Sum("googlebot", filter=before),
    )  # fmt: skip
    return {"pageviews": agg["views_now"] or 0, "pageviews_before": agg["views_before"] or 0,
            "visitors_per_day": round((agg["people_now"] or 0) / days),
            "visitors_per_day_before": round((agg["people_before"] or 0) / days),
            "googlebot": agg["gb_now"] or 0, "googlebot_before": agg["gb_before"] or 0}  # fmt: skip


def _traffic_days(sites, everything: bool, since: date):
    """The two periods' days only, in the WHERE (the FILTERs alone summed every stored day: 2.7 s at 20 000 sites);
    an operator's sites as ids, as Monitoring's: the planner misjudges their scope's subquery and read every day."""
    days = TrafficDay.objects.all() if everything else TrafficDay.objects.filter(
        site_id__in=list(sites.values_list("pk", flat=True)))  # fmt: skip
    return days.filter(day__gte=since)


SLOW_CACHE_SECONDS = 600  # the parts that move hourly or slower: movers and the index


def _slow(key: str, compute):
    """A part of the Dashboard kept longer than the page (DASHBOARD_CACHE_SECONDS): its data changes once an hour
    (traffic) or a week (index checks), and it reads weeks of rows. Not kept when the page is not (tests)."""
    if not settings.DASHBOARD_CACHE_SECONDS:
        return compute()
    data = cache.get(key)
    if data is None:
        data = compute()
        cache.set(key, data, SLOW_CACHE_SECONDS)
    return data


def _index(sites) -> dict:
    """Pages in Google: each site's latest successful index check, summed (one query, through (site, -checked_at))."""
    from apps.indexing.models import IndexCheck

    latest = (IndexCheck.objects.filter(site=OuterRef("pk")).exclude(state=IndexCheck.State.FAILED)
              .order_by("-checked_at").values("pages_indexed")[:1])  # fmt: skip
    agg = sites.annotate(indexed=Subquery(latest)).aggregate(
        pages=Sum("indexed"), checked=Count("id", filter=Q(indexed__isnull=False)),
        in_google=Count("id", filter=Q(indexed__gt=0)),
    )  # fmt: skip
    return {"pages": agg["pages"] or 0, "sites_checked": agg["checked"], "sites_in_google": agg["in_google"]}


def _unresolved_failures(jobs, since, limit=8) -> list[Job]:
    """Recent failed jobs that still matter: not dismissed, not fixed by a later successful run of the same job on
    the same object, and whose object (site, server...) still exists and still needs it (a skipped post does not:
    the target's failures_moot)."""
    fixed = Job.objects.filter(content_type=OuterRef("content_type"), object_id=OuterRef("object_id"),
                               job_type=OuterRef("job_type"), status=Job.Status.SUCCEEDED,
                               created_at__gt=OuterRef("created_at"))  # fmt: skip
    failed = (jobs.filter(status=Job.Status.FAILED, finished_at__gte=since, dismissed_at=None).exclude(Exists(fixed))
              .select_related("content_type").order_by("-finished_at"))  # fmt: skip
    return [j for j in failed[:50] if j.target is not None and not getattr(j.target, "failures_moot", False)][:limit]


GENERATION = "dashboard:generation"


def forget_cached() -> None:
    """Every cached Dashboard is stale: what an operator just did (a failure dismissed) shows on the next ask."""
    cache.set(GENERATION, timezone.now().timestamp(), None)


def cached_build(days: int, user, project: int | None) -> dict:
    """build(), kept DASHBOARD_CACHE_SECONDS: every open Dashboard asks every 30 s and the answer is ~30 queries.
    Admins see the same platform, so they share one entry; an operator's is their own."""
    from apps.projects.access import is_admin

    ttl = settings.DASHBOARD_CACHE_SECONDS
    if not ttl:
        return build(days, user, project)
    key = f"dashboard:{cache.get(GENERATION, 0)}:{'admin' if is_admin(user) else user.pk}:{project or ''}:{days}"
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
    scope = f"{'admin' if admin else user.pk}:{project or ''}"  # the slow parts' cache key
    now = timezone.now()
    today = timezone.localdate(now)  # days are local (TIME_ZONE), as TruncDate and DailySiteStat count them
    start = today - timedelta(days=days - 1)
    prev_start = start - timedelta(days=days)
    dates = _days(start, days)
    since, since_prev = _midnight(start), _midnight(prev_start)

    # --- daily series ---------------------------------------------------------------------------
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
        "traffic": _slow(
            f"dashboard:traffic:{scope}:{days}",
            lambda: _traffic(_traffic_days(all_sites, admin and project is None, prev_start), period, before, days),
        ),
        "index": _slow(f"dashboard:index:{scope}", lambda: _index(all_sites.filter(status=Site.Status.LIVE))),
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
        # the daily look's open incidents (apps.traffic.alerts): cheap here, and the same as what was notified
        "googlebot_gone": [
            {"id": s.pk, "domain": s.domain.name}
            for s in all_sites.filter(pk__in=list(open_incidents("traffic.googlebot_gone", dismissed=False)))
            .select_related("domain")
            .only("domain__name")
            .order_by("domain__name")[:SITES_DOWN_SHOWN]
        ],  # fmt: skip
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

    # --- infrastructure, money ------------------------------------------------------------------------
    # the busiest servers (a failing audit first); the totals are every server's: 400 rows were the whole page
    shown = sorted(
        servers, key=lambda s: ((s.security or {}).get("ok") is not False, -s.site_count / max(s.capacity, 1))
    )
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    buckets = {q.bucket: q.monthly_limit for q in ApiQuota.objects.all()}
    spent_buckets = set(Charge.objects.filter(at__gte=month_start).values_list("bucket", flat=True).distinct())
    return {
        "days": days,
        "daily": daily,
        "traffic_daily": [{**d, "date": d["date"].isoformat()} for d in traffic_report.by_day(all_sites, dates)],
        "movers": _slow(f"dashboard:movers:{scope}", lambda: traffic_report.movers(all_sites, today)),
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
            for s in shown[:SERVERS_SHOWN]
        ],  # fmt: skip
        "server_totals": {
            "servers": len(servers),
            "sites": sum(s.site_count for s in servers),
            "capacity": sum(s.capacity for s in servers),
        },
        "monthly_cost": str(sum((s.monthly_cost for s in servers), Decimal("0"))),
        "spend": [
            {"bucket": b, "spent": str(month_spend(b)), "limit": str(buckets[b]) if b in buckets else None}
            for b in sorted(set(buckets) | spent_buckets)
            if admin
        ],  # fmt: skip
        "is_admin": admin,
        "recent_jobs": [
            {
                "id": j.id,
                "job_type": j.job_type,
                "status": j.status,
                "object": j.object_repr,
                "created_at": j.created_at,
            }
            for j in all_jobs.order_by("-created_at")[:5]
        ],  # fmt: skip
    }
