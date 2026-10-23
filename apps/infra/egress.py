"""Outbound egress: the addresses the platform's requests to a third party leave from.

A third party limits requests per client address. Without proxies every request leaves from the platform's own
address under one budget (API_RATE_LIMITS[purpose]); with proxies for a purpose, the platform's address is not
used for it at all and each proxy is a route with its own budget (EgressProxy.requests_per_minute) and its own
cooldown. Each request takes the next route with budget left, so every job uses the whole pool and parallel jobs
share it; a proxy that answers 429 or fails to connect rests alone while the others carry on.

    routes = routes_for("archive_org")          # sync (database): before entering an event loop
    async with AsyncPool(routes, make_client) as pool:
        route, client = await pool.acquire()    # waits for budget on any route
        ...
        pool.rest(route, seconds)               # 429 or a dead proxy: this route only
"""

import asyncio
import logging
import math
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

import httpx
from django.conf import settings

from apps.core import ratelimit
from apps.core.http import ProviderError

log = logging.getLogger(__name__)

# What a proxy may carry: the purpose is also the rate-limit family of the platform's own address.
PURPOSES = {"archive_org": "Web Archive (CDX index and file downloads)"}
PROXY_REST = 60.0  # seconds a proxy that failed to connect stays out of the rotation
CHECK_URL = "https://web.archive.org/cdx/search/cdx"  # a tiny CDX query: proves the proxy reaches archive.org
TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"  # "ip=…": the address a request leaves from
USERINFO = re.compile(r"(\w+://)[^/@\s]+@")


@dataclass(frozen=True)
class Route:
    key: str  # the rate-limit family: "archive_org" (the platform's own address) or "archive_org@proxy:3"
    label: str
    proxy_url: str | None = None
    per_minute: int | None = None  # None: the family's limit in settings (the platform's own address)
    proxy_id: int | None = None


def direct(purpose: str) -> Route:
    return Route(purpose, "direct")


def proxy_url(proxy) -> str:
    """scheme://user:password@host:port, credentials percent-encoded. Never logged."""
    c = proxy.credentials or {}
    auth = ""
    if c.get("username"):
        auth = quote(str(c["username"]), safe="") + (":" + quote(str(c.get("password", "")), safe="")) + "@"
    host = str(c["host"])
    host = f"[{host}]" if ":" in host else host  # IPv6
    return f"{proxy.api_type}://{auth}{host}:{int(c['port'])}"


def complete(proxy) -> bool:
    c = proxy.credentials or {}
    return bool(c.get("host") and str(c.get("port") or "").isdigit())


def routes_for(purpose: str) -> list[Route]:
    """The routes for a purpose: its active proxies, or (none) the platform's own address. Reads the database:
    call it before an event loop and hand the routes in."""
    from .models import EgressProxy

    if purpose not in PURPOSES:
        raise ValueError(f"Unknown egress purpose: {purpose}")
    proxies = [p for p in EgressProxy.objects.filter(is_active=True) if purpose in (p.purposes or []) and complete(p)]
    if not proxies:
        return [direct(purpose)]
    return [Route(f"{purpose}@proxy:{p.pk}", p.name, proxy_url(p), p.requests_per_minute, p.pk) for p in proxies]


def scrub(text: str) -> str:
    """An error text without credentials (httpx may quote the proxy URL)."""
    return USERINFO.sub(r"\1***@", str(text))


class AsyncPool:
    """One httpx client per route, opened together; each request takes the next route with budget left.
    `make_client(route)` builds a client for a route (proxy, timeouts, headers: the caller's)."""

    def __init__(self, routes: list[Route], make_client: Callable[[Route], httpx.AsyncClient]):
        if not routes:
            raise ValueError("An egress pool needs at least one route")
        self.routes = list(routes)
        self._make = make_client
        self._clients: dict[str, httpx.AsyncClient] = {}
        self._next = 0
        self.sent: Counter[str] = Counter()  # requests per route label, for the job's log

    async def __aenter__(self) -> "AsyncPool":
        self._clients = {r.key: self._make(r) for r in self.routes}
        return self

    async def __aexit__(self, *exc):
        await asyncio.gather(*(c.aclose() for c in self._clients.values()), return_exceptions=True)

    @property
    def proxied(self) -> bool:
        return any(r.proxy_url for r in self.routes)

    async def acquire(self, max_wait: float = 120) -> tuple[Route, httpx.AsyncClient]:
        """The next route (round robin) with budget left, and its client; waits while none has any, up to
        max_wait seconds (then RateLimited, as for the platform's own budget)."""
        waited = 0.0
        while True:
            soonest = math.inf
            for i in range(len(self.routes)):
                route = self.routes[(self._next + i) % len(self.routes)]
                try:
                    ratelimit.acquire(route.key, limit=route.per_minute)
                except ratelimit.RateLimited as exc:
                    soonest = min(soonest, exc.retry_after)
                    continue
                self._next = (self._next + i + 1) % len(self.routes)
                self.sent[route.label] += 1
                return route, self._clients[route.key]
            if waited + soonest > max_wait:
                raise ratelimit.RateLimited(self.routes[0].key.split("@")[0], soonest)
            pause = min(soonest, 5.0)
            await asyncio.sleep(pause)
            waited += pause

    def rest(self, route: Route, seconds: float, why: str = "") -> None:
        """Take this route out of the rotation for a while (every worker: the cooldown is shared)."""
        ratelimit.set_cooldown(route.key, seconds)
        if route.proxy_url:
            log.warning("egress proxy %s rests %.0fs: %s", route.label, seconds, scrub(why))


class ProxyAdapter:
    """The providers page's Check for a proxy: it reaches archive.org, and from which address."""

    def __init__(self, proxy):
        self.proxy = proxy

    def verify(self) -> dict:
        if not complete(self.proxy):
            raise ProviderError("Host and port are required")
        url = proxy_url(self.proxy)
        started = time.monotonic()
        try:
            with httpx.Client(proxy=url, timeout=20, headers={"User-Agent": settings.WAYBACK_USER_AGENT}) as client:
                cdx = client.get(CHECK_URL, params={"url": "archive.org", "limit": "1", "output": "json"})
                elapsed = round((time.monotonic() - started) * 1000)
                trace = client.get(TRACE_URL)
        except httpx.ProxyError as exc:
            raise ProviderError(f"The proxy refused the connection: {scrub(exc)}") from None
        except httpx.HTTPError as exc:
            raise ProviderError(f"Could not get through the proxy: {type(exc).__name__}: {scrub(exc)}") from None
        if cdx.status_code != 200:
            raise ProviderError(f"archive.org answered {cdx.status_code} through the proxy")
        exit_ip = next((line[3:] for line in trace.text.splitlines() if line.startswith("ip=")), "")
        result = {"exit_ip": exit_ip, "archive_org_ms": elapsed}
        own = settings.PLATFORM_PUBLIC_IP
        if own and exit_ip == own:
            raise ProviderError(f"Requests leave from the platform's own address ({own}): not proxied")
        return result
