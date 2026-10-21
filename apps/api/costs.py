"""The Costs page (admins): what the network costs every month, what was spent, what renews soon, the budgets.

Recurring cost is the servers' monthly price (from the hosting API where there is one, by hand for own servers)
and the domains' yearly renewal price (from the registrar's API, else the purchase price as an estimate).
One-off spend (domain purchases, renewals, new servers) comes from the audit log, the same journal the budgets
are enforced against (apps.core.paid). Sync reads the providers again: expiry, auto-renew, prices, charges.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from apps.core.models import ApiQuota, AuditLog
from apps.core.paid import SPEND_KINDS, month_spend
from apps.domains.models import Domain, Registrar
from apps.domains.sync import yearly
from apps.infra.billing import month_to_date_total
from apps.infra.models import HostingProvider, Server
from apps.sites.models import Site

from .permissions import IsAdmin

MONTHS = 12  # spend history shown
RENEWAL_DAYS = 90
REGISTERED = [Domain.Status.PURCHASED, Domain.Status.CONFIGURED, Domain.Status.LIVE]


def _money(v) -> str:
    return str((v or Decimal("0")).quantize(Decimal("0.01")))


def _month_starts(today: date, n: int) -> list[date]:
    out, y, m = [], today.year, today.month
    for _ in range(n):
        out.append(date(y, m, 1))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out[::-1]


def build() -> dict:
    now = timezone.now()
    today = timezone.localdate(now)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    servers = Server.objects.exclude(status=Server.Status.DELETED).select_related("provider").with_load()
    by_provider: dict[str, dict] = {}
    for s in servers:
        p = by_provider.setdefault(s.provider.name, {"provider": s.provider.name, "provider_id": s.provider_id,
                                                     "servers": 0, "sites": 0, "monthly": Decimal("0"),
                                                     "idle_servers": 0, "idle_monthly": Decimal("0")})  # fmt: skip
        p["servers"] += 1
        p["sites"] += s.site_count
        p["monthly"] += s.monthly_cost or 0
        if not s.site_count:
            p["idle_servers"] += 1
            p["idle_monthly"] += s.monthly_cost or 0
    providers = sorted(by_provider.values(), key=lambda p: (-p["monthly"], p["provider"]))
    servers_monthly = sum((p["monthly"] for p in providers), Decimal("0"))
    billed = month_to_date_total()
    idle_monthly = sum((p["idle_monthly"] for p in providers), Decimal("0"))
    live_sites = Site.objects.filter(status=Site.Status.LIVE).count()

    domains = list(Domain.objects.filter(status__in=REGISTERED).select_related("registrar"))
    per_year = {d.pk: yearly(d) for d in domains}
    yearly_domains = sum((v for v in per_year.values() if v is not None), Decimal("0"))
    due = sorted((d for d in domains if d.expires_at and d.expires_at <= today + timedelta(days=RENEWAL_DAYS)),
                 key=lambda d: d.expires_at)  # fmt: skip

    def renewal_price(d):
        return d.renewal_price if d.renewal_price is not None else d.purchase_price

    renewals = [
        {"name": d.name, "expires_at": d.expires_at, "days_left": (d.expires_at - today).days,
         "auto_renew": d.auto_renew, "registrar": str(d.registrar or ""),
         "price": _money(renewal_price(d)) if renewal_price(d) is not None else None,
         "years": d.renewal_years if d.renewal_price is not None else None,
         "price_source": "registrar" if d.renewal_price is not None else "purchase" if d.purchase_price else None,
         "synced_at": d.registrar_synced_at}
        for d in due
    ]  # fmt: skip
    # Every registered domain by expiry, with what keeps it: the whole list, not only the next 90 days.
    portfolio = [
        {"name": d.name, "expires_at": d.expires_at, "auto_renew": d.auto_renew, "registrar": str(d.registrar or ""),
         "yearly": _money(per_year[d.pk]) if per_year[d.pk] is not None else None,
         "price_source": "registrar" if d.renewal_price is not None else "purchase" if d.purchase_price else None,
         "synced_at": d.registrar_synced_at}
        for d in sorted(domains, key=lambda d: (d.expires_at is None, d.expires_at, d.name))
    ]  # fmt: skip

    def renewing(this_month: bool = False) -> Decimal:
        """What the auto-renewing domains in the list will cost (a domain renews at about its purchase price)."""
        return sum(
            (Decimal(r["price"]) for r in renewals if r["price"] and r["auto_renew"]
             and (not this_month or (r["expires_at"].year, r["expires_at"].month) == (today.year, today.month))),
            Decimal("0"),
        )  # fmt: skip

    renewals_total, renewals_this_month = renewing(), renewing(this_month=True)

    spend = AuditLog.objects.filter(kind__in=SPEND_KINDS, amount__isnull=False)
    starts = _month_starts(today, MONTHS)
    rows = (spend.filter(created_at__date__gte=starts[0]).annotate(m=TruncMonth("created_at"))
            .values("m", "details__bucket").annotate(s=Sum("amount")))  # fmt: skip
    history = {m: {} for m in starts}
    buckets: set[str] = set()
    for r in rows:
        m = r["m"].date() if hasattr(r["m"], "date") else r["m"]
        bucket = r["details__bucket"] or "other"
        buckets.add(bucket)
        history.setdefault(m, {})[bucket] = float(r["s"])
    spent_month = spend.filter(created_at__gte=month_start).aggregate(s=Sum("amount"))["s"] or Decimal("0")

    quotas = {q.bucket: q for q in ApiQuota.objects.all()}
    budget_buckets = sorted(set(quotas) | {"domains", "servers"} | buckets)
    budgets = [
        {"bucket": b, "spent": _money(month_spend(b)),
         "limit": _money(quotas[b].monthly_limit) if b in quotas else None}
        for b in budget_buckets
    ]  # fmt: skip
    recent = [
        {"id": a.pk, "at": a.created_at, "kind": a.kind, "kind_label": a.get_kind_display(), "object": a.object_repr,
         "amount": _money(a.amount), "currency": a.currency, "bucket": a.details.get("bucket", ""),
         "actor": a.actor_label}
        for a in spend.order_by("-created_at")[:25]
    ]  # fmt: skip
    return {
        "summary": {
            "monthly": _money(servers_monthly),
            "idle_monthly": _money(idle_monthly),
            "per_site": _money(servers_monthly / live_sites) if live_sites else None,
            "live_sites": live_sites,
            "spent_month": _money(spent_month),
            "forecast_month": _money(servers_monthly + spent_month + renewals_this_month),
            "domains_yearly": _money(yearly_domains),
            "domains_registered": len(domains),
            "domains_unpriced": sum(1 for v in per_year.values() if v is None),
            "domains_manual_renewal": sum(1 for d in domains if not d.auto_renew),
            "lapsing_90d": sum(1 for r in renewals if not r["auto_renew"]),
            "billed_month_to_date": _money(billed) if billed is not None else None,
            "renewals_90d": _money(renewals_total),
            "renewals_90d_count": sum(1 for r in renewals if r["auto_renew"]),
            "purchases": spend.count(),
        },
        "providers": [
            {**p, "monthly": _money(p["monthly"]), "idle_monthly": _money(p["idle_monthly"])} for p in providers
        ],
        "history": [{"month": m, "values": history.get(m, {})} for m in starts],
        "buckets": sorted(buckets),
        "budgets": budgets,
        "renewals": renewals,
        "domains": portfolio,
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
        "recent": recent,
    }


@api_view(["GET"])
@permission_classes([IsAdmin])
def costs(request):
    return Response(build())


@api_view(["POST"])
@permission_classes([IsAdmin])
def sync(request):
    """Read the registrars (expiry, auto-renew, renewal prices) and hosting accounts (charges, plan prices) now.
    Read-only at the providers; the same runs daily."""
    from apps.domains.sync import sync_all as sync_domains
    from apps.infra.billing import sync_all as sync_hosting

    sync_domains()
    sync_hosting()
    return Response(build())


@api_view(["PUT"])
@permission_classes([IsAdmin])
def budget(request, bucket: str):
    """{"limit": "50.00"} sets a monthly cap for the bucket; {"limit": null} removes it (no cap)."""
    if not bucket.replace("_", "").isalnum() or len(bucket) > 32:
        return Response({"detail": "Unknown budget"}, status=status.HTTP_400_BAD_REQUEST)
    limit = request.data.get("limit")
    old = ApiQuota.objects.filter(bucket=bucket).first()
    if limit in (None, ""):
        ApiQuota.objects.filter(bucket=bucket).delete()
        new = None
    else:
        try:
            new = Decimal(str(limit)).quantize(Decimal("0.01"))
        except ArithmeticError:
            return Response({"detail": "The limit is a sum of money"}, status=status.HTTP_400_BAD_REQUEST)
        if new < 0:
            return Response({"detail": "The limit cannot be negative"}, status=status.HTTP_400_BAD_REQUEST)
        ApiQuota.objects.update_or_create(bucket=bucket, defaults={"monthly_limit": new})
    new_limit = _money(new) if new is not None else None
    AuditLog.record(AuditLog.Kind.CONFIG, None, actor=request.user, action="budget_set", bucket=bucket,
                    old=_money(old.monthly_limit) if old else None, new=new_limit)  # fmt: skip
    return Response({"bucket": bucket, "limit": new_limit, "spent": _money(month_spend(bucket))})
