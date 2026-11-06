"""A site's rules as a graph, with no database or network: which rule answers a request, where a redirect leads
in the end, and what is wrong with a set of rules (validate). The same code checks a single new rule, a CSV
before it is applied and the site's rules before a deploy, and the Caddy snippet resolves requests the way
resolve() does (render.py: exact before prefix, the longest prefix first).
"""

from dataclasses import dataclass, field
from urllib.parse import parse_qsl

from .urls import destination_path, is_service

PERMANENT = {301, 308}
MAX_CHAIN = 10
# What Caddy holds and walks per site (render.py): ~100 MB of its memory at 30 000 rules; and every prefix or query
# rule is a matcher of its own on each request for an address the site does not serve.
MANY_RULES = 10_000
MANY_MATCHERS = 300


@dataclass(frozen=True)
class Rule:
    key: str  # the rule's id, or a CSV row's "row 3": what issues point at
    path: str
    destination: str
    status: int = 301
    match: str = "exact"
    query: str = ""  # an exact rule's required query (canonical)
    policy: str = "preserve"
    host: str = ""


@dataclass
class Issue:
    code: str
    severity: str  # "error" stops a deploy; "warning" is for the operator to read
    message: str
    rules: list[str] = field(default_factory=list)
    suggestion: list[dict] = field(default_factory=list)  # [{rule, destination}]: a chain shortened

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "message": self.message, "rules": self.rules,
                "suggestion": self.suggestion}  # fmt: skip


def _query_matches(required: str, given: str) -> bool:
    """Every pair the rule requires is in the request (in any order, other pairs allowed): Caddy's query matcher."""
    have = set(parse_qsl(given, keep_blank_values=True))
    return set(parse_qsl(required, keep_blank_values=True)) <= have


class Index:
    """A site's rules by path, so that answering a request costs a few lookups, not a pass over every rule (a
    site may hold tens of thousands after an import, and validate() resolves every rule's destination)."""

    def __init__(self, rules: list[Rule]):
        self.rules = rules
        self.exact: dict[str, list[Rule]] = {}
        self.prefix: dict[str, list[Rule]] = {}
        for r in rules:
            (self.prefix if r.match == "prefix" else self.exact).setdefault(r.path, []).append(r)
        self.lengths = sorted({len(p) for p in self.prefix}, reverse=True)  # the longest prefix first

    def prefixes_of(self, path: str, *, shorter: bool = False):
        """The prefix rules whose path starts this one, the longest first (shorter: not the path itself)."""
        for n in self.lengths:
            if n < len(path) or (n == len(path) and not shorter):
                yield from self.prefix.get(path[:n], ())


def resolve(rules: "Index | list[Rule]", path: str, query: str = "") -> tuple[Rule, str] | None:
    """The rule that answers a request for path?query and the URL it sends it to, or None. Exact rules first
    (those requiring a query before those that do not), then the longest prefix."""
    index = rules if isinstance(rules, Index) else Index(rules)
    exact = [r for r in index.exact.get(path, ()) if _query_matches(r.query, query)]
    if exact:
        rule = max(exact, key=lambda r: len(parse_qsl(r.query)))
        return rule, rule.destination
    rule = next(index.prefixes_of(path), None)
    if rule is not None:
        dest = rule.destination
        base, sep, dest_query = dest.partition("?")
        return rule, base + path[len(rule.path) :] + (sep + dest_query if sep else "")
    return None


def follow(rules: "Index | list[Rule]", start: Rule) -> tuple[list[tuple[Rule, str]], bool]:
    """The hops from a rule's destination on: [(rule, destination)], and whether they come back to a URL seen
    before (a loop). Stops at another site, at a URL no rule answers, or at MAX_CHAIN."""
    index = rules if isinstance(rules, Index) else Index(rules)
    hops = [(start, start.destination)]
    seen = {(start.path, start.query)}
    while len(hops) < MAX_CHAIN:
        dest = hops[-1][1]
        path = destination_path(dest)
        if path is None:
            return hops, False
        query = dest.partition("?")[2]
        if (path, query) in seen:
            return hops, True
        seen.add((path, query))
        nxt = resolve(index, path, query)
        if nxt is None:
            return hops, False
        hops.append(nxt)
    return hops, True


def validate(rules: list[Rule], *, pages: set[str] | None = None) -> list[Issue]:
    """Everything wrong (errors) or worth knowing (warnings) about a site's set of rules. `pages`: the paths the
    site serves, when known (a source that is a page, a destination that is none)."""
    issues: list[Issue] = []
    by_source: dict[tuple, list[Rule]] = {}
    for r in rules:
        by_source.setdefault((r.host, r.path, r.query, r.match), []).append(r)
        issues += _own(r, pages)
    for same in by_source.values():
        if len(same) > 1:
            dests = {r.destination for r in same}
            what = "different destinations" if len(dests) > 1 else "the same destination twice"
            issues.append(Issue("duplicate", "error", f"{same[0].path}: {len(same)} rules, {what}",
                                [r.key for r in same]))  # fmt: skip
    index = Index(rules)
    issues += _overlaps(index)
    issues += _chains(index)
    issues += _size(rules)
    return issues


def _size(rules: list[Rule]) -> list[Issue]:
    out = []
    if len(rules) > MANY_RULES:
        message = (f"{len(rules)} rules: Caddy keeps them all in memory on the site's server (~100 MB at 30 000); "
                   f"above {MANY_RULES}, drop the ones nobody asks for")  # fmt: skip
        out.append(Issue("many_rules", "warning", message))
    matchers = sum(r.match == "prefix" or bool(r.query) for r in rules)
    if matchers > MANY_MATCHERS:
        message = (f"{matchers} prefix or query rules: each is a check of its own on every request for an address "
                   "the site does not serve; exact rules cost far less")  # fmt: skip
        out.append(Issue("many_matchers", "warning", message))
    return out


def _own(r: Rule, pages: set[str] | None) -> list[Issue]:
    out = []

    def add(code, severity, message):
        out.append(Issue(code, severity, message, [r.key]))

    dest_path = destination_path(r.destination)
    if r.host:
        add("host", "error", "www. sends every request to the site already: write the path alone")
    if is_service(r.path):
        add("service", "error", f"{r.path} is the server's own (certificates, hidden files): never redirected")
    if r.match == "exact" and dest_path == r.path and r.destination.partition("?")[2] == r.query:
        add("same", "error", "The source and the destination are the same")
    if r.match == "prefix":
        if not r.path.endswith("/"):
            add("prefix_slash", "error", f"A prefix ends with / ({r.path}/), or /old would also take /older")
        if r.query:
            add("prefix_query", "error", "A prefix rule matches paths only: no query")
        if dest_path is not None and dest_path.startswith(r.path):
            add("prefix_loop", "error", f"{r.destination} is inside {r.path}: every page under it would loop")
    has_query = "?" in r.destination
    if r.policy == "preserve" and has_query:
        add("query_policy", "error", "The destination has its own query: choose 'The destination's own query'")
    if r.policy == "explicit" and not has_query:
        add("query_policy", "error", "'The destination's own query' needs a destination with a query")
    if r.status not in (301, 302, 307, 308):
        add("status", "error", "The status is 301, 302, 307 or 308")
    if pages is not None and r.match == "exact" and not r.query and r.path in pages:
        add("hides_page", "warning", f"{r.path} is a page of the site: the redirect hides it")
    if pages is not None and dest_path is not None and r.match == "exact" and dest_path not in pages:
        add("no_page", "warning", f"{dest_path} is not a page of the site (a redirect to a 404?)")
    return out


def _overlaps(index: Index) -> list[Issue]:
    """Prefix rules that take more than they seem to: an exact rule or a longer prefix inside them wins there."""
    inside: dict[int, list[Rule]] = {}
    for r in index.rules:
        for p in index.prefixes_of(r.path, shorter=True):
            inside.setdefault(id(p), []).append(r)
    out = []
    for p in index.rules:
        if p.match == "prefix" and (under := inside.get(id(p))):
            out.append(Issue("overlap", "warning",
                             f"{p.path} covers {len(under)} more specific rule(s), which win there: "
                             + ", ".join(r.path for r in under[:5]), [p.key, *(r.key for r in under)]))  # fmt: skip
    return out


def _chains(index: Index) -> list[Issue]:
    out, looped = [], set()
    for r in index.rules:
        hops, loop = follow(index, r)
        path = " → ".join([r.path, *(h[1] for h in hops)])
        if loop:
            members = frozenset(h[0].key for h in hops)
            if members in looped:
                continue
            looped.add(members)
            out.append(Issue("loop", "error", f"A loop: {path}", sorted(members)))
        elif len(hops) > 1:
            out.append(_chain(hops, path))
    return out


def _chain(hops: list[tuple[Rule, str]], path: str) -> Issue:
    """A chain A → B → C: every hop but the last sent straight to the end (A → C, B → C), only when every hop is
    permanent, of one kind (301 or 308: one may change the method, one keeps it), keeps the query the same way and
    is exact (a prefix's destination depends on the request); otherwise shown as it is. Never applied unasked."""
    final = hops[-1][1]
    statuses = {h[0].status for h in hops}
    policies = {h[0].policy for h in hops}
    safe = (statuses <= PERMANENT and len(statuses) == 1 and len(policies) == 1
            and all(h[0].match == "exact" for h in hops))  # fmt: skip
    message = f"A chain of {len(hops)} redirects: {path}"
    if not safe:
        message += " (temporary, mixed or prefix redirects: not shortened)"
    suggestion = [{"rule": rule.key, "destination": final} for rule, dest in hops if dest != final] if safe else []
    return Issue("chain", "warning", message, [h[0].key for h in hops], suggestion)
