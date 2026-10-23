"""The Usage tab: one month of charges, per site (every bucket a column) and per kind of work."""

from datetime import date
from decimal import Decimal

from django.db.models import Count, Min, Sum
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


def month_usage(month: date | None = None) -> dict:
    month = (month or timezone.localdate()).replace(day=1)
    rows = Charge.objects.filter(at__date__gte=month, at__date__lt=_next(month))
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
    return {
        "month": month,
        "months": months or [month],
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
