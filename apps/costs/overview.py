"""The Costs dashboard, computed from the ledger rows (see the package docstring for the allocation model)."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from apps.core.models import ApiQuota, AuditLog
from apps.core.paid import SPEND_KINDS, month_spend
from apps.domains.models import Registrar
from apps.infra.billing import month_to_date_total
from apps.infra.models import HostingProvider
from apps.sites.models import Site

from .ledger import domain_rows, money, renewal_cost, server_rows

ZERO = Decimal("0")
HISTORY_MONTHS = 12
FORECAST_MONTHS = 12
UNALLOCATED = "Unallocated (servers without sites)"
LAPSING_FIELDS = ("id", "name", "registrar", "project", "expires_at", "days_left", "renewal_price", "renewal_years",
                  "purchase_price")  # fmt: skip


def _months(start: date, n: int, step: int = 1) -> list[date]:
    """n first-of-month dates from `start`'s month, going forward (step 1) or back (step -1)."""
    out, y, m = [], start.year, start.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y + (m + step - 1) // 12, (m + step - 1) % 12 + 1)
    return out if step > 0 else out[::-1]


def _d(value) -> Decimal:
    return Decimal(value) if value is not None else ZERO


def build(today: date | None = None) -> dict:
    today = today or timezone.localdate()
    servers = server_rows()
    domains = [r for r in domain_rows(today) if r["registered"]]

    servers_monthly = sum((_d(r["monthly_cost"]) for r in servers), ZERO)
    domains_yearly = sum((_d(r["yearly_cost"]) for r in domains), ZERO)
    run_rate = servers_monthly + domains_yearly / 12
    live_sites = Site.objects.filter(status=Site.Status.LIVE).count()
    this_month = AuditLog.objects.filter(kind__in=SPEND_KINDS, amount__isnull=False,
                                         created_at__date__gte=today.replace(day=1))  # fmt: skip
    spent_month = this_month.aggregate(s=Sum("amount"))["s"]
    billed = month_to_date_total()

    # --- by provider and by project (allocation) -------------------------------------------------------------
    by_provider: dict[str, dict] = {}
    by_project: dict[str, dict] = defaultdict(lambda: {"sites": 0, "servers": ZERO, "domains": ZERO, "id": None})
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
            by_project[UNALLOCATED]["servers"] += cost
        for proj in r["projects"]:
            row = by_project[proj["name"]]
            row["id"] = proj["id"]
            row["sites"] += proj["sites"]
            row["servers"] += cost * proj["sites"] / r["sites"]
    for r in domains:
        row = by_project[r["project"] or "—"]
        row["id"] = row["id"] or r["project_id"]
        row["domains"] += _d(r["yearly_cost"]) / 12
    projects = sorted(
        ({"project": name, "project_id": v["id"], "sites": v["sites"], "servers_monthly": money(v["servers"]),
          "domains_monthly": money(v["domains"]), "monthly": money(v["servers"] + v["domains"]),
          "per_site": money((v["servers"] + v["domains"]) / v["sites"]) if v["sites"] else None,
          "share_pct": round(float((v["servers"] + v["domains"]) / run_rate * 100), 1) if run_rate else None}
         for name, v in by_project.items()),
        key=lambda p: -Decimal(p["monthly"]),
    )  # fmt: skip

    # --- the next 12 months: servers recur, each domain renews in the month it expires -----------------------
    months = _months(today, FORECAST_MONTHS)
    committed, at_risk = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    for r in domains:
        cost = renewal_cost(r)
        if r["expires_at"] and cost is not None and r["expires_at"] >= today:
            month = r["expires_at"].replace(day=1)
            (committed if r["auto_renew"] else at_risk)[month] += cost
    forecast = [{"month": m, "servers": money(servers_monthly), "domains_auto": money(committed[m]),
                 "domains_manual": money(at_risk[m]), "total": money(servers_monthly + committed[m] + at_risk[m])}
                for m in months]  # fmt: skip

    # --- what was bought, month by month, by budget bucket ----------------------------------------------------
    starts = _months(today, HISTORY_MONTHS, step=-1)
    spend = AuditLog.objects.filter(kind__in=SPEND_KINDS, amount__isnull=False)
    history: dict[date, dict] = {m: {} for m in starts}
    buckets: set[str] = set()
    for r in (spend.filter(created_at__date__gte=starts[0]).annotate(m=TruncMonth("created_at"))
              .values("m", "details__bucket").annotate(s=Sum("amount"))):  # fmt: skip
        m = r["m"].date() if hasattr(r["m"], "date") else r["m"]
        bucket = r["details__bucket"] or "other"
        buckets.add(bucket)
        history.setdefault(m, {})[bucket] = float(r["s"])
    quotas = {q.bucket: q for q in ApiQuota.objects.all()}
    budgets = [{"bucket": b, "spent": money(month_spend(b)),
                "limit": money(quotas[b].monthly_limit) if b in quotas else None}
               for b in sorted(set(quotas) | {"domains", "servers"} | buckets)]  # fmt: skip
    recent = [{"id": a.pk, "at": a.created_at, "kind": a.kind, "kind_label": a.get_kind_display(),
               "object": a.object_repr, "amount": money(a.amount), "currency": a.currency,
               "bucket": a.details.get("bucket", ""), "actor": a.actor_label}
              for a in spend.order_by("-created_at")[:50]]  # fmt: skip

    lapsing = sorted((r for r in domains if r["lapsing"]), key=lambda r: r["expires_at"])
    year_ahead = sum((Decimal(f["total"]) for f in forecast), ZERO)
    return {
        "today": today,
        "summary": {
            "run_rate_monthly": money(run_rate),
            "servers_monthly": money(servers_monthly),
            "domains_monthly": money(domains_yearly / 12),
            "domains_yearly": money(domains_yearly),
            "annual": money(run_rate * 12),
            "next_12_months": money(year_ahead),
            "at_risk_12_months": money(sum(at_risk.values(), ZERO)),
            "live_sites": live_sites,
            "per_live_site": money(run_rate / live_sites) if live_sites else None,
            "servers": len(servers),
            "idle_servers": sum(1 for r in servers if r["idle"]),
            "idle_monthly": money(sum((_d(r["monthly_cost"]) for r in servers if r["idle"]), ZERO)),
            "domains": len(domains),
            "spent_month": money(spent_month or ZERO),
            "billed_month_to_date": money(billed) if billed is not None else None,
        },
        "quality": {
            "unpriced_servers": [r["name"] for r in servers if r["unpriced"]],
            "unpriced_domains": sum(1 for r in domains if r["yearly_cost"] is None),
            "estimated_domains": sum(1 for r in domains if r["price_source"] == "purchase"),
            "never_synced_domains": sum(1 for r in domains if r["synced_at"] is None and r["registrar"]),
        },
        "providers": [
            {**p, "monthly": money(p["monthly"]), "idle_monthly": money(p["idle_monthly"])}
            for p in sorted(by_provider.values(), key=lambda p: (-p["monthly"], p["provider"]))
        ],  # fmt: skip
        "projects": projects,
        "top_servers": sorted(servers, key=lambda r: -_d(r["monthly_cost"]))[:5],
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
