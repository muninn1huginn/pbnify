"""The Usage tab: one month of charges, per site (every bucket a column) and per kind of work."""

from datetime import date
from decimal import Decimal

from django.db.models import Count, Min, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from .charges import BUCKETS
from .ledger import money
from .models import Charge

ZERO = Decimal("0")


def by_kind(charges) -> list[dict]:
    """What the money went on: per bucket and kind of work (blueprint, page, serp…), the costliest first."""
    rows = charges.values("bucket", "kind").annotate(n=Count("id"), s=Sum("amount")).order_by("-s")
    return [{"bucket": r["bucket"], "kind": r["kind"], "calls": r["n"], "amount": money(r["s"])} for r in rows]


def _next(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def month_usage(month: date | None = None, *, months: list[date] | None = None) -> dict:
    """The charges of one month, or of several together (`months`: summed, per site and per kind)."""
    chosen = sorted({m.replace(day=1) for m in months or []}, reverse=True) or [
        (month or timezone.localdate()).replace(day=1)]  # fmt: skip
    month = chosen[0]
    within = Q()
    for m in chosen:
        within |= Q(at__date__gte=m, at__date__lt=_next(m))
    rows = Charge.objects.filter(within)
    sites: dict[int | None, dict] = {}
    for r in rows.values("site_id", "label", "project_id", "project__name", "bucket").annotate(
        s=Sum("amount"), n=Count("id")
    ):
        key = r["site_id"]
        row = sites.setdefault(key, {"site_id": key, "site": r["label"] if key else "Not tied to a site",
                                     "project_id": r["project_id"], "project": r["project__name"], "calls": 0,
                                     **{b: ZERO for b in BUCKETS}})  # fmt: skip
        row[r["bucket"]] += r["s"]
        row["calls"] += r["n"]
    out = []
    for row in sites.values():
        total = sum((row[b] for b in BUCKETS), ZERO)
        out.append({**row, **{b: money(row[b]) for b in BUCKETS}, "total": money(total)})
    out.sort(key=lambda r: -Decimal(r["total"]))
    totals = {b: ZERO for b in BUCKETS}
    for r in rows.values("bucket").annotate(s=Sum("amount")):
        totals[r["bucket"]] = r["s"]
    first = Charge.objects.aggregate(m=Min("at"))["m"]
    months, m = [], timezone.localdate().replace(day=1)
    while first and m >= first.date().replace(day=1) and len(months) < 36:
        months.append(m)
        m = date(m.year - (m.month == 1), (m.month - 2) % 12 + 1, 1)
    by_month = Charge.objects.annotate(m=TruncMonth("at")).values("m").annotate(s=Sum("amount"))
    per_month = {r["m"].date() if hasattr(r["m"], "date") else r["m"]: r["s"] for r in by_month}
    return {
        "month": month,
        "selected": chosen,
        "months": months or [month],
        # what each month charged in all: the picker shows it, and an empty month points at the last that was not
        "month_totals": {m.isoformat(): money(per_month.get(m, ZERO)) for m in months or [month]},
        "buckets": [{"value": b.value, "label": b.label} for b in Charge.Bucket],
        "rows": out,
        "kinds": by_kind(rows),
        "totals": {
            **{b: money(v) for b, v in totals.items()},
            "total": money(sum(totals.values(), ZERO)),
            "calls": rows.count(),
        },  # fmt: skip
        "estimated": rows.filter(estimate=True).exists(),
    }
