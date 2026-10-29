"""Renewing a domain and switching its auto-renew, at its registrar. Admins only; real money goes through the same
guards as a purchase: PAID_OPERATIONS_ENABLED and the registrar's own switch, the monthly "domains" budget, a
Charge (apps.costs) and an AuditLog entry.

A renewal is a job ("renew_domain"): the registrar call is retried like any step and logged, and a batch of
domains is a batch of jobs. Its charge is keyed by the expiry it moved, so a retried step never pays twice.
"""

from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from apps.core.jobs import StepContext, create_job, register_pipeline
from apps.core.models import AuditLog
from apps.core.paid import ensure_paid_allowed
from apps.core.tasks import enqueue_job
from apps.costs.charges import charge, ensure_budget
from apps.notifications.events import emit
from apps.projects.access import is_admin

from .models import Domain

MAX_YEARS = 10


def price_of(domain: Domain, years: int) -> Decimal:
    """What renewing for `years` costs: the registrar's renewal price (per its period), else the purchase price."""
    if domain.renewal_price is not None and domain.renewal_years:
        return (domain.renewal_price / domain.renewal_years * years).quantize(Decimal("0.01"))
    if domain.purchase_price is not None:
        return domain.purchase_price * years
    raise ValidationError(f"{domain.name}: no renewal price known: run Sync with the registrar first")


def _check(domain: Domain, user) -> None:
    if not is_admin(user):
        raise PermissionDenied("Only admins renew domains")
    if not domain.registered or domain.registrar is None:
        raise ValidationError(f"{domain.name} is not a registered domain at one of our registrars")


def start_renewal(domain: Domain, years: int, user):
    """Queue the renewal (after the checks a person must see at once: rights, price, budget, paid switches)."""
    _check(domain, user)
    if not 1 <= years <= MAX_YEARS:
        raise ValidationError(f"Renew for 1 to {MAX_YEARS} years")
    ensure_paid_allowed(domain.registrar, f"Renewal of {domain.name}")
    ensure_budget("domains", price_of(domain, years))
    job = create_job("renew_domain", domain, user=user, params={"years": years})
    enqueue_job(job, queue="provisioning")
    return job


def renew_step(ctx: StepContext) -> dict:
    domain = Domain.objects.select_related("registrar").get(pk=ctx.job.object_id)
    years = int(ctx.job.params.get("years", 1))
    before = domain.expires_at
    price = price_of(domain, years)
    ensure_paid_allowed(domain.registrar, f"Renewal of {domain.name}")
    ensure_budget("domains", price)
    info = domain.registrar.adapter().renew(domain.name, years=years)
    domain.expires_at = info.expires_at or domain.expires_at
    if info.auto_renew is not None:
        domain.auto_renew = info.auto_renew
    domain.registrar_synced_at = timezone.now()
    domain.save(update_fields=["expires_at", "auto_renew", "registrar_synced_at", "updated_at"])
    charge("domains", "renewal", price, ref=f"domain:{domain.pk}:renew:{before}:{years}", domain=domain,
           registrar=domain.registrar.name, years=years, expires_at=str(domain.expires_at))  # fmt: skip
    AuditLog.record(AuditLog.Kind.RENEWAL, domain, actor=ctx.job.started_by, amount=price, bucket="domains",
                    years=years, expires_before=str(before), expires_after=str(domain.expires_at))  # fmt: skip
    emit("domains.renewed", obj=domain, title=f"Domain renewed: {domain.name}",
         message=f"{years} year(s), {price} USD; expires on {domain.expires_at}")  # fmt: skip
    ctx.log(f"{domain.name} renewed for {years} year(s): expires on {domain.expires_at}")
    return {"expires_at": str(domain.expires_at), "price": str(price)}


@register_pipeline("renew_domain", not_resumed=("renew",))  # a second run pays again
def renew_steps():
    return [("renew", renew_step)]


def set_auto_renew(domain: Domain, on: bool, user) -> Domain:
    """Switch auto-renew at the registrar (free); the registrar's answer is what the platform then shows."""
    _check(domain, user)
    try:
        domain.registrar.adapter().set_auto_renew(domain.name, on)
    except NotImplementedError as exc:
        raise ValidationError(str(exc) or f"{domain.registrar.name}: switch auto-renew in its panel") from exc
    domain.auto_renew = on
    domain.registrar_synced_at = timezone.now()
    domain.save(update_fields=["auto_renew", "registrar_synced_at", "updated_at"])
    AuditLog.record(AuditLog.Kind.CONFIG, domain, actor=user, action="domain_auto_renew", on=on)
    return domain
