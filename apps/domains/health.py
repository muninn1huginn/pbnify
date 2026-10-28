"""Is each registered domain safe: the registry's view (RDAP) against what the platform expects.

    check(domain) → the domain's health {state, problems, statuses, nameservers, registry_expires_at, checked_at}
    check_all()   hourly, the domains due (about daily each); a domain at risk is an incident until it is well

States: "critical" (the domain stops working or is about to be lost: a hold, redemption, pending delete, expired,
gone from the registry, delegated elsewhere than its DNS zone), "warning" (lapsing, unlocked for transfer, the
registry's expiry differs from the registrar's), "ok", "unknown" (the registry could not be asked).

Expiry and renewal are not re-derived here: Domain.lapsing / Domain.expired are the one definition (Costs reads
the same), and the registrar's own data stays apps.domains.sync's.
"""

import logging
import time
from datetime import timedelta

from django.db.models import Q
from django.db.models.fields.json import KT
from django.utils import timezone

from apps.core.ratelimit import RateLimited
from apps.notifications.events import emit, resolve

from .models import Domain
from .rdap import RdapUnavailable, lookup

log = logging.getLogger(__name__)

CRITICAL_STATUSES = {
    "client hold": "the registrar put the domain on hold: it does not resolve",
    "server hold": "the registry put the domain on hold: it does not resolve",
    "redemption period": "the domain expired and is in redemption: restoring it costs extra, then it is lost",
    "pending delete": "the domain is being deleted by the registry",
    "pending restore": "a restore from redemption is pending",
    "inactive": "the domain has no delegation",
}
TRANSFER_LOCK = "client transfer prohibited"
EXPIRY_TOLERANCE_DAYS = 2  # registries and registrars round expiry to their own day boundaries


def _problem(code: str, severity: str, message: str) -> dict:
    return {"code": code, "severity": severity, "message": message}


def assess(domain: Domain, rdap) -> list[dict]:
    """The problems of a domain, from the registry's answer (None: not asked) and the platform's own data."""
    problems = []
    today = timezone.localdate()
    if domain.expired(today):
        problems.append(_problem("expired", "critical", f"expired on {domain.expires_at}"
                                 + (": auto-renew did not renew it" if domain.auto_renew else "")))  # fmt: skip
    elif domain.lapsing(today):
        problems.append(_problem("lapsing", "warning", f"auto-renew is off and it expires on {domain.expires_at}"))
    if rdap is None:
        return problems
    if not rdap.found:
        problems.append(_problem("not_registered", "critical", "the registry does not know the domain"))
        return problems
    for status, why in CRITICAL_STATUSES.items():
        if status in rdap.statuses:
            problems.append(_problem(status.replace(" ", "_"), "critical", why))
    expected = sorted(ns.lower().rstrip(".") for ns in domain.nameservers or [])
    if expected and rdap.nameservers and rdap.nameservers != expected:
        problems.append(_problem("nameservers", "critical", f"delegated to {', '.join(rdap.nameservers)}, "
                                 f"not to its DNS zone ({', '.join(expected)})"))  # fmt: skip
    if TRANSFER_LOCK not in rdap.statuses:
        problems.append(_problem("unlocked", "warning", "no transfer lock: anyone with the auth code can move it"))
    drift = abs((rdap.expires_at - domain.expires_at).days) if rdap.expires_at and domain.expires_at else 0
    if drift > EXPIRY_TOLERANCE_DAYS:
        problems.append(_problem("expiry_mismatch", "warning", f"the registry says it expires on {rdap.expires_at}, "
                                 f"the registrar on {domain.expires_at}: run Sync"))  # fmt: skip
    return problems


def check(domain: Domain) -> dict:
    try:
        rdap, error = lookup(domain.name), ""
    except RdapUnavailable as exc:
        rdap, error = None, str(exc)[:300]
    problems = assess(domain, rdap)
    severities = {p["severity"] for p in problems}
    state = "critical" if "critical" in severities else "warning" if severities else "unknown" if error else "ok"
    health = {
        "state": state,
        "problems": problems,
        "statuses": rdap.statuses if rdap else [],
        "nameservers": rdap.nameservers if rdap else [],
        "registry_expires_at": rdap.expires_at.isoformat() if rdap and rdap.expires_at else None,
        "error": error,
        "checked_at": timezone.now().isoformat(),
    }
    Domain.objects.filter(pk=domain.pk).update(health=health)
    domain.health = health
    _notify(domain, health)
    return health


def _notify(domain: Domain, health: dict) -> None:
    critical = [p["message"] for p in health["problems"] if p["severity"] == "critical"]
    if critical:
        emit("domains.at_risk", obj=domain, title=f"Domain at risk: {domain.name}", message="; ".join(critical))
    elif health["state"] != "unknown":  # not asked: neither at risk nor known to be well
        resolve("domains.at_risk", obj=domain)


CHECK_EVERY = timedelta(hours=20)  # a domain is checked about daily; hourly runs pick the ones due
RUN_SECONDS = 45 * 60  # a run ends within the hour: the broker hands a task unfinished after an hour to another worker
RUN_MOST = 60 * 45  # what one run can ask RDAP for


def check_all(budget: float = RUN_SECONDS) -> dict:
    """Hourly: the registered domains not checked for CHECK_EVERY, the longest unchecked first, for at most `budget`
    seconds. RDAP allows 60 a minute (shared): a run waits for the next minute, never skips a domain for it (raising
    RateLimited, every domain after the first 60 went unchecked). 20 000 domains are ~900 an hour."""
    stop = time.monotonic() + budget
    counts: dict[str, int] = {}
    cutoff = (timezone.now() - CHECK_EVERY).isoformat()
    checked = KT("health__checked_at")
    due = Domain.objects.filter(status__in=Domain.REGISTERED).filter(
        Q(health__checked_at__isnull=True) | Q(health__checked_at__lt=cutoff))  # fmt: skip
    for domain in list(due.order_by(checked.asc(nulls_first=True), "name")[:RUN_MOST]):
        state = None
        while state is None:
            if time.monotonic() >= stop:
                counts["left"] = due.count()
                return counts
            try:
                state = check(domain)["state"]
            except RateLimited as exc:
                time.sleep(min(exc.retry_after, max(0.0, stop - time.monotonic())) + 0.1)
            except Exception:  # noqa: BLE001 - one domain's surprise never stops the others
                log.exception("health check of %s failed", domain)
                state = "unknown"
        counts[state] = counts.get(state, 0) + 1
    return counts
