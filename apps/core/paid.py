"""Guards for operations that spend real money."""

from decimal import Decimal

from django.conf import settings
from django.db.models import Sum
from django.utils import timezone

from .models import ApiQuota, AuditLog


class PaidOperationBlocked(Exception):
    """Raised when a real paid call is attempted without explicit enablement/approval."""


def ensure_paid_allowed(provider, what: str) -> None:
    """Fake providers are always allowed; real ones need the global flag AND the provider flag."""
    if getattr(provider, "is_fake", False):
        return
    if not settings.PAID_OPERATIONS_ENABLED:
        raise PaidOperationBlocked(f"{what}: PAID_OPERATIONS_ENABLED=false — real paid operations are disabled")
    if not getattr(provider, "paid_operations_enabled", False):
        raise PaidOperationBlocked(f"{what}: paid operations are not enabled for provider {provider}")


SPEND_KINDS = (AuditLog.Kind.PURCHASE, AuditLog.Kind.RENEWAL, AuditLog.Kind.SERVER_CREATE)


def month_spend(bucket: str) -> Decimal:
    start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = AuditLog.objects.filter(kind__in=SPEND_KINDS, created_at__gte=start, details__bucket=bucket).aggregate(
        s=Sum("amount")
    )["s"]
    return total or Decimal("0")


def ensure_budget(bucket: str, amount: Decimal) -> None:
    quota = ApiQuota.objects.filter(bucket=bucket).first()
    if quota and month_spend(bucket) + amount > quota.monthly_limit:
        message = f"Budget '{bucket}' exhausted: {month_spend(bucket)} + {amount} > {quota.monthly_limit}"
        from apps.notifications.events import emit  # the app sits above core: imported when needed

        # One per bucket a month: every refused purchase after the first is a repeat of the same problem.
        emit("billing.budget_exceeded", obj=quota, title=f"Budget '{bucket}' exhausted: a purchase was refused",
             message=message, dedup_key=f"billing.budget_exceeded:{bucket}:{timezone.now():%Y-%m}")  # fmt: skip
        raise PaidOperationBlocked(message)
