"""What the registry says about a domain, over RDAP (RFC 9083): its status codes, delegation and expiry.

The registry, not the registrar: a hold, a redemption period or a changed delegation is visible here even when the
registrar's API (or our copy of it) says nothing. The registry's RDAP server comes from IANA's bootstrap file
(cached for a day). Read-only; requests share the "rdap" rate-limit family.
"""

from dataclasses import dataclass, field
from datetime import date, datetime

from django.core.cache import cache

from apps.core import http

from .adapters import split_domain

BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"
BOOTSTRAP_KEY = "rdap:bootstrap"
BOOTSTRAP_SECONDS = 86400


class RdapUnavailable(Exception):
    """No answer to rely on (no RDAP server for the TLD, a network error, a malformed reply)."""


@dataclass
class RdapDomain:
    found: bool
    statuses: list[str] = field(default_factory=list)  # "client transfer prohibited", "redemption period"…
    nameservers: list[str] = field(default_factory=list)
    expires_at: date | None = None
    server: str = ""


def _servers() -> dict[str, str]:
    """{tld: base URL} from IANA's bootstrap file."""
    servers = cache.get(BOOTSTRAP_KEY)
    if servers is None:
        try:
            data = http.request("rdap", "GET", BOOTSTRAP_URL, timeout=20).json()
        except (http.httpx.HTTPError, ValueError) as exc:
            raise RdapUnavailable(f"IANA's RDAP bootstrap is unavailable: {exc}") from exc
        servers = {tld.lower(): urls[0].rstrip("/") + "/" for tlds, urls in data.get("services", []) for tld in tlds
                   if urls}  # fmt: skip
        cache.set(BOOTSTRAP_KEY, servers, BOOTSTRAP_SECONDS)
    return servers


def _date(value: str | None) -> date | None:
    try:
        return datetime.fromisoformat((value or "").replace("Z", "+00:00")).date()
    except ValueError:
        return None


def lookup(name: str) -> RdapDomain:
    tld = split_domain(name)[1].rsplit(".", 1)[-1]
    base = _servers().get(tld)
    if base is None:
        raise RdapUnavailable(f".{tld} has no RDAP server")
    try:
        resp = http.request("rdap", "GET", f"{base}domain/{name}", timeout=20,
                            headers={"Accept": "application/rdap+json"})  # fmt: skip
    except http.httpx.HTTPError as exc:
        raise RdapUnavailable(f"{base}: {type(exc).__name__}") from exc
    if resp.status_code == 404:
        return RdapDomain(found=False, server=base)
    if resp.status_code != 200:
        raise RdapUnavailable(f"{base} answered {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise RdapUnavailable(f"{base}: not JSON") from exc
    expiry = next((e.get("eventDate") for e in data.get("events") or [] if e.get("eventAction") == "expiration"), None)
    return RdapDomain(
        found=True,
        statuses=sorted({str(s).lower() for s in data.get("status") or []}),
        nameservers=sorted(
            {
                str(ns.get("ldhName", "")).lower().rstrip(".")
                for ns in data.get("nameservers") or []
                if ns.get("ldhName")
            }
        ),  # fmt: skip
        expires_at=_date(expiry),
        server=base,
    )
