"""Pages written by JavaScript (docs/MIGRATION.md, section 7): asked of the isolated renderer, never run here.

The renderer (deploy/renderer, docker compose profile "renderer") opens the page in Chromium, in a container with
no secrets, no volumes, resource limits and a network whose only way out is a proxy that connects to public
addresses only. This side checks the address before asking (http(s), public, the source's own host), counts the HTML
against the job's download limit and keeps the rendered DOM without its scripts: the copy is static, the page's
code does not run again on the new site (JSON-LD is data and stays).
"""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from django.conf import settings

from apps.seo.fetch import public_host

from .models import MigrationJob

TRANSPORT_OVERRIDE: httpx.BaseTransport | None = None  # tests
SCRIPT = re.compile(r"<script\b(?![^>]*\btype\s*=\s*[\"']?application/ld\+json)[^>]*>.*?</script\s*>", re.I | re.S)


class RenderError(Exception):
    pass


@dataclass
class Rendered:
    url: str
    status: int
    html: str
    blocked: list[str]


def enabled() -> bool:
    return bool(settings.MIGRATION_RENDERER_URL)


def static(html: str) -> tuple[str, int]:
    """The rendered DOM without its scripts (JSON-LD kept). -> (html, scripts removed)."""
    return SCRIPT.subn("", html)


def render(job: MigrationJob, url: str) -> Rendered:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() != job.source_host:
        raise RenderError("only the source's own pages are rendered")
    if not public_host(parts.hostname):
        raise RenderError(f"{parts.hostname} is not on the public internet")
    try:
        timeout = settings.MIGRATION_RENDER_TIMEOUT
        with httpx.Client(timeout=timeout, transport=TRANSPORT_OVERRIDE, trust_env=False) as client:
            resp = client.post(settings.MIGRATION_RENDERER_URL.rstrip("/") + "/render", json={"url": url})
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RenderError(f"the renderer did not answer: {exc}") from exc
    if resp.status_code != 200 or "html" not in data:
        raise RenderError(str(data.get("error") or f"the renderer answered {resp.status_code}")[:300])
    final = str(data.get("url") or url)
    if (urlsplit(final).hostname or "").lower() != job.source_host:
        raise RenderError(f"the page went to another host ({urlsplit(final).hostname})")
    html = str(data["html"])
    size = len(html.encode())
    if size > settings.MIGRATION_FILE_BYTES or job.bytes_downloaded + size > settings.MIGRATION_MAX_BYTES:
        raise RenderError("too large for the job's limits")
    job.bytes_downloaded += size
    return Rendered(final, int(data.get("status") or 0), html, [str(b) for b in data.get("blocked") or []][:50])
