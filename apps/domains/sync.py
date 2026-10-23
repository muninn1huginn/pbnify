"""Expiry, auto-renew and renewal price of every domain, read from the registrars' APIs.

Only reads: nothing is renewed, bought or switched. Domains the platform tracks are updated; domains in the
account the platform does not know are listed in the result, not imported. Runs daily and from Costs.
"""

import logging
from decimal import Decimal

from django.utils import timezone

from apps.core.http import ProviderError
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.notifications.events import emit, resolve

from .models import Domain, Registrar

log = logging.getLogger(__name__)


def yearly(domain) -> Decimal | None:
    """What keeping the domain costs a year: the registrar's renewal price, else the purchase price."""
    if domain.renewal_price is not None and domain.renewal_years:
        return domain.renewal_price / domain.renewal_years
    return domain.purchase_price


def sync_registrar(registrar: Registrar) -> dict:
    now = timezone.now()
    result = {"synced_at": now.isoformat(), "ok": False}
    try:
        portfolio = registrar.adapter().portfolio()
    except NotImplementedError as exc:
        result.update(error=str(exc), unsupported=True)
    except (ProviderError, RateLimited, KeyError) as exc:
        result["error"] = (f"missing credential {exc}" if isinstance(exc, KeyError) else str(exc))[:500]
    except Exception as exc:  # noqa: BLE001 - network errors etc. belong in the result, not in a crashed sync
        log.exception("domain sync of %s failed", registrar)
        result["error"] = f"{type(exc).__name__}: {exc}"[:500]
    else:
        remote = {d.name: d for d in portfolio}
        changes, updated = [], 0
        tracked = Domain.objects.filter(registrar=registrar)
        for domain in tracked.filter(name__in=remote):
            d = remote[domain.name]
            new = {"expires_at": d.expires_at or domain.expires_at,
                   "auto_renew": domain.auto_renew if d.auto_renew is None else d.auto_renew,
                   "renewal_price": d.renewal_price, "renewal_years": d.renewal_years,
                   "renewal_currency": d.currency}  # fmt: skip
            diff = {k: [str(getattr(domain, k)), str(v)] for k, v in new.items() if getattr(domain, k) != v}
            for k, v in new.items():
                setattr(domain, k, v)
            domain.registrar_synced_at = now
            domain.save(update_fields=[*new, "registrar_synced_at", "updated_at"])
            updated += 1
            if diff:
                changes.append({"domain": domain.name, **diff})
        result.update(
            ok=True,
            in_account=len(remote),
            updated=updated,
            changed=len(changes),
            not_in_platform=sorted(set(remote) - set(tracked.values_list("name", flat=True)))[:200],
            missing_at_registrar=sorted(tracked.exclude(name__in=remote).values_list("name", flat=True))[:200],
        )
        if changes:
            AuditLog.record(AuditLog.Kind.CONFIG, registrar, action="domains_synced", changes=changes[:200])
    registrar.last_sync = result
    registrar.save(update_fields=["last_sync", "updated_at"])
    if result["ok"]:
        resolve("domains.sync_failed", obj=registrar)
    elif not result.get("unsupported"):
        emit("domains.sync_failed", obj=registrar, title=f"Registrar sync failed: {registrar.name}",
             message=result.get("error", ""))  # fmt: skip
    return result


def sync_all() -> dict:
    return {r.name: sync_registrar(r) for r in Registrar.objects.filter(is_active=True)}
