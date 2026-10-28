"""The Costs page (admins): Overview (apps.costs.overview), Usage (apps.costs.usage: what was charged), Servers and
Domains (apps.costs.ledger rows: what is committed to).

Every row a tab lists comes from the ledger or the charges, so what the page shows, totals and exports to CSV is
one thing.
"""

from datetime import date
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from apps.core.models import ApiQuota, AuditLog
from apps.core.paid import PaidOperationBlocked
from apps.costs import ledger
from apps.costs.charges import BUCKETS, spent
from apps.costs.overview import build
from apps.costs.usage import month_usage
from apps.domains import renewal
from apps.domains.models import Domain

from .export import csv_response
from .permissions import Heavy, IsAdmin


def _money(v) -> str:
    return str((v or Decimal("0")).quantize(Decimal("0.01")))


def _sum(rows, key) -> str:
    return _money(sum((Decimal(r[key]) for r in rows if r[key] is not None), Decimal("0")))


@api_view(["GET"])
@permission_classes([IsAdmin])
def costs(request):
    return Response(build())


@api_view(["GET"])
@permission_classes([IsAdmin])
def usage(request):
    """?month=2026-10: that month's charges per site and per kind of work (default: this month)."""
    month = None
    if request.query_params.get("month"):
        try:
            month = date.fromisoformat(f"{request.query_params['month'][:7]}-01")
        except ValueError:
            return Response({"detail": "month is YYYY-MM"}, status=status.HTTP_400_BAD_REQUEST)
    return Response(month_usage(month))


@api_view(["GET"])
@permission_classes([IsAdmin])
def servers(request):
    """Every server of every project, with its cost, load and the projects whose sites it carries."""
    rows = ledger.server_rows()
    return Response({"rows": rows, "totals": {"servers": len(rows), "sites": sum(r["sites"] for r in rows),
                                              "monthly_cost": _sum(rows, "monthly_cost")}})  # fmt: skip


DOMAIN_PAGE = 50
DOMAIN_PAGE_MAX = 1000  # "Select the lapsing ones" takes every match at once


def _health_matches(row: dict, wanted: str) -> bool:
    if wanted == "unchecked":
        return row["registered"] and not row["health"]
    if wanted == "critical":
        return row["health"] == "critical"
    return row["health"] in ("critical", "warning")  # "problems"


def _domain_filter(rows: list[dict], p) -> list[dict]:
    """The Domains tab's filters (?q, status=registered|all|<status>, registrar, project, auto_renew=on|off,
    expiring=<days>, unpriced, lapsing, renewable, health=problems|critical|unchecked); none given: every row."""
    q, state, expiring = p.get("q", "").strip().lower(), p.get("status", "all"), p.get("expiring", "")
    checks = []
    if state == "registered":
        checks.append(lambda r: r["registered"])
    elif state != "all":
        checks.append(lambda r: r["status"] == state)
    for key in ("registrar", "project"):
        if p.get(key):
            checks.append(lambda r, k=f"{key}_id", v=p[key]: str(r[k]) == v)
    if p.get("auto_renew") in ("on", "off"):
        checks.append(lambda r, on=p["auto_renew"] == "on": r["auto_renew"] == on)
    if expiring.isdigit():
        checks.append(lambda r, n=int(expiring): r["days_left"] is not None and 0 <= r["days_left"] <= n)
    if p.get("unpriced") == "1":
        checks.append(lambda r: r["yearly_cost"] is None)
    if p.get("lapsing") == "1":
        checks.append(lambda r: r["lapsing"])
    if p.get("renewable") == "1":
        checks.append(lambda r: r["can_renew"])
    if p.get("health"):
        checks.append(lambda r, h=p["health"]: _health_matches(r, h))
    if q:
        checks.append(lambda r: q in f"{r['name']} {r['project'] or ''} {r['server'] or ''}".lower())
    return [r for r in rows if all(check(r) for check in checks)]


DOMAIN_SORTS = {"name": "name", "registrar": "registrar", "status": "status", "site": "site_status",
                "health": "health", "expires_at": "expires_at", "auto_renew": "auto_renew",
                "yearly_cost": "yearly_cost", "purchase_price": "purchase_price", "synced_at": "synced_at"}  # fmt: skip
MONEY_SORTS = {"yearly_cost", "purchase_price"}


def _domain_sort(rows: list[dict], p) -> list[dict]:
    """?sort=<column>&desc=1, as the table sorted them in the browser: empty values last either way."""
    sort = p.get("sort", "expires_at")
    field = DOMAIN_SORTS.get(sort, "expires_at")
    key = (lambda r: Decimal(r[field])) if field in MONEY_SORTS else (lambda r: r[field])
    empty = [r for r in rows if r[field] in (None, "")]
    full = sorted((r for r in rows if r[field] not in (None, "")), key=key, reverse=p.get("desc") == "1")
    return full + empty


def _domain_options(rows: list[dict]) -> dict:
    """What the filters offer: the registrars, projects and statuses of every domain, not only the shown ones."""

    def pairs(key):
        seen = {r[f"{key}_id"]: r[key] or "" for r in rows if r[f"{key}_id"] is not None}
        return sorted(({"value": str(k), "label": v} for k, v in seen.items()), key=lambda o: o["label"].lower())

    return {"registrars": pairs("registrar"), "projects": pairs("project"),
            "statuses": sorted({r["status"] for r in rows})}  # fmt: skip


@api_view(["GET"])
@permission_classes([IsAdmin])
def domains(request):
    """One page of the platform's domains with expiry, auto-renew and what keeping them costs (filters:
    _domain_filter, order: _domain_sort, ?page, ?page_size). `totals` are over every domain, `matching` over the
    filtered ones, all pages."""
    p = request.query_params
    rows = ledger.domain_rows()
    registered = [r for r in rows if r["registered"]]
    totals = {"domains": len(rows), "registered": len(registered), "yearly_cost": _sum(registered, "yearly_cost"),
              "lapsing": sum(1 for r in rows if r["lapsing"]),
              "at_risk": sum(1 for r in rows if r["health"] == "critical")}  # fmt: skip
    found = _domain_sort(_domain_filter(rows, p), p)
    size = min(int(p.get("page_size", "")), DOMAIN_PAGE_MAX) if p.get("page_size", "").isdigit() else 0
    size = size or DOMAIN_PAGE
    pages = max(1, -(-len(found) // size))
    page = min(int(p["page"]), pages) if p.get("page", "").isdigit() and int(p["page"]) > 0 else 1
    matching = {"domains": len(found),
                "auto_renew_off": sum(1 for r in found if r["registered"] and not r["auto_renew"]),
                "yearly_cost": _sum(found, "yearly_cost"), "purchase_price": _sum(found, "purchase_price"),
                "lapsing_renewable": sum(1 for r in found if r["lapsing"] and r["can_renew"])}  # fmt: skip
    at_risk = [{"id": r["id"], "name": r["name"], "health_problems": r["health_problems"]}
               for r in rows if r["health"] == "critical"][:8]  # fmt: skip
    return Response({"rows": found[(page - 1) * size : page * size], "count": len(found), "page": page,
                     "page_size": size, "totals": totals, "matching": matching, "at_risk": at_risk,
                     "options": _domain_options(rows)})  # fmt: skip


@api_view(["GET"])
@permission_classes([IsAdmin])
@throttle_classes([Heavy])
def domains_export(request):
    """The Domains tab as CSV with the same filters and order: every matching domain, not only the page."""
    rows = _domain_sort(_domain_filter(ledger.domain_rows(), request.query_params), request.query_params)
    columns = [
        ("Domain", lambda r: r["name"]), ("Project", lambda r: r["project"]), ("Registrar", lambda r: r["registrar"]),
        ("Status", lambda r: r["status"]), ("Health", lambda r: r["health"]),
        ("Health problems", lambda r: "; ".join(p["message"] for p in r["health_problems"])),
        ("Site status", lambda r: r["site_status"]), ("Server", lambda r: r["server"]),
        ("Expires", lambda r: r["expires_at"]), ("Days left", lambda r: r["days_left"]),
        ("Auto-renew", lambda r: r["auto_renew"]), ("Per year", lambda r: r["yearly_cost"]),
        ("Renewal price", lambda r: r["renewal_price"] or r["purchase_price"]),
        ("Renewal years", lambda r: r["renewal_years"]), ("Price from", lambda r: r["price_source"]),
        ("Bought for", lambda r: r["purchase_price"]), ("Bought on", lambda r: r["purchased_at"]),
        ("Synced at", lambda r: r["synced_at"]),
    ]  # fmt: skip
    return csv_response("domains-costs", columns, rows)


# --- Domain Health & Renewal: actions on the rows of the Domains tab ------------------------------------------------


def _guarded(fn):
    try:
        return fn()
    except PermissionDenied as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_403_FORBIDDEN)
    except (ValidationError, PaidOperationBlocked) as exc:
        detail = " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)


def _years(request) -> int:
    years = request.data.get("years", 1)
    if not isinstance(years, int):
        raise ValidationError("years is a whole number")
    return years


@api_view(["POST"])
@permission_classes([IsAdmin])
def domain_renew(request, pk: int):
    """{"years": 1}: renew at the registrar (a job; paid: PAID_OPERATIONS_ENABLED, the registrar's switch, budget)."""
    domain = get_object_or_404(Domain.objects.select_related("registrar"), pk=pk)
    return _guarded(lambda: Response({"job": renewal.start_renewal(domain, _years(request), request.user).pk}))


@api_view(["POST"])
@permission_classes([IsAdmin])
def domains_renew(request):
    """{"ids": [...], "years": 1}: renew several (one job each); the ones refused say why, the rest go ahead."""
    ids = request.data.get("ids") or []
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids) or not 0 < len(ids) <= 200:
        return Response({"detail": "ids: 1 to 200 domain ids"}, status=status.HTTP_400_BAD_REQUEST)
    try:
        years = _years(request)
    except ValidationError as exc:
        return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
    jobs, refused = {}, {}
    for domain in Domain.objects.filter(pk__in=ids).select_related("registrar"):
        try:
            jobs[domain.name] = renewal.start_renewal(domain, years, request.user).pk
        except (ValidationError, PaidOperationBlocked, PermissionDenied) as exc:
            refused[domain.name] = " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
    return Response({"jobs": jobs, "refused": refused})


@api_view(["POST"])
@permission_classes([IsAdmin])
def domain_auto_renew(request, pk: int):
    """{"on": true}: switch auto-renew at the registrar (free), where its API can."""
    domain = get_object_or_404(Domain.objects.select_related("registrar"), pk=pk)
    on = request.data.get("on")
    if not isinstance(on, bool):
        return Response({"detail": "on is true or false"}, status=status.HTTP_400_BAD_REQUEST)
    return _guarded(lambda: Response({"auto_renew": renewal.set_auto_renew(domain, on, request.user).auto_renew}))


@api_view(["POST"])
@permission_classes([IsAdmin])
@throttle_classes([Heavy])
def domains_check(request):
    """{"ids": [...]}: ask the registry about these domains now (up to 50); without ids, every domain in the
    background (the daily check, started now)."""
    from apps.domains import health
    from apps.domains.tasks import check_domain_health

    ids = request.data.get("ids")
    if not ids:
        check_domain_health.delay()
        return Response({"started": True})
    if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids) or len(ids) > 50:
        return Response({"detail": "ids: up to 50 domain ids"}, status=status.HTTP_400_BAD_REQUEST)
    return Response({"health": {d.name: health.check(d) for d in Domain.objects.filter(pk__in=ids)}})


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
    if bucket not in BUCKETS:
        return Response({"detail": f"Budgets: {', '.join(BUCKETS)}"}, status=status.HTTP_400_BAD_REQUEST)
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
    return Response({"bucket": bucket, "limit": new_limit, "spent": _money(spent(bucket))})
