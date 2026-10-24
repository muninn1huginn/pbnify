"""A site's redirects as Caddyfile lines inside its site block (apps.deploy.caddy.caddy_site_config puts them
there, after the crawler access policy and before the files).

Everything sits in one `route`, whose directives run in the order written, so the order is the rule's priority
and the same as graph.resolve: exact rules first (requiring a query before not), then prefixes, longest first;
within each, by path. The same rules always give the same text, so a snippet changes only when a rule does.

Sources and destinations were checked by urls.py: a source is a decoded path with no Caddyfile syntax in it
(Caddy compares the decoded path, so /café/ matches however it was encoded), a destination is encoded and has no
braces. Prefixes are matched with path_regexp on the escaped prefix: no pattern ever comes from an operator.
"""

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl

HEADER = "# redirects (PBNify → Redirects)"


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


def render(rules: list[Line], indent: str = "\t") -> str:
    if not rules:
        return ""
    i = indent
    matchers, route = [], []
    for r in sorted(rules, key=order_key):
        name = f"redirect_{r.id}"
        if r.match == "prefix":
            matchers.append(f"{i}@{name} path_regexp {name} `{_regex(r.path)}`\n")
            route.append(f"{i}\tredir @{name} {_target(r, f'{{re.{name}.1}}')} {r.status}\n")
        elif r.query:
            pairs = "".join(f"{i}\tquery `{k}={v}`\n" for k, v in parse_qsl(r.query, keep_blank_values=True))
            matchers.append(f"{i}@{name} {{\n{i}\tpath `{r.path}`\n{pairs}{i}}}\n")
            route.append(f"{i}\tredir @{name} {_target(r)} {r.status}\n")
        else:
            route.append(f"{i}\tredir `{r.path}` {_target(r)} {r.status}\n")
    return f"{i}{HEADER}\n" + "".join(matchers) + f"{i}route {{\n" + "".join(route) + f"{i}}}\n"
