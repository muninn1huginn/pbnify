"""A site's internal links as a graph, and what is wrong with it: pure functions over a scanned release.

A page is a node; a link is an edge to the page it ends on (after the site's redirects). Links in the menus,
header and footer count for reaching a page; links in the text are counted apart, since a page every menu
links to and no text mentions is still worth a link from the text.

Cycles are not problems: A → B → A is two pages that mention each other. What is reported is what costs a
visitor or a crawler something: a link to nothing, a detour through redirects, a page no link leads to, a group
of pages cut off from the home page, text crowded with links, one anchor for every link to a page.
"""

from collections import Counter, deque
from dataclasses import dataclass, field

from .crawl import Release
from .models import InterlinkSettings

MAX_LISTED = 20  # pages an issue names; the count says how many there are
REDIRECTS = {301, 302, 303, 307, 308}


@dataclass
class Counts:
    inbound: set = field(default_factory=set)  # other pages linking to it
    content_inbound: set = field(default_factory=set)
    outbound: set = field(default_factory=set)
    content_outbound: set = field(default_factory=set)
    depth: int | None = None


@dataclass
class Analysis:
    counts: dict[str, Counts]
    issues: list[dict]
    stats: dict


def _issue(code: str, severity: str, message: str, pages: list[str], **details) -> dict:
    return {"code": code, "severity": severity, "message": message, "count": len(pages),
            "pages": sorted(pages)[:MAX_LISTED], **details}  # fmt: skip


def target_of(link, pages: dict) -> str | None:
    """The page a link ends on, None when it ends on nothing of this site."""
    return link.final if link.final in pages else None


def _depths(counts: dict[str, Counts], start: str) -> None:
    if start not in counts:
        return
    counts[start].depth = 0
    queue = deque([start])
    while queue:
        here = queue.popleft()
        for nxt in sorted(counts[here].outbound):
            if counts[nxt].depth is None:
                counts[nxt].depth = counts[here].depth + 1
                queue.append(nxt)


def _groups(counts: dict[str, Counts], cut_off: set[str]) -> list[list[str]]:
    """The pages the home page cannot reach, in groups linked to each other (either way)."""
    groups, seen = [], set()
    for start in sorted(cut_off):
        if start in seen:
            continue
        group, queue = [], deque([start])
        seen.add(start)
        while queue:
            here = queue.popleft()
            group.append(here)
            for nxt in counts[here].outbound | counts[here].inbound:
                if nxt in cut_off and nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        groups.append(sorted(group))
    return groups


def analyze(release: Release, cfg: InterlinkSettings) -> Analysis:
    pages = release.pages
    counts = {p: Counts() for p in pages}
    broken: dict[str, set] = {}
    redirected: dict[str, set] = {}
    chains: dict[str, set] = {}
    loops: dict[str, set] = {}
    duplicate, noindexed, canonicalized = set(), {}, {}
    anchors: dict[str, Counter] = {}
    links = content_links = 0
    for page in pages.values():
        per_target = Counter()
        for link in page.links:
            links += link.count
            content_links += link.count if link.in_content else 0
            target = target_of(link, pages)
            where = link.target
            if link.status in REDIRECTS and link.final == "":
                loops.setdefault(where, set()).add(page.path)
                continue
            if target is None:
                if link.status in REDIRECTS and link.final.startswith(("http://", "https://")):
                    continue  # the site's own rule sends it to another site: on purpose
                broken.setdefault(where, set()).add(page.path)
                continue
            if link.status in REDIRECTS:
                (chains if link.hops > 1 else redirected).setdefault(where, set()).add(page.path)
            if target == page.path:
                continue
            c = counts[target]
            c.inbound.add(page.path)
            counts[page.path].outbound.add(target)
            if link.in_content:
                c.content_inbound.add(page.path)
                counts[page.path].content_outbound.add(target)
                per_target[target] += link.count
                anchors.setdefault(target, Counter())[link.anchor.casefold()] += link.count
                if pages[target].noindex:
                    noindexed.setdefault(target, set()).add(page.path)
                if pages[target].canonical:
                    canonicalized.setdefault(target, set()).add(page.path)
        duplicate |= {(page.path, t) for t, n in per_target.items() if n > 1}

    home = "/" if "/" in pages else None
    if home:
        _depths(counts, home)
    issues = []
    for target, sources in sorted(broken.items()):
        issues.append(_issue("broken_link", "error", f"Links to {target}, which the site does not serve",
                             sorted(sources), target=target))  # fmt: skip
    for target, sources in sorted(loops.items()):
        issues.append(_issue("redirect_loop", "error", f"Links to {target}, which redirects in a loop",
                             sorted(sources), target=target))  # fmt: skip
    for target, sources in sorted(chains.items()):
        issues.append(_issue("redirect_chain", "warning", f"Links to {target}, which takes several redirects to "
                             "reach its page: link to the page itself", sorted(sources), target=target))  # fmt: skip
    for target, sources in sorted(redirected.items()):
        issues.append(_issue("redirect_link", "info", f"Links to {target}, which redirects: link to where it ends",
                             sorted(sources), target=target))  # fmt: skip
    orphans = [p for p, c in counts.items() if not c.inbound and p != home]
    if orphans:
        issues.append(_issue("orphan", "warning", "No other page links to these pages", orphans))
    menu_only = [p for p, c in counts.items() if c.inbound and not c.content_inbound and p != home]
    if menu_only:
        issues.append(_issue("menu_only", "info", "Only menus link to these pages, no text does", menu_only))
    low = [p for p, c in counts.items() if 0 < len(c.inbound) < cfg.min_inbound and p != home]
    if low:
        issues.append(_issue("low_inbound", "info", f"Fewer than {cfg.min_inbound} pages link to these", low))
    crowded = [p for p, c in counts.items() if len(c.outbound) > cfg.max_outbound]
    if crowded:
        issues.append(_issue("many_outbound", "warning", f"More than {cfg.max_outbound} links on the page", crowded))
    if duplicate:
        issues.append(_issue("duplicate_link", "info", "The text links to the same page more than once",
                             sorted({s for s, _ in duplicate})))  # fmt: skip
    for target, sources in sorted(noindexed.items()):
        issues.append(_issue("noindex_target", "warning", f"The text links to {target}, which is noindex",
                             sorted(sources), target=target))  # fmt: skip
    for target, sources in sorted(canonicalized.items()):
        issues.append(_issue("canonical_target", "warning", f"Links to {target}, whose canonical is "
                             f"{pages[target].canonical}", sorted(sources), target=target))  # fmt: skip
    if home:
        cut_off = {p for p, c in counts.items() if c.depth is None}
        for group in _groups(counts, cut_off):
            if len(group) > 1:
                issues.append(_issue("isolated_group", "warning", f"{len(group)} pages link among themselves but "
                                     "cannot be reached from the home page", group))  # fmt: skip
        unreachable = [g[0] for g in _groups(counts, cut_off) if len(g) == 1 and counts[g[0]].inbound]
        if unreachable:
            issues.append(_issue("unreachable", "warning", "Linked only from pages the home page cannot reach",
                                 unreachable))  # fmt: skip
        deep = [p for p, c in counts.items() if c.depth is not None and c.depth > cfg.max_depth]
        if deep:
            issues.append(_issue("deep", "info", f"More than {cfg.max_depth} clicks from the home page", deep))
        if not counts[home].outbound and len(pages) > 1:
            issues.append(_issue("home_no_links", "error", "The home page links to no other page", [home]))
    for target, seen in sorted(anchors.items()):
        total = sum(seen.values())
        anchor, n = seen.most_common(1)[0]
        if total >= 4 and n / total > cfg.anchor_repeat_share:
            issues.append(_issue("anchor_concentration", "warning", f"{n} of the {total} links to {target} in "
                                 f"the text say “{anchor}”", [target], target=target, anchor=anchor))  # fmt: skip
    if release.sitemap_missing:
        issues.append(_issue("sitemap_missing", "warning", "The sitemap lists addresses the site does not serve",
                             release.sitemap_missing))  # fmt: skip
    if release.sitemap:
        unlisted = [p for p, page in pages.items() if p not in release.sitemap and not page.noindex
                    and not page.canonical]  # fmt: skip
        if unlisted:
            issues.append(_issue("not_in_sitemap", "info", "Indexable pages the sitemap does not list", unlisted))

    stats = {
        "pages": len(pages), "links": links, "content_links": content_links,
        "orphans": len(orphans), "broken": sum(len(s) for s in broken.values()),
        "redirects": sum(len(s) for s in (*redirected.values(), *chains.values())),
        "parsed": release.parsed, "reused": release.reused, "in_sitemap": len(release.sitemap),
        "errors": sum(i["severity"] == "error" for i in issues),
        "warnings": sum(i["severity"] == "warning" for i in issues),
    }  # fmt: skip
    return Analysis(counts, issues, stats)
