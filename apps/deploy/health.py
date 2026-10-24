"""Post-deploy and monitoring health checks."""

import socket
import ssl
import time
from datetime import UTC, datetime

import httpx
from django.conf import settings


def ssl_days_left(host: str, timeout: float = 10) -> int:
    ctx = ssl.create_default_context()
    with (
        socket.create_connection((host, 443), timeout=timeout) as sock,
        ctx.wrap_socket(sock, server_hostname=host) as s,
    ):
        not_after = s.getpeercert()["notAfter"]
    expires = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=UTC)
    return (expires - datetime.now(UTC)).days


def http_health(domain: str, user_agent: str | None = None, *, read_cert: bool = True) -> dict:
    """200 on the homepage over valid HTTPS, no archive.org leftovers in HTML. With `user_agent`, as that
    client sees it (after a crawler policy change: a visitor and a search engine must both get the site).
    read_cert=False skips reading the certificate's expiry (a second connection; the monitor does it once a day)."""
    result = {"ok": False, "status_code": None, "ssl_days_left": None, "response_ms": None, "problems": []}
    started = time.monotonic()
    headers = {"User-Agent": user_agent} if user_agent else None
    try:
        timeout = httpx.Timeout(settings.HEALTHCHECK_TIMEOUT, connect=settings.HEALTHCHECK_CONNECT_TIMEOUT)
        resp = httpx.get(f"https://{domain}/", timeout=timeout, follow_redirects=True, headers=headers)
    except httpx.HTTPError as exc:  # includes TLS verification failures
        result["problems"].append(f"HTTP: {exc}")
        return result
    result["response_ms"] = int((time.monotonic() - started) * 1000)
    result["status_code"] = resp.status_code
    if resp.status_code != 200:
        result["problems"].append(f"status {resp.status_code}")
    if "archive.org" in resp.text:
        result["problems"].append("archive.org in HTML")
    if read_cert:
        try:
            result["ssl_days_left"] = ssl_days_left(domain)
        except (OSError, ssl.SSLError) as exc:
            result["problems"].append(f"SSL: {exc}")
    result["ok"] = not result["problems"]
    return result


def local_health(deployer, domain: str) -> dict:
    """Fake-mode equivalent: the activated release serves index.html without archive.org."""
    index = deployer.site_root(domain) / "current" / "index.html"
    problems = []
    if not index.is_file():
        problems.append("index.html missing in current")
    elif "archive.org" in index.read_text(encoding="utf-8"):
        problems.append("archive.org in HTML")
    caddy = deployer.node_root / "caddy" / f"{domain}.caddy"
    if not caddy.is_file():
        problems.append("no Caddy config")
    return {
        "ok": not problems,
        "status_code": 200 if not problems else None,
        "ssl_days_left": None,
        "problems": problems,
        "mode": "local",
    }
