"""Wayback CDX API client.

Request shape, pagination and 429 handling follow wmd-straw's archive_api.rb (StrawberryMaster &
contributors, MIT): proactive pacing, Retry-After aware cooldown, exponential backoff with jitter on
5xx, and treating HTTP 400 past the last page as end of results. Pacing is done by the platform's
shared limiter (family "archive_org") so every worker honours one budget.
"""

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx
from django.conf import settings

from apps.core import ratelimit

from .ids import same_site

log = logging.getLogger(__name__)

CDX_URL = "https://web.archive.org/cdx/search/cdx"
FIELDS = "timestamp,original,statuscode,mimetype"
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


def new_client(**kw) -> httpx.AsyncClient:
    if TRANSPORT_OVERRIDE is not None:
        kw.setdefault("transport", TRANSPORT_OVERRIDE)
    return httpx.AsyncClient(
        timeout=httpx.Timeout(60, connect=20),
        headers={"User-Agent": settings.WAYBACK_USER_AGENT},
        follow_redirects=False,
        **kw,
    )


async def archive_get(client: httpx.AsyncClient, url: str, params=None) -> httpx.Response:
    """GET against archive.org with shared pacing, 429 cooldown and 5xx backoff."""
    max_retries = settings.WAYBACK_MAX_RETRIES
    for attempt in range(1, max_retries + 2):
        await ratelimit.wait_for_slot("archive_org")
        try:
            resp = await client.get(url, params=params)
        except httpx.TransportError as exc:
            if attempt > max_retries:
                raise ArchiveUnavailable(f"archive.org unavailable: {exc}") from exc
            await asyncio.sleep(2 ** (attempt - 1) + random.random())
            continue
        if resp.status_code == 429:
            cooldown = retry_after_seconds(resp)
            if cooldown is None:  # an explicit "Retry-After: 0" is honoured as is
                cooldown = max(DEFAULT_429_COOLDOWN, 2**attempt) + random.random()
            ratelimit.set_cooldown("archive_org", cooldown)
            if attempt > max_retries:
                raise ArchiveUnavailable("archive.org: 429 Too Many Requests", retry_after=cooldown)
            continue  # wait_for_slot sleeps through the cooldown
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
    if rows and rows[0] == FIELDS.split(","):
        rows = rows[1:]
    return [Capture(*row[:4]) for row in rows if len(row) >= 4]


def _site_params(host: str, to: str | None, from_: str | None) -> dict:
    params = {"url": host, "matchType": "prefix", "output": "json", "fl": FIELDS,
              "filter": "statuscode:200", "collapse": "digest"}  # fmt: skip
    if to:
        params["to"] = to
    if from_:
        params["from"] = from_
    return params


async def site_captures_page(
    client: httpx.AsyncClient, host: str, page: int, *, to: str | None = None, from_: str | None = None
) -> list[Capture]:
    """One page of the site-wide listing; an empty list means there are no more pages.

    Like wmd-straw (see its issue #6): a bare host is queried as url=<host>&matchType=prefix, because
    url=<host>/* combined with paged results returns only the root URL for some domains. Pages are read
    until an empty page or HTTP 400; showNumPages is not used. Prefix matching can pick up other hosts
    (e.g. <host>.example), so callers filter results to the same site.

    collapse=digest (instead of collapse=urlkey) keeps every *distinct* version of each URL, which is
    needed to pick the capture nearest to the target date for each file.
    """
    params = _site_params(host, to, from_)
    if page:
        params["page"] = str(page)
    return _parse_rows(await archive_get(client, CDX_URL, params))


async def site_captures(
    client: httpx.AsyncClient, host: str, *, to: str | None = None, from_: str | None = None, max_pages: int = 100
) -> list[Capture]:
    """All successful captures of the host (www and :80 variants included), filtered to the same site."""
    captures: list[Capture] = []
    for page in range(max_pages):
        rows = await site_captures_page(client, host, page, to=to, from_=from_)
        if not rows:
            break
        captures.extend(rows)
        log.info("CDX %s: page %d -> %d rows (%d total)", host, page, len(rows), len(captures))
    return [c for c in captures if same_site(c.original, host)]


async def closest_capture(client: httpx.AsyncClient, url: str, timestamp: str) -> Capture | None:
    """Single URL lookup: the successful capture closest in time to `timestamp` (before or after)."""
    params = {"url": url, "output": "json", "fl": FIELDS, "filter": "statuscode:200",
              "sort": "closest", "closest": timestamp, "limit": "1"}  # fmt: skip
    rows = _parse_rows(await archive_get(client, CDX_URL, params))
    return rows[0] if rows else None


def raw_url(timestamp: str, original: str) -> str:
    """id_ = the archived bytes without the Wayback toolbar or URL rewriting."""
    return f"https://web.archive.org/web/{timestamp}id_/{original}"
