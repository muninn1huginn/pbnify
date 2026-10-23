"""Recording what is spent, and the monthly budgets that hold it back.

    charge("claude", "page", usd, ref=key, site=run.site, estimate=True)   # after the provider billed it
    ensure_budget("domains", price)                                          # before a paid call: may refuse
    spent("claude"), limit("claude")                                         # this month, the cap (None: none)

Every paid call goes through charge(); the ref makes it idempotent, so a retried step or a re-run job that finds
the work already paid for records nothing new.
"""

import uuid
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from apps.core.models import ApiQuota
from apps.core.paid import PaidOperationBlocked
from apps.sites.models import Site

from .models import Charge

BUCKETS = [b.value for b in Charge.Bucket]


def month_start(now=None):
    return (now or timezone.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def new_ref(prefix: str) -> str:
    """A ref for a call with no natural key (it is never retried as the same call)."""
    return f"{prefix}:{uuid.uuid4().hex}"


def charge(bucket: str, kind: str, amount, *, ref: str, site=None, domain=None, label: str = "",
           estimate: bool = False, at=None, **details) -> Charge:  # fmt: skip
    """Record a sum spent (once per ref). The site is the domain's if it has one; the project is the domain's,
    as it is now."""
    if bucket not in BUCKETS:
        raise ValueError(f"Unknown budget bucket: {bucket}")
    domain = domain or (site.domain if site is not None else None)
    if site is None and domain is not None:
        site = Site.objects.filter(domain=domain).first()
    row, _ = Charge.objects.get_or_create(
        ref=ref,
        defaults={
            "bucket": bucket, "kind": kind, "amount": Decimal(amount), "estimate": estimate,
            "at": at or timezone.now(), "site": site, "project_id": getattr(domain, "project_id", None),
            "label": (label or (domain.name if domain is not None else ""))[:255], "details": details,
        },
    )  # fmt: skip
    return row


def spent(bucket: str, since=None) -> Decimal:
    """What the bucket has spent this month (or since `since`)."""
    total = Charge.objects.filter(bucket=bucket, at__gte=since or month_start()).aggregate(s=Sum("amount"))["s"]
    return total or Decimal("0")


def limit(bucket: str) -> Decimal | None:
    quota = ApiQuota.objects.filter(bucket=bucket).first()
    return quota.monthly_limit if quota else None


def ensure_budget(bucket: str, amount) -> None:
    """Refuse a paid call that would take the bucket past its monthly cap (no cap: always allowed)."""
    cap = limit(bucket)
    if cap is None:
        return
    used = spent(bucket)
    if used + Decimal(amount) <= cap:
        return
    message = f"Budget '{bucket}' exhausted: {used:.2f} spent + {Decimal(amount):.2f} > {cap}"
    from apps.notifications.events import emit  # notifications sit above costs: imported when needed

    # One per bucket a month: every refused call after the first is a repeat of the same problem.
    quota = ApiQuota.objects.get(bucket=bucket)
    emit("billing.budget_exceeded", obj=quota, title=f"Budget '{bucket}' exhausted: a paid call was refused",
         message=message, dedup_key=f"billing.budget_exceeded:{bucket}:{timezone.now():%Y-%m}")  # fmt: skip
    raise PaidOperationBlocked(message)
