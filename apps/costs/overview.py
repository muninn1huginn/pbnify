"""The Costs dashboard: what is committed to (apps.costs.ledger) and what was spent (Charge), in one picture.

Two kinds of money, kept apart because they behave differently:
    recurring   servers and proxies a month, domains a year: the run-rate, the forecast
    usage       what was charged: purchases, new servers, Claude and DataForSEO calls (apps.costs.charges)

"API & generation" (Claude, DataForSEO) enters the monthly total at the pace of the last 30 days, the only honest
estimate of a cost that is paid per call.
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from apps.core.models import ApiQuota
from apps.domains.models import Registrar
from apps.infra.billing import month_to_date_total
from apps.infra.models import HostingProvider
from apps.sites.models import Site

from .charges import BUCKETS, limit, month_start, spent
from .ledger import domain_rows, money, proxy_rows, renewal_cost, server_rows
from .models import Charge
from .usage import by_kind

ZERO = Decimal("0")
HISTORY_MONTHS = 12
FORECAST_MONTHS = 12
USAGE_DAYS = 30
API_BUCKETS = (Charge.Bucket.CLAUDE, Charge.Bucket.DATAFORSEO)
PURCHASE_BUCKETS = (Charge.Bucket.DOMAINS, Charge.Bucket.SERVERS)
SHARED = "Shared (idle servers, proxies)"


def _months(start: date, n: int, step: int = 1) -> list[date]:
    """n first-of-month dates from `start`'s month, going forward (step 1) or back (step -1)."""
    out, y, m = [], start.year, start.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y + (m + step - 1) // 12, (m + step - 1) % 12 + 1)
    return out if step > 0 else out[::-1]


def _d(value) -> Decimal:
    return Decimal(value) if value is not None else ZERO


def _api_usage(since) -> dict:
    """Claude and DataForSEO since `since`: per bucket, per kind, per project, the sites that cost most."""
    rows = Charge.objects.filter(bucket__in=API_BUCKETS, at__gte=since)
    by_bucket = {b: ZERO for b in API_BUCKETS}
    for r in rows.values("bucket").annotate(s=Sum("amount")):
        by_bucket[r["bucket"]] = r["s"]
    by_project = {r["project_id"]: r["s"] for r in rows.values("project_id").annotate(s=Sum("amount"))}
    per_site: dict[int | None, dict] = {}
    for r in rows.values("site_id", "label", "project__name", "bucket").annotate(s=Sum("amount")):
        label = r["label"] if r["site_id"] else "Not tied to a site"
        row = per_site.setdefault(r["site_id"], {"site_id": r["site_id"], "label": label, "project": r["project__name"],
                                                 "claude": ZERO, "dataforseo": ZERO})  # fmt: skip
        row[r["bucket"]] += r["s"]
    top = sorted(per_site.values(), key=lambda r: -(r["claude"] + r["dataforseo"]))[:10]
    return {
        "by_bucket": by_bucket,
        "kinds": by_kind(rows),
        "by_project": by_project,
        "top_sites": [
            {
                **r,
                "claude": money(r["claude"]),
                "dataforseo": money(r["dataforseo"]),
                "total": money(r["claude"] + r["dataforseo"]),
            }
            for r in top
        ],  # fmt: skip
        "estimated": rows.filter(estimate=True).exists(),
    }


def build(today: date | None = None) -> dict:
    today = today or timezone.localdate()
    now = timezone.now()
    servers = server_rows()
    domains = [r for r in domain_rows(today) if r["registered"]]
    proxies = [r for r in proxy_rows() if r["is_active"]]

    servers_monthly = sum((_d(r["monthly_cost"]) for r in servers), ZERO)
    proxies_monthly = sum((_d(r["monthly_cost"]) for r in proxies), ZERO)
    domains_yearly = sum((_d(r["yearly_cost"]) for r in domains), ZERO)
    run_rate = servers_monthly + proxies_monthly + domains_yearly / 12
    api = _api_usage(now - timedelta(days=USAGE_DAYS))
    api_30d = sum(api["by_bucket"].values(), ZERO)
    total_monthly = run_rate + api_30d
    live_sites = Site.objects.filter(status=Site.Status.LIVE).count()
    this_month = {b: spent(b) for b in BUCKETS}
    billed = month_to_date_total()

    # --- by provider and by project (allocation) -------------------------------------------------------------
    by_provider: dict[str, dict] = {}
    blank = {"sites": 0, "servers": ZERO, "domains": ZERO, "api": ZERO, "id": None}
    by_project: dict[str, dict] = defaultdict(lambda: dict(blank))
    for r in servers:
        cost = _d(r["monthly_cost"])
        p = by_provider.setdefault(r["provider"], {"provider": r["provider"], "provider_id": r["provider_id"],
                                                   "servers": 0, "sites": 0, "monthly": ZERO, "idle_servers": 0,
                                                   "idle_monthly": ZERO})  # fmt: skip
        p["servers"] += 1
        p["sites"] += r["sites"]
        p["monthly"] += cost
        if r["idle"]:
            p["idle_servers"] += 1
            p["idle_monthly"] += cost
            by_project[SHARED]["servers"] += cost
        for proj in r["projects"]:
            row = by_project[proj["name"]]
            row["id"] = proj["id"]
            row["sites"] += proj["sites"]
            row["servers"] += cost * proj["sites"] / r["sites"]
    by_project[SHARED]["servers"] += proxies_monthly
    for r in domains:
        row = by_project[r["project"] or "—"]
        row["id"] = row["id"] or r["project_id"]
        row["domains"] += _d(r["yearly_cost"]) / 12
    names = dict(by_project_names(api["by_project"]))
    for project_id, amount in api["by_project"].items():
        row = by_project[names.get(project_id, "—")]
        row["id"] = row["id"] or project_id
        row["api"] += amount
    if not any(by_project[SHARED].values()):
        del by_project[SHARED]
    projects = sorted(
        ({"project": name, "project_id": v["id"], "sites": v["sites"], "servers_monthly": money(v["servers"]),
          "domains_monthly": money(v["domains"]), "api_30d": money(v["api"]),
          "monthly": money(v["servers"] + v["domains"] + v["api"]),
          "per_site": money((v["servers"] + v["domains"] + v["api"]) / v["sites"]) if v["sites"] else None,
          "share_pct": round(float((v["servers"] + v["domains"] + v["api"]) / total_monthly * 100), 1)
          if total_monthly else None}
         for name, v in by_project.items()),
        key=lambda p: -Decimal(p["monthly"]),
    )  # fmt: skip

    # --- the next 12 months: servers and proxies recur, each domain renews in the month it expires, the API at
    # the last 30 days' pace ------------------------------------------------------------------------------------
    months = _months(today, FORECAST_MONTHS)
    committed, at_risk = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    for r in domains:
        cost = renewal_cost(r)
        if r["expires_at"] and cost is not None and r["expires_at"] >= today:
            month = r["expires_at"].replace(day=1)
            (committed if r["auto_renew"] else at_risk)[month] += cost
    infra = servers_monthly + proxies_monthly
    forecast = [{"month": m, "servers": money(infra), "domains_auto": money(committed[m]),
                 "domains_manual": money(at_risk[m]), "api": money(api_30d),
                 "total": money(infra + committed[m] + at_risk[m] + api_30d)}
                for m in months]  # fmt: skip

    # --- what was charged, month by month, by budget bucket ---------------------------------------------------
    starts = _months(today, HISTORY_MONTHS, step=-1)
    history: dict[date, dict] = {m: {} for m in starts}
    buckets: set[str] = set()
    for r in (Charge.objects.filter(at__date__gte=starts[0]).annotate(m=TruncMonth("at"))
              .values("m", "bucket").annotate(s=Sum("amount"))):  # fmt: skip
        m = r["m"].date() if hasattr(r["m"], "date") else r["m"]
        buckets.add(r["bucket"])
        history.setdefault(m, {})[r["bucket"]] = float(r["s"])
    quotas = set(ApiQuota.objects.values_list("bucket", flat=True))
    budgets = [{"bucket": b, "label": Charge.Bucket(b).label if b in BUCKETS else b,
                "spent": money(this_month.get(b, spent(b))), "limit": money(limit(b))}
               for b in [*BUCKETS, *sorted(quotas - set(BUCKETS))]]  # fmt: skip
    recent = [{"id": c.pk, "at": c.at, "bucket": c.bucket, "kind": c.kind, "label": c.label, "amount": money(c.amount),
               "currency": c.currency, "site_id": c.site_id}
              for c in Charge.objects.filter(bucket__in=PURCHASE_BUCKETS)[:50]]  # fmt: skip

    lapsing = sorted((r for r in domains if r["lapsing"]), key=lambda r: r["expires_at"])
    year_ahead = sum((Decimal(f["total"]) for f in forecast), ZERO)
    return {
        "today": today,
        "summary": {
            "total_monthly": money(total_monthly),
            "run_rate_monthly": money(run_rate),
            "servers_monthly": money(servers_monthly),
            "proxies_monthly": money(proxies_monthly),
            "domains_monthly": money(domains_yearly / 12),
            "domains_yearly": money(domains_yearly),
            "api_30d": money(api_30d),
            "annual": money(total_monthly * 12),
            "next_12_months": money(year_ahead),
            "at_risk_12_months": money(sum(at_risk.values(), ZERO)),
            "live_sites": live_sites,
            "per_live_site": money(total_monthly / live_sites) if live_sites else None,
            "servers": len(servers),
            "proxies": len(proxies),
            "idle_servers": sum(1 for r in servers if r["idle"]),
            "idle_monthly": money(sum((_d(r["monthly_cost"]) for r in servers if r["idle"]), ZERO)),
            "domains": len(domains),
            "spent_month": money(sum(this_month.values(), ZERO)),
            "spent_month_by_bucket": {b: money(v) for b, v in this_month.items()},
            "billed_month_to_date": money(billed) if billed is not None else None,
        },
        "quality": {
            "unpriced_servers": [r["name"] for r in servers if r["unpriced"]],
            "unpriced_proxies": [r["name"] for r in proxies if r["unpriced"]],
            "unpriced_domains": sum(1 for r in domains if r["yearly_cost"] is None),
            "estimated_domains": sum(1 for r in domains if r["price_source"] == "purchase"),
            "never_synced_domains": sum(1 for r in domains if r["synced_at"] is None and r["registrar"]),
            "at_risk_domains": [r["name"] for r in domains if r["health"] == "critical"],
            "unchecked_domains": sum(1 for r in domains if not r["health_checked_at"]),
        },
        "providers": [
            {**p, "monthly": money(p["monthly"]), "idle_monthly": money(p["idle_monthly"])}
            for p in sorted(by_provider.values(), key=lambda p: (-p["monthly"], p["provider"]))
        ],  # fmt: skip
        "proxies": proxies,
        "projects": projects,
        "top_servers": sorted(servers, key=lambda r: -_d(r["monthly_cost"]))[:5],
        "api": {
            "days": USAGE_DAYS,
            "by_bucket": {b: money(v) for b, v in api["by_bucket"].items()},
            "this_month": {b: money(this_month[b]) for b in API_BUCKETS},
            "kinds": api["kinds"],
            "top_sites": api["top_sites"],
            "estimated": api["estimated"],
        },
        "forecast": forecast,
        "history": [{"month": m, "values": history.get(m, {})} for m in starts],
        "buckets": sorted(buckets),
        "budgets": budgets,
        "lapsing": [
            {
                k: r[k]
                for k in (
                    "id",
                    "name",
                    "registrar",
                    "project",
                    "expires_at",
                    "days_left",
                    "renewal_price",
                    "renewal_years",
                    "purchase_price",
                )
            }
            for r in lapsing
        ],  # fmt: skip
        "recent": recent,
        "month_start": month_start(),
        "sync": {
            "registrars": [
                {"id": r.pk, "name": r.name, "api_type": r.api_type, **r.last_sync}
                for r in Registrar.objects.filter(is_active=True)
            ],
            "hosting": [
                {"id": p.pk, "name": p.name, "api_type": p.api_type, **p.billing}
                for p in HostingProvider.objects.filter(is_active=True).exclude(api_type="manual")
            ],
        },
    }


def by_project_names(project_ids) -> list[tuple[int | None, str]]:
    from apps.projects.models import Project

    ids = [i for i in project_ids if i is not None]
    return [*Project.objects.filter(pk__in=ids).values_list("pk", "name"), (None, "—")]
