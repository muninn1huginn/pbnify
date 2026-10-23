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


@api_view(["GET"])
@permission_classes([IsAdmin])
def domains(request):
    """Every domain on the platform, with expiry, auto-renew and what keeping it costs."""
    rows = ledger.domain_rows()
    registered = [r for r in rows if r["registered"]]
    totals = {"domains": len(rows), "registered": len(registered), "yearly_cost": _sum(registered, "yearly_cost"),
              "lapsing": sum(1 for r in rows if r["lapsing"]),
              "at_risk": sum(1 for r in rows if r["health"] == "critical")}  # fmt: skip
    return Response({"rows": rows, "totals": totals})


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
