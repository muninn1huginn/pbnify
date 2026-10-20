"""Asset discovery in downloaded pages.

Ported from wmd-straw page_requisites.rb (StrawberryMaster & contributors, MIT): href/src/data-src,
CSS url(...), CSS @import "..." and srcset; navigation links to pages are not treated as assets.
"""

import html
import re
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

ASSET_RE = re.compile(
    r"""(?:(href|src|data-src|data-url)\s*=\s*["']([^"']+)["'])|url\(\s*["']?([^"')]+)["']?\s*\)|srcset\s*=\s*["']([^"']+)["']""",
    re.I,
)
CSS_IMPORT = re.compile(r"""@import\s+["']([^"']+)["']""", re.I)  # string form; url(...) is covered above
PAGE_EXTS = {
    ".html", ".htm", ".shtml", ".shtm", ".xhtml", ".asp", ".aspx", ".asa", ".ashx", ".asmx",
    ".php", ".php3", ".php4", ".php5", ".phtml", ".jsp", ".jspx", ".do", ".action", ".cgi", ".pl", ".cfm", ".dll",
}  # fmt: skip
WAYBACK_PREFIX = re.compile(r"^(?:https?://web\.archive\.org)?/web/\d{1,14}[a-z_]*/", re.I)


def _is_page(url: str) -> bool:
    ext = PurePosixPath(urlsplit(url).path).suffix.lower()
    return not ext or ext in PAGE_EXTS


def _valid(url: str) -> bool:
    url = url.strip()
    return bool(url) and not url.startswith(("data:", "mailto:", "#", "javascript:", "tel:"))


def extract_assets(content: str, base_url: str) -> list[str]:
    found = []
    matches = ASSET_RE.findall(content) + [("", "", url, "") for url in CSS_IMPORT.findall(content)]
    for attr, attr_url, css_url, srcset in matches:
        if srcset:
            candidates = [part.strip().split(" ")[0] for part in html.unescape(srcset).split(",")]
        else:
            url = html.unescape(attr_url or css_url)
            if attr.lower() == "href" and _is_page(url):
                continue
            candidates = [url]
        for url in candidates:
            if _valid(url):
                url = WAYBACK_PREFIX.sub("", url.strip())
                found.append(urljoin(base_url, url))
    return list(dict.fromkeys(found))


HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)


def extract_links(content: str, base_url: str) -> list[str]:
    """All hyperlinks (pages included), absolute; used to discover linked subdomains."""
    out = []
    for raw in HREF_RE.findall(content):
        url = html.unescape(raw).strip()
        if _valid(url):
            out.append(urljoin(base_url, WAYBACK_PREFIX.sub("", url)))
    return out
