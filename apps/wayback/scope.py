"""What belongs to a restore: the main host, opted-in subdomains, URL filters and a lower date bound.

Filter semantics follow wmd-straw's --only/--exclude (StrawberryMaster & contributors, MIT): a pattern
written as /regex/flags is a regular expression searched in the full original URL, anything else is a
case-insensitive substring. Several patterns (one per line) are OR-ed. The main homepage is always
kept, otherwise every restore would fail the "no homepage" quality check.

Subdomain content is mapped into a path prefix of the single restored site (blog.example.com/x ->
/blog/x), the way wmd-straw's --recursive-subdomains lays them out side by side; when the prefix
collides with an existing top-level path of the main site, the full host name is used instead.
"""

import re
from dataclasses import dataclass, field

from django.conf import settings

from .content import is_wanted_content
from .ids import file_id_for, host_key, split_url
from .sanitize import LIBRARY_CDNS

REGEX_PATTERN = re.compile(r"^/(.+)/([imx]*)$", re.S)
MAX_PATTERN_LEN = 300


class FilterPattern:
    def __init__(self, raw: str):
        self.raw = raw.strip()
        if len(self.raw) > MAX_PATTERN_LEN:
            raise ValueError(f"pattern longer than {MAX_PATTERN_LEN} chars")
        m = REGEX_PATTERN.match(self.raw)
        if m:
            flags = 0
            for f in m.group(2):
                flags |= {"i": re.I, "m": re.M, "x": re.X}[f]
            self.regex = re.compile(m.group(1).replace("\\/", "/"), flags)  # raises re.error if invalid
            self.needle = None
        else:
            self.regex = None
            self.needle = self.raw.lower()

    def matches(self, url: str) -> bool:
        return bool(self.regex.search(url)) if self.regex else self.needle in url.lower()


def parse_patterns(text: str) -> list[FilterPattern]:
    return [FilterPattern(line) for line in (text or "").splitlines() if line.strip()]


def url_host(url: str) -> str:
    try:
        return host_key(split_url(url).hostname or "")
    except ValueError:
        return ""


@dataclass
class Scope:
    host: str
    prefixes: dict[str, str] = field(default_factory=dict)  # subdomain host -> "blog/"
    include: list[FilterPattern] = field(default_factory=list)
    exclude: list[FilterPattern] = field(default_factory=list)
    from_timestamp: str = ""
    include_documents: bool = False
    max_bytes: int = 5 * 1024 * 1024
    asset_hosts: frozenset[str] = LIBRARY_CDNS

    def __post_init__(self):
        self.host = host_key(self.host)
        self.prefixes = {host_key(h): p for h, p in self.prefixes.items()}

    @property
    def hosts(self) -> list[str]:
        return [self.host, *sorted(self.prefixes)]

    def in_site(self, url: str) -> bool:
        h = url_host(url)
        return h == self.host or h in self.prefixes

    def site_hosts(self) -> set[str]:
        return {self.host, *self.prefixes}

    def is_localizable_asset(self, url: str) -> bool:
        """A file on a well-known library CDN: restored from the archive and served locally."""
        return url_host(url) in self.asset_hosts

    def in_site_or_asset(self, url: str) -> bool:
        return self.in_site(url) or self.is_localizable_asset(url)

    def is_main(self, url: str) -> bool:
        return url_host(url) == self.host

    def file_id(self, url: str) -> str:
        host = url_host(url)
        if host in self.asset_hosts:
            return f"_ext/{host}/{file_id_for(url)}"
        prefix = self.prefixes.get(host, "")
        fid = file_id_for(url)
        return prefix + fid if prefix else fid

    def wanted(self, url: str) -> bool:
        if self.is_main(url) and file_id_for(url) == "":
            return True
        if self.is_localizable_asset(url):  # include filters are about the site's own URLs
            return not any(p.matches(url) for p in self.exclude)
        if any(p.matches(url) for p in self.exclude):
            return False
        return not self.include or any(p.matches(url) for p in self.include)

    def content_ok(self, url: str, mimetype: str = "", size: int | None = None) -> bool:
        """Only what a page is made of (see content.py); documents if opted in; nothing too large."""
        return is_wanted_content(
            url, mimetype, size, include_documents=self.include_documents, max_bytes=self.max_bytes
        )

    def in_date_range(self, timestamp: str) -> bool:
        return not self.from_timestamp or timestamp >= self.from_timestamp.ljust(14, "0")

    def subdomain_of_site(self, url: str) -> str | None:
        """A subdomain of the main host that is not (yet) in scope: candidate for the operator."""
        h = url_host(url)
        if h and h != self.host and h.endswith("." + self.host) and h not in self.prefixes:
            return h
        return None


def assign_prefixes(main_host: str, subdomains: list[str], main_top_segments: set[str]) -> dict[str, str]:
    main = host_key(main_host)
    prefixes = {}
    used = set(main_top_segments)
    for sub in sorted({host_key(s) for s in subdomains}):
        if sub == main or not sub.endswith("." + main):
            continue
        label = sub[: -len(main) - 1].replace(".", "-")
        candidate = label if label not in used else sub
        used.add(candidate)
        prefixes[sub] = candidate + "/"
    return prefixes


def scope_for(plan) -> Scope:
    return Scope(
        host=plan.source_host,
        prefixes=plan.subdomain_prefixes or {},
        include=parse_patterns(plan.include_patterns),
        exclude=parse_patterns(plan.exclude_patterns),
        from_timestamp=plan.from_timestamp,
        include_documents=plan.include_documents,
        max_bytes=settings.WAYBACK_MAX_FILE_BYTES,
    )
