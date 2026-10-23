"""Fetch a competitor's page and keep its main text.

The URLs come from Google's results, but the platform sits in a DMZ: every host (and every redirect) must
resolve to public addresses only, or the page is skipped. Only HTML, at most PAGE_BYTES, a few redirects.
The connection goes to the very address that was checked (public_transport), so a name that resolves to a
public address for the check and to a private one a moment later (DNS rebinding) gets nowhere.
"""

import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx
from selectolax.lexbor import LexborHTMLParser

from apps.core import http

PAGE_BYTES = 3_000_000
REDIRECTS = 5
TIMEOUT = 15
# A browser's request: many sites answer bots with a consent page or nothing.
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/141.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "*",
}
DROP = "script, style, noscript, template, svg, iframe, form, nav, header, footer, aside, button, select"
NOISE = re.compile(r"cookie|consent|banner|sidebar|share|social|comment|related|breadcrumb|newsletter|popup|menu", re.I)


class FetchFailed(Exception):
    pass


def public_host(host: str) -> bool:
    """Every address the host resolves to is a public one."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def public_address(host: str, port: int) -> str:
    """The address to connect to: the host's first, when every address it resolves to is a public one."""
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as exc:
        raise httpcore.ConnectError(f"{host}: cannot resolve") from exc
    if not infos or not all(ipaddress.ip_address(i[4][0]).is_global for i in infos):
        raise httpcore.ConnectError(f"{host} is not on the public internet")
    return infos[0][4][0]


class PublicOnly(httpcore.SyncBackend):
    """Connects to the address it has just checked, never to one the name resolves to afterwards. TLS and the
    Host header still carry the name: httpx sends them from the URL, not from the socket."""

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        return super().connect_tcp(public_address(host, port), port, timeout, local_address, socket_options)


def public_transport() -> httpx.BaseTransport:
    """For URLs from outside: public addresses only, checked at each connection (tests: TRANSPORT_OVERRIDE)."""
    if http.TRANSPORT_OVERRIDE is not None:
        return http.TRANSPORT_OVERRIDE
    transport = httpx.HTTPTransport()
    transport._pool._network_backend = PublicOnly()  # httpx has no argument for it; httpcore's pool does
    return transport


def download(url: str) -> tuple[int, str]:
    """(status, html). Follows redirects itself so each hop is checked."""
    with httpx.Client(timeout=TIMEOUT, headers=HEADERS, transport=public_transport(), trust_env=False) as c:
        for _ in range(REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                raise FetchFailed("not an http(s) address")
            if not public_host(parts.hostname):
                raise FetchFailed("the host is not on the public internet")
            http.ratelimit.acquire("competitors")
            with c.stream("GET", url) as resp:
                if resp.is_redirect and resp.headers.get("location"):
                    url = urljoin(url, resp.headers["location"])
                    continue
                if "html" not in resp.headers.get("content-type", "html"):
                    raise FetchFailed(f"not HTML ({resp.headers.get('content-type')})")
                body = b""
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > PAGE_BYTES:
                        raise FetchFailed("larger than 3 MB")
                return resp.status_code, body.decode(resp.encoding or "utf-8", errors="replace")
        raise FetchFailed("too many redirects")


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def extract(html: str) -> dict:
    """{title, h1, headings [{level, text}] for H1–H4, text, words, stats} of the page's main content. The
    stats count what the brief's structure targets compare: H2–H4, paragraphs of 15+ words, images, lists,
    tables and question headings."""
    tree = LexborHTMLParser(html)
    title = _clean(tree.css_first("title").text()) if tree.css_first("title") else ""
    first_h1 = tree.css_first("h1")  # before the cleanup: many sites put the H1 in a <header>
    first_h1 = _clean(first_h1.text()) if first_h1 else ""
    for node in tree.css(DROP):
        if node.tag == "button" and node.css_first("h1, h2, h3, h4"):
            node.unwrap()  # an FAQ accordion's question: a heading inside the button that opens its answer
            continue
        node.decompose()
    for node in tree.css("[class], [id]"):
        marker = f"{node.attributes.get('class') or ''} {node.attributes.get('id') or ''}"
        if NOISE.search(marker) and node.tag not in ("body", "main", "article", "html"):
            node.decompose()
    root = tree.css_first("article") or tree.css_first("main") or tree.css_first("[role=main]") or tree.body
    if root is None:
        return {"title": title, "h1": first_h1, "headings": [], "text": "", "words": 0, "stats": {}}
    h1 = root.css_first("h1")
    h1 = _clean(h1.text()) if h1 else first_h1
    headings = [
        {"level": int(h.tag[1]), "text": _clean(h.text())[:300]} for h in root.css("h1, h2, h3, h4") if _clean(h.text())
    ][:80]
    stats = {
        "h2": len(root.css("h2")),
        "h3": len(root.css("h3")),
        "h4": len(root.css("h4")),
        "paragraphs": sum(1 for p in root.css("p") if len(_clean(p.text()).split()) >= 15),
        "images": len(root.css("img")),
        "lists": len(root.css("ul, ol")),
        "tables": len(root.css("table")),
        "questions": sum(1 for h in headings if h["text"].endswith("?")),
    }
    if h1 and not any(h["level"] == 1 for h in headings):
        headings.insert(0, {"level": 1, "text": h1[:300]})
    # one block per line, so that a phrase is never counted across a heading and the paragraph after it
    text = "\n".join(line for line in (_clean(x) for x in root.text(separator="\n").split("\n")) if line)
    return {
        "title": title[:500],
        "h1": h1[:500],
        "headings": headings,
        "text": text[:200_000],
        "words": len(re.findall(r"\w+", text)),
        "stats": stats,
    }
