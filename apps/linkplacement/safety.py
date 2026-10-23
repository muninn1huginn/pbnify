"""Addresses from people: an acceptor's URL, a page of a donor. Nothing here trusts what it is given.

An acceptor URL is only ever written into a page and, on request, fetched to see that it answers: it must be
http(s) on a public host, with no credentials, and every redirect is checked again (the platform sits next to
its servers and providers' APIs). A donor's page is never fetched by its URL: the URL is reduced to a path on
the donor's own domain, and that path to a file inside the site's build.
"""

import ipaddress
import posixpath
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from apps.core import http
from apps.seo.fetch import public_host, public_transport

MAX_URL = 1000
REDIRECTS = 5


class UnsafeUrl(ValueError):
    pass


def check_acceptor_url(url: str) -> str:
    """The URL, normalised, or UnsafeUrl saying why it cannot be an acceptor."""
    url = (url or "").strip()
    if not url or len(url) > MAX_URL:
        raise UnsafeUrl(f"A URL of 1 to {MAX_URL} characters")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrl("Only http:// and https:// addresses")
    if parts.username or parts.password:
        raise UnsafeUrl("No user name or password in the address")
    host = (parts.hostname or "").lower()
    if not host or "." not in host:
        raise UnsafeUrl("A full domain name is required")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and not ip.is_global:
        raise UnsafeUrl("Not a public address")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")):
        raise UnsafeUrl("Not a public address")
    if any(c in url for c in "\"'<> \t\n\r"):
        raise UnsafeUrl("The address has characters a link cannot carry")
    return url


def reachable(url: str) -> dict:
    """Does the acceptor answer? Each hop must resolve to public addresses only (no SSRF through redirects)."""
    check_acceptor_url(url)
    hops = []
    with httpx.Client(
        timeout=15, transport=public_transport(), headers={"User-Agent": http.USER_AGENT}, trust_env=False
    ) as c:
        for _ in range(REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or not public_host(parts.hostname):
                return {"ok": False, "detail": f"{url}: not a public http(s) address", "hops": hops}
            try:
                resp = c.head(url)
                if resp.status_code in (405, 501):
                    resp = c.get(url)
            except httpx.HTTPError as exc:
                return {"ok": False, "detail": f"{url}: {exc}", "hops": hops}
            hops.append({"url": url, "status": resp.status_code})
            if resp.is_redirect and resp.headers.get("location"):
                url = urljoin(url, resp.headers["location"])
                continue
            return {"ok": resp.status_code < 400, "status": resp.status_code, "final_url": url, "hops": hops}
    return {"ok": False, "detail": "too many redirects", "hops": hops}


def donor_path(domain: str, url: str) -> str:
    """A page of the donor, as a path ("/blog/post/"), from its full URL or its path. Other hosts are refused."""
    url = (url or "").strip()
    if not url:
        raise UnsafeUrl("The page's URL is required")
    parts = urlsplit(url if "//" in url or url.startswith("/") else f"/{url}")
    if parts.scheme and parts.scheme not in ("http", "https"):
        raise UnsafeUrl("Only http(s) addresses")
    host = (parts.hostname or "").lower()
    if host and host not in (domain, f"www.{domain}"):
        raise UnsafeUrl(f"The page is not on {domain}")
    path = posixpath.normpath(unquote(parts.path or "/"))
    if path.startswith("//") or "\x00" in path:
        raise UnsafeUrl("Not a page path")
    return "/" if path in (".", "/") else path + ("/" if parts.path.endswith("/") else "")


def page_file(root: Path, path: str) -> str:
    """The built file that serves `path`, relative to the build, or UnsafeUrl. Never outside the build."""
    root = root.resolve()
    rel = path.lstrip("/")
    for candidate in ([rel] if rel.endswith(".html") else []) + [
        posixpath.join(rel, "index.html") if rel else "index.html"
    ]:
        target = (root / candidate).resolve()
        if root not in target.parents:
            raise UnsafeUrl("Not a page of the site")
        if target.is_file():
            return target.relative_to(root).as_posix()
    raise UnsafeUrl(f"{path} is not a page of the site")
