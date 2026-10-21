"""Uptime figures from DailySiteStat, the same way for Dashboard and Monitoring."""

from django.db.models import Sum

SUMS = {"n": Sum("checks"), "ok": Sum("ok"), "ms_sum": Sum("response_ms_sum"), "ms_count": Sum("response_ms_count")}


def figures(row: dict) -> dict:
    """{n, ok, ms} from a row of SUMS (any of them may be None when nothing was checked)."""
    n, ms_count = row.get("n") or 0, row.get("ms_count") or 0
    return {"n": n, "ok": row.get("ok") or 0, "ms": (row.get("ms_sum") or 0) / ms_count if ms_count else None}


def totals(stats) -> dict:
    return figures(stats.aggregate(**SUMS))
