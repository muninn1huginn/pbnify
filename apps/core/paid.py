"""Guards for operations that spend real money. What was spent, and the monthly budgets: apps.costs.charges."""

from django.conf import settings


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
