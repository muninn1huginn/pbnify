"""What a rule's source and destination may be, as plain functions (no database, no network).

Sources are kept decoded ("/café/", not "/caf%C3%A9/"): Caddy's path matcher compares the request's decoded path,
so a rule matches however the browser encoded it, and the operator reads what the visitor sees. A source may not
hold what the Caddyfile would read as syntax ({placeholders}, quotes, whitespace) nor Caddy's own wildcard (*):
prefix rules say so with their match type, never with a pattern.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, unquote, urlsplit, urlunsplit

# Paths the platform or Caddy itself answers, never redirected: certificates' challenges, hidden files
SERVICE_PREFIXES = ("/.well-known/", "/.")
SAFE_SCHEMES = ("http", "https")
FORBIDDEN = re.compile(r"[\s\"'`{}<>\\*\x00-\x1f\x7f]")  # Caddyfile syntax, Caddy's wildcard, controls
MAX_PATH = 1000
PATH_SAFE = "/%:@!$&'()+,;=-._~"  # RFC 3986 path characters: everything else is percent-encoded


class InvalidUrl(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    host: str  # "" = the site's own host
    path: str  # decoded, starts with "/"
    query: str  # canonical: pairs sorted, encoded


@dataclass(frozen=True)
class Destination:
    url: str  # a path on the site ("/new/") or an absolute http(s) URL, encoded as it will be sent
    external: bool
    has_query: bool


def _decoded_path(raw: str) -> str:
    path = unquote(raw)
    if not path.startswith("/"):
        path = "/" + path
    path = re.sub(r"/{2,}", "/", path)
    if FORBIDDEN.search(path):
        raise InvalidUrl("A path may not hold spaces, quotes, braces, backslashes or *")
    if len(path) > MAX_PATH:
        raise InvalidUrl(f"A path of at most {MAX_PATH} characters")
    if any(seg in (".", "..") for seg in path.split("/")):
        raise InvalidUrl("A path may not hold . or .. segments")
    return path


def canonical_query(query: str) -> str:
    """The query's pairs, sorted, each encoded once: "b=2&a=1" and "a=1&b=%32" are one query."""
    pairs = parse_qsl(query, keep_blank_values=True)
    return "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in sorted(pairs))


def parse_source(text: str, domain: str) -> Source:
    """A source as written by an operator or a CSV: a path ("/old/", "old.html?id=3") or a URL on the site's own
    host (or its www.). Raises InvalidUrl."""
    text = (text or "").strip()
    if not text:
        raise InvalidUrl("The source is empty")
    host = ""
    if "://" in text or text.startswith("//"):
        parts = urlsplit(text if "://" in text else "https:" + text)
        if parts.scheme not in SAFE_SCHEMES:
            raise InvalidUrl(f"A source's scheme is http or https, not {parts.scheme}")
        host = (parts.hostname or "").lower()
        if host not in (domain, f"www.{domain}"):
            raise InvalidUrl(f"The source is on {host}, not on the site ({domain})")
        host = "" if host == domain else host
        path, query = parts.path or "/", parts.query
    elif not text.startswith("/") and urlsplit(text).scheme:  # javascript:…, data:…, mailto:…
        raise InvalidUrl(f"A source's scheme is http or https, not {urlsplit(text).scheme}")
    else:
        path, _, query = text.partition("?")
    path, query = path.split("#")[0], query.split("#")[0]
    return Source(host, _decoded_path(path), canonical_query(query))


def parse_destination(text: str, domain: str, *, allow_external: bool) -> Destination:
    """A destination: a path on the site or an http(s) URL; never javascript:, data: or the like. A URL on the
    site's own host becomes its path. Raises InvalidUrl."""
    text = (text or "").strip()
    if not text:
        raise InvalidUrl("The destination is empty")
    if FORBIDDEN.search(text) or FORBIDDEN.search(unquote(text).replace(" ", "")):  # %20 stays encoded: allowed
        raise InvalidUrl("A destination may not hold spaces, quotes, braces, backslashes or *")
    parts = urlsplit(text)
    if parts.scheme or text.startswith("//"):
        if parts.scheme.lower() not in SAFE_SCHEMES:
            raise InvalidUrl(f"A destination's scheme is http or https, not {parts.scheme or 'none'}")
        host = (parts.hostname or "").lower()
        if not host or parts.username or parts.password:
            raise InvalidUrl("A destination URL names a host, without a user or password")
        if host == domain:  # the site itself: kept as a path, so www. and http requests go to the same place
            return parse_destination(urlunsplit(("", "", parts.path or "/", parts.query, "")), domain,
                                     allow_external=allow_external)  # fmt: skip
        if not allow_external:
            raise InvalidUrl("Destinations on other sites are off (Redirects → Settings)")
        url = urlunsplit(
            (parts.scheme.lower(), parts.netloc.lower(), encode_path(unquote(parts.path)), parts.query, "")
        )
        return Destination(url, external=True, has_query=bool(parts.query))
    if not parts.path.startswith("/"):  # "example.com" is not guessed: another site, or a page called that?
        raise InvalidUrl(f"{text} is neither a page nor a URL: write /{text} for a page of this site, "
                         f"https://{text} for another site")  # fmt: skip
    path = _decoded_path(parts.path)
    url = encode_path(path) + (f"?{parts.query}" if parts.query else "")
    return Destination(url, external=False, has_query=bool(parts.query))


def encode_path(path: str) -> str:
    return quote(path, safe=PATH_SAFE)


def is_service(path: str) -> bool:
    return any(path.startswith(p) for p in SERVICE_PREFIXES)


def destination_path(url: str) -> str | None:
    """The site path a destination leads to (decoded), None for another site: where a chain goes next."""
    if "://" in url or url.startswith("//"):
        return None
    return unquote(url.split("?")[0].split("#")[0])
