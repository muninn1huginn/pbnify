"""One synchronous HTTP client for provider APIs (registrars, DNS, hosting).

Tests route every provider call through an httpx.MockTransport via TRANSPORT_OVERRIDE, so adapters are
exercised against recorded API responses instead of being trusted blindly.
"""

import httpx
from django.conf import settings

from . import ratelimit

TRANSPORT_OVERRIDE: httpx.BaseTransport | None = None
USER_AGENT = "pbnify/0.1 (+internal operations platform)"


class ProviderError(Exception):
    """A provider API rejected the request or answered with something unexpected."""


def client(timeout: float = 30) -> httpx.Client:
    kwargs = {"timeout": timeout, "headers": {"User-Agent": USER_AGENT}}
    if TRANSPORT_OVERRIDE is not None:
        kwargs["transport"] = TRANSPORT_OVERRIDE
    return httpx.Client(**kwargs)


def account_family(family: str, account) -> str:
    """The rate-limit family of one provider account: each has the family's budget of its own (a provider counts
    per token or per account, so a second account is a second budget, and one account's 429 pauses only it)."""
    return f"{family}@{account}" if account is not None else family


def request(family: str, method: str, url: str, *, timeout: float = 30, account=None, **kwargs) -> httpx.Response:
    """Rate-limited request (a per-family budget shared across workers; per account when `account` is given)."""
    key = account_family(family, account)
    ratelimit.acquire(key, limit=settings.API_RATE_LIMITS.get(family))
    with client(timeout) as c:
        resp = c.request(method, url, **kwargs)
    if resp.status_code == 429 and account is not None:  # the provider says slow down: this account waits
        ratelimit.set_cooldown(key, retry_after(resp))
    return resp


def retry_after(resp: httpx.Response, default: float = 60) -> float:
    try:
        return min(max(float(resp.headers.get("retry-after", default)), 1), 3600)
    except ValueError:
        return default
