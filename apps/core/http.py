"""One synchronous HTTP client for provider APIs (registrars, DNS, hosting).

Tests route every provider call through an httpx.MockTransport via TRANSPORT_OVERRIDE, so adapters are
exercised against recorded API responses instead of being trusted blindly.
"""

import httpx

from . import ratelimit

TRANSPORT_OVERRIDE: httpx.BaseTransport | None = None
USER_AGENT = "pbonica/0.1 (+internal operations platform)"


class ProviderError(Exception):
    """A provider API rejected the request or answered with something unexpected."""


def client(timeout: float = 30) -> httpx.Client:
    kwargs = {"timeout": timeout, "headers": {"User-Agent": USER_AGENT}}
    if TRANSPORT_OVERRIDE is not None:
        kwargs["transport"] = TRANSPORT_OVERRIDE
    return httpx.Client(**kwargs)


def request(family: str, method: str, url: str, *, timeout: float = 30, **kwargs) -> httpx.Response:
    """Rate-limited request (shared per-family budget across workers)."""
    ratelimit.acquire(family)
    with client(timeout) as c:
        return c.request(method, url, **kwargs)
