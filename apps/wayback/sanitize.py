"""Make a restored site self-contained: no analytics, no trackers, no third-party requests.

The guarantee is the final audit (`audit_external`), not the signature list: whatever the cleanup
misses, the audit reports every resource a browser would still fetch from another host, and the
restore goes to manual review. Signatures only make the common cases disappear automatically.
"""

import re
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

_TRACKER_SIGNATURES = [
    # Google
    r"google-analytics\.com", r"googletagmanager\.com", r"googletagservices\.com", r"urchin\.js", r"\bgtag\s*\(",
    r"\bga\s*\(\s*['\"](?:create|send|set|require)", r"_gaq\b", r"pageTracker\b", r"_gat\b",
    r"GoogleAnalyticsObject", r"dataLayer\.push", r"adsbygoogle", r"googlesyndication", r"doubleclick\.net",
    r"googleadservices", r"google analytics", r"\bUA-\d{4,10}-\d{1,3}\b", r"\bGTM-[A-Z0-9]{4,}\b",
    # Yandex / RU
    r"mc\.yandex\.", r"yandex\.ru/(?:watch|metrika)", r"\bym\s*\(\s*\d", r"Ya\.Metrika", r"liveinternet",
    r"top\.mail\.ru", r"top100\.ru", r"counter\.yadro", r"tns-counter",
    # Matomo / Piwik / other analytics and session recorders
    r"_paq\b", r"piwik\.(?:js|php)", r"matomo\.(?:js|php)", r"statcounter", r"\bsc_project\b", r"histats",
    r"clicky\.com", r"woopra", r"mixpanel", r"chartbeat", r"quantserve", r"scorecardresearch", r"comscore",
    r"hotjar", r"clarity\.ms", r"\bclarity\s*\(", r"mouseflow", r"crazyegg", r"fullstory", r"segment\.(?:com|io)",
    r"heap(?:analytics)?\.(?:com|io)", r"newrelic", r"nr-data\.net",
    # Social pixels / widgets
    r"connect\.facebook\.net", r"fbevents", r"\bfbq\s*\(", r"facebook\.com/tr", r"platform\.twitter\.com",
    r"static\.ads-twitter\.com", r"analytics\.twitter\.com", r"snap\.licdn\.com", r"_linkedin_partner_id",
    r"assets\.pinterest\.com", r"ct\.pinterest\.com", r"addthis", r"sharethis", r"disqus\.com",
    # Ad / recommendation networks
    r"criteo", r"taboola", r"outbrain", r"adnxs", r"amazon-adsystem", r"adform", r"advertising\.com",
    r"rubiconproject", r"pubmatic", r"openx\.net", r"media\.net", r"adroll", r"bidswitch",
]  # fmt: skip
# Analytics, tag managers, pixels, ad networks, social widgets, session recorders.
TRACKERS = re.compile("|".join(_TRACKER_SIGNATURES), re.I)


# Inline code that pulls in third-party code at run time, whatever it is called.
INJECTOR = re.compile(
    r"createElement\(\s*['\"](?:script|iframe|img)['\"]\s*\)|document\.write\s*\(\s*['\"]\s*<\s*(?:script|iframe|img)"
    r"|\.src\s*=\s*['\"](?:https?:)?//|new\s+Image\s*\(",
    re.I,
)

# Well-known library CDNs: their files are fetched from the archive and served locally (/_ext/<host>/...)
# so layout survives without any third-party request. Anything else external is removed.
LIBRARY_CDNS = frozenset(
    {
        "ajax.googleapis.com", "code.jquery.com", "cdnjs.cloudflare.com", "cdn.jsdelivr.net", "unpkg.com",
        "maxcdn.bootstrapcdn.com", "stackpath.bootstrapcdn.com", "netdna.bootstrapcdn.com", "fonts.googleapis.com",
        "fonts.gstatic.com", "use.fontawesome.com", "ajax.aspnetcdn.com", "yui.yahooapis.com",
    }
)  # fmt: skip

# <link rel=...> values that only talk to other hosts or leak the old owner's setup.
DROP_LINK_RELS = {
    "dns-prefetch", "preconnect", "prefetch", "prerender", "pingback", "edituri", "wlwmanifest", "shortlink",
    "canonical", "amphtml", "manifest", "publisher", "author", "me", "openid.server", "openid.delegate",
}  # fmt: skip
# Ownership verification, app ids and the name of the previous owner must never be republished: the author meta
# tags name the person who wrote the old site, the same on every page and searchable.
VERIFICATION_META = re.compile(
    r"google-site-verification|msvalidate|yandex-verification|p:domain_verify|facebook-domain-verification"
    r"|fb:app_id|fb:admins|alexaverifyid|norton-safeweb|baidu-site-verification|wot-verification"
    r"|^author$|article:author|twitter:creator|dc\.creator|^copyright$",
    re.I,
)

# Attributes through which a browser fetches something by itself (hyperlinks are not in this list).
AUTOLOAD_ATTRS = {
    "script": ("src",), "img": ("src", "srcset"), "iframe": ("src",), "frame": ("src",), "embed": ("src",),
    "object": ("data",), "source": ("src", "srcset"), "video": ("src", "poster"), "audio": ("src",),
    "track": ("src",), "input": ("src",), "body": ("background",), "table": ("background",), "td": ("background",),
}  # fmt: skip
# A CSS url(): a quoted value is read whole, the other quote and brackets included, so an SVG drawn in a data: URI
# (url("data:image/svg+xml,...<g filter='url(%23a)'>...")) is one value, not a url(%23a) of its own.
CSS_URL = re.compile(r"""url\(\s*(?:"(?P<dq>[^"]*)"|'(?P<sq>[^']*)'|(?P<bare>[^'")\s]*))\s*\)""", re.I)
CSS_IMPORT_REF = re.compile(r"""@import\s+['"]([^'"]+)['"]""", re.I)


def css_url(m: re.Match) -> tuple[str, str]:
    """(quote, value) of a CSS_URL match."""
    if m.group("dq") is not None:
        return '"', m.group("dq")
    if m.group("sq") is not None:
        return "'", m.group("sq")
    return "", m.group("bare")


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def is_external(url: str, base_url: str, site_hosts: set[str]) -> bool:
    """Would this reference make the browser contact another host?"""
    url = (url or "").strip()
    if not url or url.startswith(("#", "data:", "mailto:", "tel:", "javascript:", "about:", "blob:")):
        return False
    absolute = urljoin(base_url, url)
    if not absolute.startswith(("http://", "https://")):
        return False
    host = host_of(absolute)
    return bool(host) and host.removeprefix("www.") not in site_hosts


URL_LITERAL = re.compile(r"""['"]((?:https?:)?//[^'"\s]+)""")


def injects_external(code: str, base_url: str, site_hosts: set[str]) -> bool:
    """Script that loads something at run time from another host (a local `new Image()` rollover is fine)."""
    if not INJECTOR.search(code):
        return False
    return any(is_external(u, base_url, site_hosts) for u in URL_LITERAL.findall(code))


def audit_html(html: str, base_url: str, site_hosts: set[str]) -> list[str]:
    tree = LexborHTMLParser(html)
    found = []
    for tag, attrs in AUTOLOAD_ATTRS.items():
        for node in tree.css(tag):
            for attr in attrs:
                value = node.attributes.get(attr)
                if not value:
                    continue
                candidates = [part.strip().split(" ")[0] for part in value.split(",")] if attr == "srcset" else [value]
                found += [f"<{tag} {attr}> {c}" for c in candidates if is_external(c, base_url, site_hosts)]
    for node in tree.css("link"):
        href = node.attributes.get("href")
        if href and is_external(href, base_url, site_hosts):
            found.append(f"<link rel={node.attributes.get('rel')}> {href}")
    for node in tree.css("meta[http-equiv]"):
        if (node.attributes.get("http-equiv") or "").lower() == "refresh":
            target = (node.attributes.get("content") or "").partition("url=")[2] or ""
            if is_external(target.strip(" '\""), base_url, site_hosts):
                found.append(f"<meta refresh> {target}")
    for node in tree.css("[style]"):
        found += [
            f"style url() {u}"
            for u in css_refs(node.attributes.get("style") or "")
            if is_external(u, base_url, site_hosts)
        ]
    for node in tree.css("style"):
        found += [f"<style> {u}" for u in css_refs(node.text() or "") if is_external(u, base_url, site_hosts)]
    for node in tree.css("script"):
        text = node.text() or ""
        if TRACKERS.search(text) or injects_external(text, base_url, site_hosts):
            found.append(f"inline script: {text.strip()[:80]}")
    return found


def css_refs(css: str) -> list[str]:
    return [v for m in CSS_URL.finditer(css) if (v := css_url(m)[1])] + CSS_IMPORT_REF.findall(css)


def audit_css(css: str, base_url: str, site_hosts: set[str]) -> list[str]:
    return [f"css {u}" for u in css_refs(css) if is_external(u, base_url, site_hosts)]
