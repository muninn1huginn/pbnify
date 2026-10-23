"""Wayback CDX API client.

Request shape, pagination and 429 handling follow wmd-straw's archive_api.rb (StrawberryMaster &
contributors, MIT): proactive pacing, Retry-After aware cooldown, exponential backoff with jitter on
5xx, and treating HTTP 400 past the last page as end of results. Pacing is done by the platform's
shared limiter so every worker honours one budget per address: the platform's own (family "archive_org"), or,
with egress proxies for archive_org, each proxy's (apps.infra.egress). A 429 rests the route that got it.
"""

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
from django.conf import settings

from apps.infra.egress import PROXY_REST, AsyncPool, Route, direct

from .ids import same_site

log = logging.getLogger(__name__)

CDX_URL = "https://web.archive.org/cdx/search/cdx"
FIELDS = "timestamp,original,statuscode,mimetype,length,digest"
DEFAULT_429_COOLDOWN = 30.0


class ArchiveUnavailable(Exception):
    """archive.org keeps failing / rate limiting: the job should wait and retry later."""

    def __init__(self, message: str, retry_after: float = 300):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True)
class Capture:
    timestamp: str
    original: str
    statuscode: str
    mimetype: str
    length: str = ""  # compressed WARC record size; a lower bound of the payload size
    digest: str = ""  # SHA-1 of the payload: equal digests are the same bytes under different URLs

    @property
    def size(self) -> int | None:
        return int(self.length) if str(self.length).isdigit() else None


def retry_after_seconds(resp: httpx.Response) -> float | None:
    value = resp.headers.get("retry-after", "").strip()
    if not value:
        return None
    if value.replace(".", "", 1).isdigit():
        return float(value)
    try:
        return max(0.0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
    except (TypeError, ValueError):
        return None


# Tests (and offline dev) can route all archive.org traffic to an httpx.MockTransport.
TRANSPORT_OVERRIDE: httpx.AsyncBaseTransport | None = None
PURPOSE = "archive_org"


def _http_client(route: Route) -> httpx.AsyncClient:
    kw = {"transport": TRANSPORT_OVERRIDE} if TRANSPORT_OVERRIDE is not None else {"proxy": route.proxy_url}
    return httpx.AsyncClient(
        timeout=httpx.Timeout(60, connect=20),
        headers={"User-Agent": settings.WAYBACK_USER_AGENT},
        follow_redirects=False,
        **kw,
    )


def new_client(routes: list[Route] | None = None) -> AsyncPool:
    """The archive.org client: a pool of routes (apps.infra.egress.routes_for("archive_org"), read before the
    event loop); without routes, the platform's own address."""
    return AsyncPool(routes or [direct(PURPOSE)], _http_client)


OUTAGE_MARKERS = (
    b"<title>Internet Archive: Temporarily Offline</title>",
    b"Internet Archive services are temporarily offline",
)


def is_archive_outage(resp: httpx.Response) -> bool:
    if "text/html" not in resp.headers.get("content-type", ""):
        return False
    head = resp.content[:4096]
    return any(marker in head for marker in OUTAGE_MARKERS)


class RequestTooSlow(httpx.TimeoutException):
    """No complete response within the overall deadline (e.g. archive.org trickling bytes)."""


class ResponseTooLarge(Exception):
    """The body exceeds the size cap; the download is aborted instead of buffering it."""


_HOP_HEADERS = {"content-encoding", "content-length", "transfer-encoding"}


async def _get_capped(client: AsyncPool, url: str, params, max_bytes: int | None) -> httpx.Response:
    request = client.build_request("GET", url, params=params)
    resp = await client.send(request, stream=True)
    try:
        declared = resp.headers.get("content-length", "")
        if max_bytes and declared.isdigit() and int(declared) > max_bytes:
            raise ResponseTooLarge(f"{int(declared) // 1024} KiB > {max_bytes // 1024} KiB")
        body = bytearray()
        async for chunk in resp.aiter_bytes():
            body += chunk
            if max_bytes and len(body) > max_bytes:
                raise ResponseTooLarge(f"> {max_bytes // 1024} KiB")
    finally:
        await resp.aclose()
    headers = [(k, v) for k, v in resp.headers.items() if k.lower() not in _HOP_HEADERS]
    return httpx.Response(resp.status_code, headers=headers, content=bytes(body), request=request)


async def archive_get(
    client: AsyncPool,
    url: str,
    params=None,
    *,
    deadline: float | None = None,
    max_bytes: int | None = None,
) -> httpx.Response:
    """GET against archive.org: shared pacing per route, 429 cooldown, 5xx backoff, overall deadline, size cap.

    httpx's read timeout applies per chunk, so a server trickling bytes never trips it. The deadline
    bounds the complete request, and a request that misses it is not retried here: the caller marks
    that one file failed and moves on. Bodies above max_bytes are aborted while streaming.
    """
    max_retries = settings.WAYBACK_MAX_RETRIES
    deadline = deadline or settings.WAYBACK_FILE_DEADLINE
    for attempt in range(1, max_retries + 2):
        route, http = await client.acquire()
        try:
            resp = await asyncio.wait_for(_get_capped(http, url, params, max_bytes), timeout=deadline)
        except TimeoutError as exc:
            raise RequestTooSlow(f"no complete response within {deadline:.0f}s: {url}") from exc
        except httpx.TransportError as exc:
            if route.proxy_url:  # the proxy, not archive.org: rest it, the next attempt takes another route
                client.rest(route, PROXY_REST, f"{type(exc).__name__}: {exc}")
            if attempt > max_retries:
                raise ArchiveUnavailable(f"archive.org unavailable: {type(exc).__name__}") from exc
            await asyncio.sleep(2 ** (attempt - 1) + random.random())
            continue
        if is_archive_outage(resp):
            # archive.org's "Temporarily Offline" page can come with any status; never treat it as content.
            if attempt > max_retries:
                raise ArchiveUnavailable("archive.org is temporarily offline", retry_after=600)
            await asyncio.sleep(min(60, 5 * 2**attempt) + random.random())
            continue
        if resp.status_code == 429:
            cooldown = retry_after_seconds(resp)
            if cooldown is None:  # an explicit "Retry-After: 0" is honoured as is
                cooldown = max(DEFAULT_429_COOLDOWN, 2**attempt) + random.random()
            client.rest(route, cooldown, "429 Too Many Requests")  # this address only: the others carry on
            if attempt > max_retries:
                raise ArchiveUnavailable("archive.org: 429 Too Many Requests", retry_after=cooldown)
            continue  # acquire() takes another route, or sleeps through the cooldown
        if resp.status_code >= 500:
            if attempt > max_retries:
                raise ArchiveUnavailable(f"archive.org: HTTP {resp.status_code}")
            await asyncio.sleep(2 ** (attempt - 1) + random.random())
            continue
        return resp
    raise AssertionError("unreachable")


def _parse_rows(resp: httpx.Response) -> list[Capture]:
    if resp.status_code == 400 or not resp.text.strip():
        return []  # past the last page
    resp.raise_for_status()
    rows = resp.json()
    if rows and rows[0] and rows[0][0] == "timestamp":  # header row
        rows = rows[1:]
    return [Capture(*row[:6]) for row in rows if len(row) >= 4]


CDX_PAGE_SIZE = 50_000


def _site_params(host: str, to: str | None, from_: str | None) -> dict:
    params = {"url": host, "matchType": "prefix", "output": "json", "fl": FIELDS,
              "filter": "statuscode:200", "collapse": "digest"}  # fmt: skip
    if to:
        params["to"] = to
    if from_:
        params["from"] = from_
    return params


async def site_captures_page(
    client: AsyncPool,
    host: str,
    resume_key: str | None = None,
    *,
    to: str | None = None,
    from_: str | None = None,
    limit: int = CDX_PAGE_SIZE,
) -> tuple[list[Capture], str | None]:
    """One chunk of the site-wide listing -> (captures, resume key for the next chunk or None when done).

    Like wmd-straw (see its issue #6), a bare host is queried as url=<host>&matchType=prefix: url=<host>/*
    returns only the root URL for some domains. Unlike wmd-straw's page=N loop, chunks are chained with
    limit + showResumeKey/resumeKey: the first un-paged request already returns the whole listing, and
    page=1..N then re-reads the index block by block, i.e. duplicates (~30 min per large domain).
    Prefix matching can pick up other hosts (e.g. <host>.example), so callers filter to the same site.

    collapse=digest (instead of collapse=urlkey) keeps every *distinct* version of each URL, which is
    needed to pick the capture nearest to the target date for each file.
    """
    params = {**_site_params(host, to, from_), "limit": str(limit), "showResumeKey": "true"}
    if resume_key:
        params["resumeKey"] = resume_key
    resp = await archive_get(client, CDX_URL, params, deadline=settings.WAYBACK_CDX_DEADLINE)
    if resp.status_code == 400 or not resp.text.strip():
        return [], None
    resp.raise_for_status()
    rows = resp.json()
    if rows and rows[0] and rows[0][0] == "timestamp":  # header row
        rows = rows[1:]
    next_key = None
    # With showResumeKey the JSON ends with an empty row followed by [resume_key].
    if len(rows) >= 2 and rows[-2] == [] and len(rows[-1]) == 1:
        next_key = rows[-1][0]
        rows = rows[:-2]
    return [Capture(*row[:6]) for row in rows if len(row) >= 4], next_key


async def site_captures(
    client: AsyncPool, host: str, *, to: str | None = None, from_: str | None = None, max_chunks: int = 100
) -> list[Capture]:
    """All successful captures of the host (www and :80 variants included), filtered to the same site."""
    captures: list[Capture] = []
    key = None
    for _ in range(max_chunks):
        rows, key = await site_captures_page(client, host, key, to=to, from_=from_)
        captures.extend(rows)
        log.info("CDX %s: +%d rows (%d total)%s", host, len(rows), len(captures), "" if key else ", done")
        if not key:
            break
    return [c for c in captures if same_site(c.original, host)]


async def closest_capture(client: AsyncPool, url: str, timestamp: str) -> Capture | None:
    """Single URL lookup: the successful capture closest in time to `timestamp` (before or after)."""
    params = {"url": url, "output": "json", "fl": FIELDS, "filter": "statuscode:200",
              "sort": "closest", "closest": timestamp, "limit": "1"}  # fmt: skip
    rows = _parse_rows(await archive_get(client, CDX_URL, params))
    return rows[0] if rows else None


def raw_url(timestamp: str, original: str) -> str:
    """id_ = the archived bytes without the Wayback toolbar or URL rewriting."""
    return f"https://web.archive.org/web/{timestamp}id_/{original}"
