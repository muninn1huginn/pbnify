"""A site's redirects as Caddyfile lines inside its site block (apps.deploy.caddy.caddy_site_config puts them
there, after the crawler access policy and before the files).

Everything sits in one `route`, whose directives run in the order written, so the order is the rule's priority
and the same as graph.resolve: exact rules first (requiring a query before not), then prefixes, longest first;
within each, by path. The same rules always give the same text, so a snippet changes only when a rule does.

The exact rules without a query (most of a site's, often thousands) are one `map` from the path to the target
and the status, looked up only when asked: a `redir` each would be a matcher run on every request, the site's
pages too (30 000 rules: ~9 ms a request, ~0.3 ms with the map; measured with Caddy 2.11). The map compares the
path as it is, case and all, as graph.resolve does (Caddy's path matcher would ignore the case).

Sources and destinations were checked by urls.py: a source is a decoded path with no Caddyfile syntax in it
(Caddy compares the decoded path, so /café/ matches however it was encoded), a destination is encoded and has no
braces. Prefixes are matched with path_regexp on the escaped prefix: no pattern ever comes from an operator.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl

from .urls import FORBIDDEN

HEADER = "# redirects (PBNify → Redirects)"
TARGET, STATUS = "pbnify_redirect", "pbnify_redirect_status"  # the map's outputs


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


def render(rules: list[Line], indent: str = "\t") -> str:
    if not rules:
        return ""
    for r in rules:
        _safe(r)
    i = indent
    rules = sorted(rules, key=order_key)
    plain = [r for r in rules if r.match == "exact" and not r.query]
    matchers, route = [], []
    for r in (r for r in rules if r.match == "exact" and r.query):
        name = f"redirect_{r.id}"
        pairs = "".join(f"{i}\tquery `{k}={v}`\n" for k, v in parse_qsl(r.query, keep_blank_values=True))
        matchers.append(f"{i}@{name} {{\n{i}\tpath `{r.path}`\n{pairs}{i}}}\n")
        route.append(f"{i}\tredir @{name} {_target(r)} {r.status}\n")
    if plain:
        rows = "".join(f"{i}\t\t`{r.path}` `{_target(r)}` {r.status}\n" for r in plain)
        matchers.append(f'{i}@{TARGET} expression `{{{TARGET}}} != ""`\n')
        route.append(f"{i}\tmap {{path}} {{{TARGET}}} {{{STATUS}}} {{\n{rows}{i}\t\tdefault \"\" \"\"\n{i}\t}}\n"
                     f"{i}\tredir @{TARGET} {{{TARGET}}} {{{STATUS}}}\n")  # fmt: skip
    for r in (r for r in rules if r.match == "prefix"):
        name = f"redirect_{r.id}"
        matchers.append(f"{i}@{name} path_regexp {name} `{_regex(r.path)}`\n")
        route.append(f"{i}\tredir @{name} {_target(r, f'{{re.{name}.1}}')} {r.status}\n")
    return f"{i}{HEADER}\n" + "".join(matchers) + f"{i}route {{\n" + "".join(route) + f"{i}}}\n"
