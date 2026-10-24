"""A rule asked on the live site: what the site answers, hop by hop, as a visitor without cookies would get it.

Only the site's own host (and its www.) is requested. Another host is followed only when the settings allow it,
and then only after every address it resolves to is a public one (no localhost, private, link-local or reserved
range: the tester must not become a way into the platform's network). Each hop is a GET without a body read past
MAX_BODY, with a timeout, and the hops stop at the settings' maximum or at a URL seen before (a loop).
"""

import ipaddress
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from apps.core import http

from .models import RedirectCheck, RedirectRule, RedirectSettings
from .urls import encode_path

TIMEOUT = 10
WORKERS = 8  # requests in flight while a deploy checks its rules
MAX_BODY = 64 * 1024
REDIRECTS = {301, 302, 303, 307, 308}


@dataclass
class Hop:
    url: str
    status: int | None
    location: str = ""
    error: str = ""


@dataclass
class Trace:
    hops: list[Hop] = field(default_factory=list)
    stopped: str = ""  # why the tester went no further than the last hop

    @property
    def final(self) -> Hop | None:
        return self.hops[-1] if self.hops else None


def public_host(host: str) -> bool:
    """Every address the host resolves to is a public one."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    addresses = {ipaddress.ip_address(info[4][0]) for info in infos}
    return bool(addresses) and all(a.is_global for a in addresses)


def allowed(url: str, domain: str, cfg: RedirectSettings) -> str:
    """Why the tester may not request this URL ("" when it may)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return f"not an http(s) URL ({parts.scheme})"
    host = (parts.hostname or "").lower()
    if host in (domain, f"www.{domain}"):
        return ""
    if not cfg.test_external:
        return f"another site ({host}): not followed (Redirects → Settings)"
    if not public_host(host):
        return f"{host} is not a public address: not requested"
    return ""


def _get(client: httpx.Client, url: str) -> Hop:
    try:
        with client.stream("GET", url) as resp:
            read = 0
            for chunk in resp.iter_bytes():
                read += len(chunk)
                if read >= MAX_BODY:
                    break
            return Hop(url, resp.status_code, resp.headers.get("location", ""))
    except httpx.HTTPError as exc:
        return Hop(url, None, error=f"{type(exc).__name__}: {exc}"[:300])


def trace(url: str, domain: str, cfg: RedirectSettings | None = None) -> Trace:
    cfg = cfg or RedirectSettings.current()
    out, seen = Trace(), set()
    client = httpx.Client(follow_redirects=False, timeout=TIMEOUT, transport=http.TRANSPORT_OVERRIDE,
                          headers={"User-Agent": http.USER_AGENT})  # fmt: skip
    try:
        while True:
            if why := allowed(url, domain, cfg):
                out.stopped = why
                return out
            seen.add(url)
            hop = _get(client, url)
            out.hops.append(hop)
            if hop.status not in REDIRECTS or not hop.location:
                return out
            url = urljoin(url, hop.location)
            if url in seen:
                out.stopped = "a loop: back to " + url
                return out
            if len(out.hops) >= cfg.max_hops:
                out.stopped = f"more than {cfg.max_hops} redirects"
                return out
    finally:
        client.close()


def request_url(rule: RedirectRule) -> str:
    """The URL that asks the rule: its source (a prefix: the prefix itself) with the query it requires."""
    return f"https://{rule.site.domain.name}{encode_path(rule.source_path)}" + (
        f"?{rule.source_query}" if rule.source_query else "")  # fmt: skip


def expected(rule: RedirectRule, data: dict) -> str:
    """The Location the site must send for request_url(), as an absolute URL (data: the rule's snapshot)."""
    base, sep, query = data["destination"].partition("?")
    if data["policy"] == RedirectRule.Query.PRESERVE:
        target = base + (f"?{rule.source_query}" if rule.source_query else "")
    elif data["policy"] == RedirectRule.Query.DROP:
        target = base
    else:
        target = base + sep + query
    return urljoin(f"https://{rule.site.domain.name}/", target)


def _fake(rule: RedirectRule) -> bool:
    return bool(rule.site.server and rule.site.server.provider.is_fake)


def check(rule: RedirectRule, data: dict | None = None, *, traced: Trace | None = None) -> RedirectCheck:
    """Ask the rule on the live site and keep the answer (traced: asked already, check_many). A test node (fake
    provider) has no web server: its check says so and passes only on what the platform can see (the rule is
    in the site's snippet)."""
    data = data or rule.live or {}
    url = request_url(rule)
    if _fake(rule):
        return RedirectCheck.objects.create(rule=rule, url=url, ok=bool(data), result="test node: not asked over HTTP")
    result = traced or trace(url, rule.site.domain.name)
    first = result.hops[0] if result.hops else Hop(url, None, error=result.stopped)
    want = expected(rule, data) if data else ""
    got = urljoin(url, first.location) if first.location else ""
    problems = []
    if first.error:
        problems.append(first.error)
    elif first.status != data.get("status"):
        problems.append(f"answered {first.status}, not {data.get('status')}")
    elif got != want:
        problems.append(f"sent to {got or 'nowhere'}, not {want}")
    if result.stopped.startswith("a loop"):
        problems.append(result.stopped)
    final = result.final
    return RedirectCheck.objects.create(
        rule=rule, url=url, observed_status=first.status, observed_location=got, ok=not problems,
        final_url=final.url if final else "", final_status=final.status if final else None,
        chain=[{"url": h.url, "status": h.status, "location": h.location, "error": h.error} for h in result.hops],
        hops=sum(1 for h in result.hops if h.status in REDIRECTS),
        result="; ".join(problems) or ("ok" + (f" (stopped: {result.stopped})" if result.stopped else "")),
    )  # fmt: skip


def check_many(pairs: list[tuple[RedirectRule, dict]], *, stop_after: int | None = None) -> list[RedirectCheck]:
    """check() for many rules at once: WORKERS requests in flight (a site's deploy may check hundreds, each up
    to max_hops × TIMEOUT), the answers kept in this thread (no database in the workers). stop_after: no more
    rules asked once that many failed (the deploy is rolled back anyway)."""
    cfg = RedirectSettings.current()
    out = [check(rule, data) for rule, data in pairs if _fake(rule)]
    asked = [(rule, data) for rule, data in pairs if not _fake(rule)]
    failed = sum(not c.ok for c in out)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(trace, request_url(rule), rule.site.domain.name, cfg): (rule, data)
                   for rule, data in asked}  # fmt: skip
        for future in as_completed(futures):
            if stop_after is not None and failed >= stop_after:
                for rest in futures:
                    rest.cancel()
                break
            rule, data = futures[future]
            out.append(check(rule, data, traced=future.result()))
            failed += not out[-1].ok
    return out
