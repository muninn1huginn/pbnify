"""The domains in a registrar account that a new site can go on: for the domain field of a new site.

Read from the registrar's API (adapter.account_domains), kept ACCOUNT_CACHE seconds per account so typing in the
field does not call the registrar each time. What a person is shown: the names without a site on the platform, and
of those the platform already tracks, only the ones in projects they may see.
"""

from django.core.cache import cache

from apps.core.http import ProviderError
from apps.core.ratelimit import RateLimited
from apps.projects.access import domains_for

from .models import Domain, Registrar

ACCOUNT_CACHE = 300
LIMIT = 5000  # a whole account, for Add domains


def _key(registrar: Registrar) -> str:
    return f"registrar-account-domains:{registrar.pk}"


def account_names(registrar: Registrar, *, fresh: bool = False) -> list[str]:
    """The account's domain names, sorted. Raises NotImplementedError (no listing in its API), ProviderError,
    RateLimited, KeyError (a credential missing)."""
    if not fresh and (names := cache.get(_key(registrar))) is not None:
        return names
    names = sorted({n.strip().lower().rstrip(".") for n in registrar.adapter().account_domains() if n})
    cache.set(_key(registrar), names, ACCOUNT_CACHE)
    return names


def free_domains(registrar: Registrar, user, *, q: str = "", fresh: bool = False) -> dict:
    """{"domains": [{"name", "on_platform"}], "supported", "error"}: the account's domains a site can go on for
    this person, those matching `q`, at most LIMIT."""
    try:
        names = account_names(registrar, fresh=fresh)
    except NotImplementedError:
        return {"domains": [], "supported": False, "error": f"{registrar.name}'s API cannot list its domains"}
    except KeyError as exc:
        return {"domains": [], "supported": True, "error": f"{registrar.name}: missing credential {exc}"}
    except (ProviderError, RateLimited) as exc:
        return {"domains": [], "supported": True, "error": str(exc)[:300]}
    q = q.strip().lower()
    wanted = [n for n in names if q in n] if q else names
    tracked = Domain.objects.filter(name__in=wanted)
    taken = set(tracked.filter(site__isnull=False).values_list("name", flat=True))
    hidden = set(tracked.exclude(pk__in=domains_for(user)).values_list("name", flat=True))
    known = set(tracked.values_list("name", flat=True))
    free = [{"name": n, "on_platform": n in known} for n in wanted if n not in taken and n not in hidden]
    return {"domains": free[:LIMIT], "supported": True, "error": "", "more": max(0, len(free) - LIMIT)}
