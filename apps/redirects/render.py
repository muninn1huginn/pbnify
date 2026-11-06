"""A site's redirects as Caddyfile lines inside its site block (apps.deploy.caddy.caddy_site_config puts them
there, after the crawler access policy and before the files).

The rules sit in a `route`, whose directives run in the order written, so the order is the rule's priority and the
same as graph.resolve: exact rules first (requiring a query before not), then prefixes, longest first; within each,
by path. The same rules and files always give the same text, so a snippet changes only when one of them does.

The exact rules without a query (most of a site's, often thousands) are one `map` from the path to the target and
the status: a `redir` each would be a matcher run per rule. The map compares the path as it is, case and all, as
graph.resolve does (Caddy's path matcher would ignore the case). Caddy still walks a map row by row, and every
prefix or query rule is a matcher of its own, so a request costs more the more rules there are (one CPU, Caddy 2.11:
a page 28 000 → 3 200 requests a second with 30 400 rules, 2 200 with 1 000 prefixes).

So the pages do not pay for them: with the live release's files known (`served`, every address Caddy's file matcher
finds: a file, or a folder's index.html with or without the slash), a request for an address that exists goes
through only the rules that can answer it (an exact rule on that address, a prefix covering a file), and only a
request for one that does not exist goes through them all. Every request still gets the answer graph.resolve gives
(the rules left out for an existing address are the ones that never match one), and a page is back to ~20 000
requests a second. Without the files (the build is no longer on the platform) there is one route for every request.

Sources and destinations were checked by urls.py: a source is a decoded path with no Caddyfile syntax in it
(Caddy compares the decoded path, so /café/ matches however it was encoded), a destination is encoded and has no
braces. Prefixes are matched with path_regexp on the escaped prefix: no pattern ever comes from an operator.
"""

import re
from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import parse_qsl

from .urls import FORBIDDEN

HEADER = "# redirects (PBNify → Redirects)"
TARGET, STATUS = "pbnify_redirect", "pbnify_redirect_status"  # the map's outputs
# Caddy's file matcher on these finds exactly the addresses served() lists
EXISTS = "file {path} {path}index.html {path}/index.html"


@dataclass(frozen=True)
class Line:
    id: int
    path: str
    query: str
    match: str
    destination: str
    policy: str
    status: int


def order_key(r: Line) -> tuple:
    if r.match == "exact":
        return (0 if r.query else 1, r.path, r.query, r.id)
    return (2, -len(r.path), r.path, r.id)


def _target(r: Line, rest: str = "") -> str:
    base, sep, query = r.destination.partition("?")
    if r.policy == "preserve":
        return f"{base}{rest}{{?query}}"
    return f"{base}{rest}{sep}{query}"


def _regex(prefix: str) -> str:
    """An RE2 pattern for "the path starts with this prefix", the rest captured: every character literal."""
    return "^" + "".join(re.escape(c) if not c.isalnum() else c for c in prefix) + "(.*)$"


def _safe(r: Line) -> None:
    """The last check before the Caddyfile: urls.py lets no syntax through, but a value changed past it (in the
    database) must not become config. A map row in particular is lenient: a stray quote is read, not refused."""
    for value in (r.path, r.query, r.destination):
        if FORBIDDEN.search(value):
            raise ValueError(f"rule #{r.id}: {value!r} is not safe in the Caddyfile")


def served(files: Iterable[str]) -> frozenset[str]:
    """Every address Caddy's file matcher (EXISTS) finds in a build, from its files' relative paths: the file's own,
    and for an index.html its folder's, with and without the slash."""
    out = set()
    for rel in files:
        out.add("/" + rel)
        if rel == "index.html":
            out.add("/")
        elif rel.endswith("/index.html"):
            folder = "/" + rel.removesuffix("index.html")
            out |= {folder, folder.rstrip("/")}
    return frozenset(out)


def _answers_existing(r: Line, existing: list[str]) -> bool:
    """Whether the rule can answer a request for an address that exists (`existing`: served(), sorted)."""
    if r.match == "exact":
        i = bisect_left(existing, r.path)
        return i < len(existing) and existing[i] == r.path
    i = bisect_left(existing, r.path)  # the first address at or after the prefix: one starting with it, if any
    return i < len(existing) and existing[i].startswith(r.path)


def _route(rules: list[Line], i: str, suffix: str = "") -> tuple[list[str], list[str]]:
    """The named matchers and the route lines for `rules` (in priority order). `suffix` names this route's map, so
    two routes never share one."""
    target, status = f"{TARGET}{suffix}", f"{STATUS}{suffix}"
    matchers, route = [], []
    for r in (r for r in rules if r.match == "exact" and r.query):
        name = f"redirect_{r.id}"
        pairs = "".join(f"{i}\tquery `{k}={v}`\n" for k, v in parse_qsl(r.query, keep_blank_values=True))
        matchers.append(f"{i}@{name} {{\n{i}\tpath `{r.path}`\n{pairs}{i}}}\n")
        route.append(f"{i}\tredir @{name} {_target(r)} {r.status}\n")
    plain = [r for r in rules if r.match == "exact" and not r.query]
    if plain:
        rows = "".join(f"{i}\t\t`{r.path}` `{_target(r)}` {r.status}\n" for r in plain)
        matchers.append(f'{i}@{target} expression `{{{target}}} != ""`\n')
        route.append(f"{i}\tmap {{path}} {{{target}}} {{{status}}} {{\n{rows}{i}\t\tdefault \"\" \"\"\n{i}\t}}\n"
                     f"{i}\tredir @{target} {{{target}}} {{{status}}}\n")  # fmt: skip
    for r in (r for r in rules if r.match == "prefix"):
        name = f"redirect_{r.id}"
        matchers.append(f"{i}@{name} path_regexp {name} `{_regex(r.path)}`\n")
        route.append(f"{i}\tredir @{name} {_target(r, f'{{re.{name}.1}}')} {r.status}\n")
    return matchers, route


def render(rules: list[Line], indent: str = "\t", *, existing: frozenset[str] | None = None) -> str:
    """The site's redirect lines. `existing`: the addresses its live release serves (served()), when known."""
    if not rules:
        return ""
    for r in rules:
        _safe(r)
    i = indent
    rules = sorted(rules, key=order_key)
    if existing is None:
        matchers, route = _route(rules, i)
        return f"{i}{HEADER}\n" + "".join(matchers) + f"{i}route {{\n" + "".join(route) + f"{i}}}\n"
    known = sorted(existing)
    ahead = [r for r in rules if _answers_existing(r, known)]
    every_matchers, every_route = _route(rules, i)
    out = [f"{i}{HEADER}\n", f"{i}@pbnify_missing not {EXISTS}\n"]
    if ahead:
        ahead_matchers, ahead_route = _route(ahead, i, "_page")
        out += [f"{i}@pbnify_page {EXISTS}\n", *dict.fromkeys(every_matchers + ahead_matchers)]
        out += [f"{i}route @pbnify_page {{\n", *ahead_route, f"{i}}}\n"]
    else:
        out += every_matchers
    out += [f"{i}route @pbnify_missing {{\n", *every_route, f"{i}}}\n"]
    return "".join(out)
