"""A site's effective crawler policy, its Caddy directives, and the same decision in Python.

Precedence per rule: a running experiment the site takes part in, then the site's override, then the rule's
own action if it is enabled. Within the policy: Allow rules and search engines are exempt from every answering
matcher; the answering actions take precedence in ACTION_STATUS order (403 before 429, as always); Log Only
changes nothing but turns the site's access log on.

An answer carries a response template when the variant names one or its status has a default; otherwise it is
the bare status, as before templates existed. A controlled experiment scopes its variants to its test
sources: the site has two policies, the ordinary one for everyone and the experiment's for those addresses,
rendered as matchers that exclude each other by client IP. A site with neither renders exactly as it always did.

A gate (AccessGate) comes before everything: a site behind one answers every client it does not let in (by
User-Agent, or by address: published IP lists, Network Sources groups, the platform's own address and the node's
loopback) with its template, search engines and people included; whom it lets in meets the rest of the policy.

Network rules come next: a request from a network rule's addresses gets its answer whatever its
User-Agent, whichever policy would answer it otherwise (precedence per rule as above: the site's override, then
the rule if enabled). Only search engines' User-Agents are exempt, as from every answer. No network rule's group
may hold the platform's own address: its health checks after each apply would be answered too.

`classify` / `decide` make the decision Caddy makes from the rendered config, so metrics read from access logs,
the simulator and the tests can check one against the other.
"""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property

from django.conf import settings

from . import templates as tpl
from .models import (
    ACTION_STATUS,
    BLOCKING,
    NETWORK_ACTIONS,
    WITH_RETRY_AFTER,
    AccessGate,
    Action,
    Category,
    CrawlerRule,
    Experiment,
    GateSite,
    NetworkRule,
    NetworkSource,
    SiteCrawlerOverride,
    SiteNetworkOverride,
)
from .signatures import BROWSER_SAMPLES, SEARCH_ENGINE_SAMPLES, SEARCH_ENGINE_TOKENS
from .sources import contains
from .templates import TemplateRef

RE2_SPECIAL = set(r"\.+*?()|[]{}^$")
# Constructs Python accepts and Caddy's RE2 does not (lookarounds, backreferences, possessive/atomic groups).
NOT_RE2 = re.compile(r"\(\?[=!<>]|\(\?<[=!]|\(\?P=|\\[1-9]|[*+?}]\+|\(\?>")
# More of them, which Caddy refuses when it loads the config (so every apply would fail) or reads otherwise than
# Python: escapes RE2 lacks, the a/u/x flags and (?#…) comments, POSIX classes ([[:alpha:]] is a plain set in
# Python), and `{$` (the Caddyfile parser substitutes an environment variable there before RE2 sees it).
NOT_RE2_SYNTAX = re.compile(r"(?<!\\)(?:\\\\)*\\[ZNuU]|\(\?[a-zA-Z-]*[aux]|\(\?#|\[:\^?[a-z]+:\]|\{\$")
RE2_MAX_REPEAT = 1000  # RE2's limit on a counted repetition, nested ones multiplied: (a{100}){100} is refused


def _repeat_too_large(pattern: str) -> bool:
    """Whether nested counted repetitions multiply past what RE2 accepts (Go's regexp/syntax repeatIsValid)."""
    from re import _constants as c
    from re import _parser

    def ok(items, budget):
        for op, av in items:
            if op in (c.MAX_REPEAT, c.MIN_REPEAT, getattr(c, "POSSESSIVE_REPEAT", None)):
                lo, hi, sub = av
                m = lo if hi == c.MAXREPEAT else hi
                if m > 1:
                    if m > budget:
                        return False
                    if not ok(sub, budget // m):
                        return False
                elif not ok(sub, budget):
                    return False
            elif op == c.SUBPATTERN and not ok(av[-1], budget):
                return False
            elif op == c.BRANCH and not all(ok(alt, budget) for alt in av[1]):
                return False
        return True

    return not ok(_parser.parse(pattern), RE2_MAX_REPEAT)


class InvalidRule(ValueError):
    pass


# Site snippets are always imported (the node's Caddyfile: `import /etc/caddy/sites/*.caddy`), and Caddy's
# import eats a backslash that stands right before a brace: `\{` would reach RE2 as `{`, a quantifier ("Bot{1}"
# would match "Bot"). Literal braces are therefore written as hex escapes, which RE2 and Python read alike.
LITERAL_BRACES = {"{": r"\x7b", "}": r"\x7d"}


def escape(text: str) -> str:
    return "".join(LITERAL_BRACES.get(c) or (f"\\{c}" if c in RE2_SPECIAL else c) for c in text)


def brace_safe(regex: str) -> str:
    r"""A regular expression with its escaped braces (`\{`, `\}`) as hex escapes: the same expression, which
    survives Caddy's import unchanged. Quantifier braces stay as they are."""
    out, i = [], 0
    while i < len(regex):
        pair = regex[i : i + 2]
        if regex[i] == "\\" and len(pair) == 2:
            out.append(LITERAL_BRACES.get(pair[1], pair))
            i += 2
        else:
            out.append(regex[i])
            i += 1
    return "".join(out)


def rule_regex(pattern: str, match: str) -> str:
    """The rule's expression, as both Caddy (rendered) and Python (classify, validation) use it."""
    return brace_safe(pattern) if match == CrawlerRule.Match.REGEX else escape(pattern)


def combined(regexes: list[str]) -> str:
    return "(?i)(?:" + "|".join(regexes) + ")"


SEARCH_ENGINE_RE = combined([escape(t) for t in SEARCH_ENGINE_TOKENS])


def validate_pattern(pattern: str, match: str) -> None:
    if not pattern or any(c in pattern for c in '`"\n\r\t') or not pattern.isprintable() or not pattern.isascii():
        raise InvalidRule("The pattern must be printable ASCII without quotes, backticks or line breaks")
    if match == CrawlerRule.Match.CONTAINS:
        if len(pattern.strip()) < 3:
            raise InvalidRule("A substring this short would match far more clients than intended")
        return
    if NOT_RE2.search(pattern):
        raise InvalidRule("Lookarounds, backreferences and possessive groups are not supported by Caddy (RE2)")
    if re.search(r"\\[{}]", brace_safe(pattern)):
        # an escaped backslash right before a quantifier brace ("a\\{2}"): Caddy's import would eat that backslash
        raise InvalidRule(r"A brace right after an escaped backslash: write the backslash as \x5c")
    not_re2 = InvalidRule(
        "Not supported by Caddy (RE2): \\Z \\N \\u \\U, the a/u/x flags, (?#…), [[:class:]], {$…} "
        f"or repetitions over {RE2_MAX_REPEAT}"
    )
    if NOT_RE2_SYNTAX.search(pattern):  # before compiling: Python warns on "[[:alpha:]]"
        raise not_re2
    try:
        compiled = re.compile(f"(?i){pattern}")
    except re.error as exc:
        raise InvalidRule(f"Invalid regular expression: {exc}") from exc
    if _repeat_too_large(pattern):
        raise not_re2
    if compiled.search(""):
        raise InvalidRule("The expression matches an empty User-Agent, so it matches everything")
    if refused := caddy_refuses(combined([rule_regex(pattern, match)])):
        raise InvalidRule(f"Caddy refuses the expression: {refused}")


def caddy_refuses(regex: str) -> str | None:
    """Why Caddy refuses the expression, compiled the way the nodes compile it (header_regexp, Go's regexp): the
    checks above approximate RE2, this is the real one. None: accepted, or no caddy binary here (the app image has
    one; the nodes' `caddy validate` at apply is the last word either way)."""
    caddy = shutil.which("caddy")
    if not caddy:
        return None
    matcher = {"header_regexp": {"User-Agent": {"pattern": regex}}}
    config = {"apps": {"http": {"servers": {"check": {"listen": [":0"], "routes": [{"match": [matcher]}]}}}}}
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
        json.dump(config, f)
        f.flush()
        try:
            proc = subprocess.run([caddy, "validate", "--config", f.name], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
    if proc.returncode == 0:
        return None
    error = proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "refused"
    return error.rsplit("error parsing regexp: ", 1)[-1][:300]


def validate_rule(*, pattern: str, match: str, category: str, action: str) -> None:
    """Refuse what would block search engines or people, whichever way the rule is reached later."""
    validate_pattern(pattern, match)
    if category == Category.SEARCH_ENGINES and action in BLOCKING:
        raise InvalidRule("Search engines can only be allowed or logged")
    hits = re.compile(f"(?i){rule_regex(pattern, match)}")
    if any(hits.search(ua) for ua in BROWSER_SAMPLES):
        raise InvalidRule("The pattern matches ordinary browsers: it would turn visitors away")
    if any(hits.search(ua) for ua in SEARCH_ENGINE_SAMPLES):
        if category != Category.SEARCH_ENGINES:
            raise InvalidRule("The pattern matches a search engine's User-Agent: file it under Search Engines")


NETWORK = "network"  # an Entry's category when it comes from a network rule
GATE = "gate"  # an Entry's category when it is a gate's answer to everyone it does not let in
GATE_STATUSES = (403, 404, 410, 500, 503)  # a gate answers flat: no 429 (a rate limit for a User-Agent rule)
LOOPBACK = ("127.0.0.0/8", "::1/128")  # the node itself: checks run there; behind a tunnel Caddy resolves the visitor


def validate_network_action(action: str) -> None:
    if action not in NETWORK_ACTIONS:
        raise InvalidRule("A network rule answers 403, 404, 410, 500 or 503, logs, or allows")


def check_network_group(group: str, extra: list[str] | tuple[str, ...] = ()) -> None:
    """Refuse a network rule's group that holds the platform's own address (with `extra` networks about to join
    it): the health checks after every apply come from there, would be answered too, and roll every site back."""
    platform = settings.PLATFORM_PUBLIC_IP
    if not platform:
        return
    nets = [*NetworkSource.objects.filter(group=group, enabled=True).values_list("cidr", flat=True), *extra]
    if hit := next((n for n in nets if contains([n], platform)), None):
        raise InvalidRule(f"{hit} in “{group}” holds the platform's own address ({platform}): its checks after "
                          "each apply would be answered too")  # fmt: skip


def check_sources_join(pairs: list[tuple[str, str]]) -> None:
    """(cidr, group) pairs about to be enabled: refused when one joins a network rule's group with the platform's
    address in it (check_network_group)."""
    ruled = set(NetworkRule.objects.filter(group__in={g for _, g in pairs}).values_list("group", flat=True))
    for group in sorted(ruled):
        check_network_group(group, [c for c, g in pairs if g == group])


@dataclass(frozen=True)
class Entry:
    rule_id: int
    name: str
    category: str
    regex: str
    action: str
    source: str  # default | site | experiment:<id>:<variant key>
    retry_after: int = 3600
    rate_events: int = 60
    rate_window: int = 60
    sample_user_agent: str = ""
    template: TemplateRef | None = None  # the variant's own; else the status's default (AccessPolicy.template_for)
    networks: tuple[str, ...] = ()  # a network rule's: the CIDRs it answers (category NETWORK, no regex)


@dataclass(frozen=True)
class Decision:
    """What a client is answered: the action, the rule that decided, the status and page, which policy applied."""

    action: str | None
    entry: Entry | None
    status: int | None  # None: the site itself answers (usually 200)
    template: TemplateRef | None
    scoped: bool  # decided by a controlled experiment's policy (the client is in its sources)


@dataclass(frozen=True)
class Gate:
    """Who a gate lets in, and its answer (an Entry of category GATE) to everyone else."""

    entry: Entry  # its networks: the addresses let in (its lists and groups, the platform's own, the node's loopback)
    regexes: tuple[str, ...]  # User-Agents let in

    @property
    def networks(self) -> tuple[str, ...]:
        return self.entry.networks

    @cached_property
    def _user_agents(self) -> re.Pattern | None:
        return re.compile(combined(list(self.regexes))) if self.regexes else None

    def admits(self, user_agent: str, ip: str | None) -> bool:
        if self._user_agents is not None and self._user_agents.search(user_agent or ""):
            return True
        return contains(self.networks, ip)

    def render(self, i: str) -> str:
        ua = f"{i}\tnot header_regexp User-Agent `{combined(list(self.regexes))}`\n" if self.regexes else ""
        return f"{i}@crawler_gate {{\n{ua}{i}\tnot client_ip {' '.join(self.networks)}\n{i}}}\n"


@dataclass
class AccessPolicy:
    entries: list[Entry] = field(default_factory=list)
    in_experiment: bool = False
    defaults: dict[int, TemplateRef] = field(default_factory=dict)  # status -> default template
    # A controlled experiment: `scoped` answers clients in `scope` (CIDRs; empty = nobody), this policy the rest.
    scope: tuple[str, ...] | None = None
    scoped: "AccessPolicy | None" = None
    # Network rules in force on the site (never Allow): decided by client address before everything else.
    networks: list[Entry] = field(default_factory=list)
    gate: Gate | None = None  # before even the network rules: everyone it does not let in gets its answer

    def of(self, action: str) -> list[Entry]:
        return [e for e in self.entries if e.action == action]

    @property
    def acting(self) -> list[Entry]:
        """Entries that change or record something; Allow alone only exempts clients from them."""
        return [e for e in self.entries if e.action != Action.ALLOW]

    @property
    def logging(self) -> bool:
        """The access log is on wherever a rule acts or an experiment measures the site."""
        return (self.in_experiment or bool(self.acting or self.networks or self.gate)
                or bool(self.scoped and self.scoped.logging))  # fmt: skip

    @property
    def network_answers(self) -> list[Entry]:
        return [e for e in self.networks if e.action in BLOCKING]

    def template_for(self, entry: Entry) -> TemplateRef | None:
        status = ACTION_STATUS.get(entry.action)
        if status is None:
            return None
        if entry.template is not None and entry.template.status == status:
            return entry.template
        return self.defaults.get(status)

    @property
    def uses_templates(self) -> bool:
        gate = [self.gate.entry] if self.gate else []
        own = any(self.template_for(e) for e in [*gate, *self.entries, *self.networks] if e.action in BLOCKING)
        return own or bool(self.scoped and self.scope and self.scoped.uses_templates)

    @property
    def extended(self) -> bool:
        """Rendered as one `handle` per answer (templates, scopes, networks); otherwise the original `respond`s."""
        return self.scope is not None or self.uses_templates or bool(self.network_answers) or self.gate is not None

    @property
    def exempt_regex(self) -> str:
        regexes = [escape(t) for t in SEARCH_ENGINE_TOKENS] + [e.regex for e in self.of(Action.ALLOW)]
        return combined(list(dict.fromkeys(regexes)))

    def in_scope(self, ip: str | None) -> bool:
        return self.scoped is not None and bool(self.scope) and contains(self.scope, ip)

    def network_entry(self, user_agent: str, ip: str | None) -> Entry | None:
        """The network rule this client address falls under, an answering one first in precedence order (as the
        handles are written); None for a search engine's User-Agent, exempt like from every answer."""
        if not ip or not self.networks or re.search(SEARCH_ENGINE_RE, user_agent or ""):
            return None
        for action in (*ACTION_STATUS, Action.LOG):
            if entry := next((e for e in self.networks if e.action == action and contains(e.networks, ip)), None):
                return entry
        return None

    def _decide(self, user_agent: str, ip: str | None) -> tuple["AccessPolicy", str | None, Entry | None]:
        """(the policy that decided, its action, the entry): a network rule's answer, else the experiment's policy
        for its sources or this one, by User-Agent; a network rule that only logs counts when nothing else acts."""
        if self.gate is not None and not self.gate.admits(user_agent, ip):
            return self, self.gate.entry.action, self.gate.entry
        net = self.network_entry(user_agent, ip)
        if net is not None and net.action in BLOCKING:
            return self, net.action, net
        policy = self.scoped if self.in_scope(ip) else self
        action, entry = policy._by_user_agent(user_agent)
        if action is None and net is not None:
            return self, net.action, net
        return policy, action, entry

    def classify(self, user_agent: str, ip: str | None = None) -> tuple[str | None, Entry | None]:
        """What the rendered config answers this User-Agent (from this client address): an action or None."""
        _, action, entry = self._decide(user_agent, ip)
        return action, entry

    def _by_user_agent(self, user_agent: str) -> tuple[str | None, Entry | None]:
        ua = user_agent or ""

        def first(action):
            return next((e for e in self.of(action) if re.search(f"(?i){e.regex}", ua)), None)

        if re.search(self.exempt_regex, ua):
            return Action.ALLOW, first(Action.ALLOW)
        for action in (*ACTION_STATUS, Action.LOG):
            if entry := first(action):
                return action, entry
        return None, None

    def decide(self, user_agent: str, ip: str | None = None) -> Decision:
        policy, action, entry = self._decide(user_agent, ip)
        answered = entry is not None and action in BLOCKING
        return Decision(action, entry, ACTION_STATUS.get(action) if answered else None,
                        policy.template_for(entry) if answered else None, policy is not self)  # fmt: skip

    def render(self, indent: str = "\t") -> str:
        """Caddyfile lines inside the site block. Patterns go in backticks: Caddy takes them verbatim."""
        if self.extended:
            return self._render_extended(indent)
        if not any(self.of(a) for a in BLOCKING):
            return ""
        i = indent
        out = [f"{i}# crawler access policy (PBNify → Crawler Access)\n"]

        def matcher(name: str, regexes: list[str]) -> None:
            out.append(f"{i}@{name} {{\n{i}\theader_regexp User-Agent `{combined(regexes)}`\n"
                       f"{i}\tnot header_regexp User-Agent `{self.exempt_regex}`\n{i}}}\n")  # fmt: skip

        if forbid := self.of(Action.FORBID):
            matcher("crawler_forbid", [e.regex for e in forbid])
            out.append(f"{i}respond @crawler_forbid 403\n")
        for action in (a for a in BLOCKING if a not in (Action.FORBID, Action.THROTTLE)):
            for seconds, group in _by_retry_after(action, self.of(action)):
                name = f"crawler_{action}" + (f"_{seconds}" if seconds else "")
                matcher(name, [e.regex for e in group])
                if seconds:
                    out.append(f'{i}header @{name} Retry-After "{seconds}"\n')
                out.append(f"{i}respond @{name} {ACTION_STATUS[action]}\n")
        throttle = self.of(Action.THROTTLE)
        if throttle and settings.CRAWLER_RATE_LIMIT_PLUGIN:
            # github.com/mholt/caddy-ratelimit: a real per-client limit, one zone per rule
            out.append(f"{i}rate_limit {{\n")
            for e in throttle:
                out.append(f"{i}\tzone crawler_{e.rule_id} {{\n{i}\t\tmatch {{\n"
                           f"{i}\t\t\theader_regexp User-Agent `(?i){e.regex}`\n"
                           f"{i}\t\t\tnot header_regexp User-Agent `{self.exempt_regex}`\n{i}\t\t}}\n"
                           f"{i}\t\tkey {{remote_host}}\n{i}\t\tevents {e.rate_events}\n"
                           f"{i}\t\twindow {e.rate_window}s\n{i}\t}}\n")  # fmt: skip
            out.append(f"{i}}}\n")
        elif throttle:
            # Stock Caddy has no rate limiter: every matching request is told to come back after Retry-After.
            for seconds in sorted({e.retry_after for e in throttle}):
                name = f"crawler_throttle_{seconds}"
                matcher(name, [e.regex for e in throttle if e.retry_after == seconds])
                out.append(f'{i}header @{name} Retry-After "{seconds}"\n{i}respond @{name} 429\n')
        return "".join(out)

    def _render_extended(self, indent: str) -> str:
        i = indent
        body = self._gate(i) + self._network_groups(i)
        # a rate limiter is not a handle, so it would see the requests the network handles answer: it skips them
        answered = " ".join(sorted({n for e in self.network_answers for n in e.networks}))
        skip = f"not client_ip {answered}" if answered else ""
        if self.scope is not None:
            nets = " ".join(self.scope)
            body += self._groups(i, "crawler_", f"not client_ip {nets}" if nets else "", skip)
            if nets:  # an empty scope answers nobody from the experiment's policy
                body += self.scoped._groups(i, "crawler_test_", f"client_ip {nets}", skip)
        else:
            body += self._groups(i, "crawler_", "", skip)
        return f"{i}# crawler access policy (PBNify → Crawler Access)\n{body}" if body else ""

    def _gate(self, i: str) -> str:
        if self.gate is None:
            return ""
        e = self.gate.entry
        seconds = e.retry_after if e.action in WITH_RETRY_AFTER else 0
        return self.gate.render(i) + self._handle(i, "crawler_gate", e.action, seconds, self.template_for(e))

    def _network_groups(self, i: str) -> str:
        """The network rules' answers, first: one matcher by client address per (action, page, Retry-After), with
        search engines' User-Agents exempt."""
        out = []
        for action in BLOCKING:
            groups: dict[tuple, list[Entry]] = {}
            for e in (e for e in self.network_answers if e.action == action):
                groups.setdefault(self._answer_key(e), []).append(e)
            for n, ((_, seconds), group) in enumerate(groups.items(), start=1):
                nets = " ".join(sorted({net for e in group for net in e.networks}))
                name = f"crawler_net_{action}_{n}"
                out.append(f"{i}@{name} {{\n{i}\tclient_ip {nets}\n"
                           f"{i}\tnot header_regexp User-Agent `{SEARCH_ENGINE_RE}`\n{i}}}\n")  # fmt: skip
                out.append(self._handle(i, name, action, seconds, self.template_for(group[0])))
        return "".join(out)

    def _answer_key(self, e: Entry) -> tuple:
        """Entries answered alike share a matcher: the same page and the same Retry-After."""
        page = self.template_for(e)
        return (page.key if page else "", e.retry_after if e.action in WITH_RETRY_AFTER else 0)

    @staticmethod
    def _handle(i: str, name: str, action: str, seconds: int, page: TemplateRef | None) -> str:
        out = [f"{i}handle @{name} {{\n"]
        if seconds:
            out.append(f'{i}\theader Retry-After "{seconds}"\n')
        status = ACTION_STATUS[action]
        if page:
            out.append(tpl.header_lines(page, i + "\t") + tpl.heredoc(page.body, status, i + "\t"))
        else:
            out.append(f"{i}\trespond {status}\n")
        out.append(f"{i}}}\n")
        return "".join(out)

    def _groups(self, i: str, prefix: str, ip_clause: str, limit_skip: str = "") -> str:
        """One matcher and one `handle` per (action, page, Retry-After), in precedence order: handles are
        exclusive and tried in the order written, as `classify` tries the actions."""
        out = []
        extra = f"{i}\t{ip_clause}\n" if ip_clause else ""
        for action in BLOCKING:
            entries = self.of(action)
            if not entries:
                continue
            if action == Action.THROTTLE and settings.CRAWLER_RATE_LIMIT_PLUGIN:
                out.append(self._rate_limit(i, prefix, entries, [c for c in (ip_clause, limit_skip) if c]))
                continue
            groups: dict[tuple, list[Entry]] = {}
            for e in entries:
                groups.setdefault(self._answer_key(e), []).append(e)
            for n, ((_, seconds), group) in enumerate(groups.items(), start=1):
                name = f"{prefix}{action}_{n}"
                out.append(f"{i}@{name} {{\n{i}\theader_regexp User-Agent `{combined([e.regex for e in group])}`\n"
                           f"{i}\tnot header_regexp User-Agent `{self.exempt_regex}`\n{extra}{i}}}\n")  # fmt: skip
                out.append(self._handle(i, name, action, seconds, self.template_for(group[0])))
        return "".join(out)

    def _rate_limit(self, i: str, prefix: str, entries: list[Entry], clauses: list[str]) -> str:
        """github.com/mholt/caddy-ratelimit answers with its own empty 429: no page there."""
        out = [f"{i}rate_limit {{\n"]
        scope = "".join(f"{i}\t\t\t{c}\n" for c in clauses)
        for e in entries:
            out.append(f"{i}\tzone {prefix}{e.rule_id} {{\n{i}\t\tmatch {{\n"
                       f"{i}\t\t\theader_regexp User-Agent `(?i){e.regex}`\n"
                       f"{i}\t\t\tnot header_regexp User-Agent `{self.exempt_regex}`\n{scope}"
                       f"{i}\t\t}}\n{i}\t\tkey {{remote_host}}\n{i}\t\tevents {e.rate_events}\n"
                       f"{i}\t\twindow {e.rate_window}s\n{i}\t}}\n")  # fmt: skip
        out.append(f"{i}}}\n")
        return "".join(out)

    def access_hash(self) -> str:
        """What the site's snippet must carry for this policy: its rules and the access log's form (a new form,
        ACCESS_LOG_FORM, makes every site due for an apply: that is how it reaches them all)."""
        return hashlib.sha256(f"{ACCESS_LOG_FORM}\n{self.render()}".encode()).hexdigest()


def _by_retry_after(action: str, entries: list[Entry]) -> list[tuple[int, list[Entry]]]:
    """Entries of an action that sends Retry-After, grouped by its value; others as one group (0)."""
    if action not in WITH_RETRY_AFTER:
        return [(0, entries)] if entries else []
    return [(sec, [e for e in entries if e.retry_after == sec]) for sec in sorted({e.retry_after for e in entries})]


# change it with access_log_block: every site is then applied again. 10 MiB × 3 files a site at most: 50 sites on a
# server are ≤ 1.5 GB of logs, and the hourly collection reads far less than a file an hour (docs/TRAFFIC.md)
ACCESS_LOG_FORM = "json, every request, 10MiB x3"
ACCESS_LOG_ROLL_MIB, ACCESS_LOG_KEEP = 10, 3


def access_log_block(path: str, indent: str = "\t") -> str:
    i = indent
    return (f"{i}log {{\n{i}\toutput file {path} {{\n{i}\t\tmode 0640\n{i}\t\troll_size {ACCESS_LOG_ROLL_MIB}MiB\n"
            f"{i}\t\troll_keep {ACCESS_LOG_KEEP}\n"
            f"{i}\t}}\n{i}\tformat json\n{i}}}\n")  # fmt: skip


@dataclass(frozen=True)
class _Tested:
    """A running experiment's say on one site: the variant's action and page for its rules, and its scope."""

    exp_id: int
    key: str
    action: str
    template_id: int | None
    rule_ids: tuple[int, ...]
    scope: tuple[str, ...] | None  # controlled: the enabled sources' networks; otherwise None (every client)


def policies_for(sites) -> dict[int, AccessPolicy]:
    """{site id: effective policy} for many sites in a fixed number of queries, whatever their number. `sites` is
    a queryset (used as a subquery) or a list of sites."""
    from .models import ExperimentAssignment

    # a queryset goes in as a subquery of its ids, whatever it selects (no list of ids sent back to the database)
    site_filter = {"site__in": sites if isinstance(sites, list | tuple) else sites.values("pk")}
    rules = list(CrawlerRule.objects.all())
    overrides: dict[int, dict[int, str]] = defaultdict(dict)
    for site_id, rule_id, action in SiteCrawlerOverride.objects.filter(**site_filter).values_list(
            "site_id", "rule_id", "action"):  # fmt: skip
        overrides[site_id][rule_id] = action
    net_rules = list(NetworkRule.objects.all())
    net_overrides: dict[int, dict[int, str]] = defaultdict(dict)
    group_nets: dict[str, list[str]] = defaultdict(list)
    if net_rules:  # no network rule: no more queries
        for site_id, rule_id, action in SiteNetworkOverride.objects.filter(**site_filter).values_list(
                "site_id", "rule_id", "action"):  # fmt: skip
            net_overrides[site_id][rule_id] = action
        for group, cidr in NetworkSource.objects.filter(group__in={r.group for r in net_rules}, enabled=True).order_by(
                "cidr").values_list("group", "cidr"):  # fmt: skip
            group_nets[group].append(cidr)
    assignments = list(ExperimentAssignment.objects.filter(**site_filter, experiment__status=Experiment.Status.RUNNING)
                       .values_list("site_id", "experiment_id", "experiment__environment", "variant__action",
                                    "variant__key", "variant__template_id"))  # fmt: skip
    exp_ids = {a[1] for a in assignments}
    tested_rules: dict[int, list[int]] = defaultdict(list)
    for exp_id, rule_id in Experiment.rules.through.objects.filter(experiment_id__in=exp_ids).values_list(
            "experiment_id", "crawlerrule_id"):  # fmt: skip
        tested_rules[exp_id].append(rule_id)
    scopes: dict[int, list[str]] = defaultdict(list)
    for exp_id, cidr in Experiment.sources.through.objects.filter(
            experiment_id__in=exp_ids, networksource__enabled=True).values_list(
            "experiment_id", "networksource__cidr"):  # fmt: skip
        scopes[exp_id].append(cidr)
    defaults = tpl.defaults()
    pages = tpl.current_refs({a[5] for a in assignments if a[5]})
    tested: dict[int, _Tested] = {}
    for site_id, exp_id, environment, action, key, template_id in assignments:
        scope = tuple(sorted(scopes[exp_id])) if environment == Experiment.Environment.CONTROLLED else None
        tested[site_id] = _Tested(exp_id, key, action, template_id, tuple(tested_rules[exp_id]), scope)
    gate_of = dict(GateSite.objects.filter(**site_filter, gate__enabled=True).values_list("site_id", "gate_id"))
    gates = _gates(set(gate_of.values()))
    ids = [s.pk for s in sites] if isinstance(sites, list | tuple) else list(sites.values_list("pk", flat=True))
    # Most sites have the same settings (no override, no experiment): they share one policy object, built once,
    # so its rendering and hash can be computed once too (see pending_sites). Policies are not changed afterwards.
    shared: dict[tuple, AccessPolicy] = {}
    out = {}
    for site_id in ids:
        key = (tuple(sorted(overrides[site_id].items())), tested.get(site_id),
               tuple(sorted(net_overrides[site_id].items())), gate_of.get(site_id))  # fmt: skip
        if key not in shared:
            policy = _site_policy(rules, overrides[site_id], key[1], defaults, pages)
            policy.networks = _networks(net_rules, net_overrides[site_id], group_nets)
            policy.gate = gates.get(key[3])
            shared[key] = policy
        out[site_id] = shared[key]
    return out


def gate_action(status: int) -> str:
    return next(a for a, code in ACTION_STATUS.items() if code == status)


def _gates(gate_ids: set[int]) -> dict[int, Gate]:
    """{gate id: Gate} with everything it lets in resolved, in a fixed number of queries."""
    if not gate_ids:
        return {}
    from apps.traffic.ranges import own

    rows = list(AccessGate.objects.filter(pk__in=gate_ids).select_related("template"))
    regexes: dict[int, list[str]] = defaultdict(list)
    for gate_id, pattern, match in AccessGate.rules.through.objects.filter(accessgate_id__in=gate_ids).values_list(
            "accessgate_id", "crawlerrule__pattern", "crawlerrule__match"):  # fmt: skip
        regexes[gate_id].append(rule_regex(pattern, match))
    nets: dict[int, set[str]] = defaultdict(set)
    for gate_id, cidrs in AccessGate.lists.through.objects.filter(accessgate_id__in=gate_ids).values_list(
            "accessgate_id", "botranges__cidrs"):  # fmt: skip
        nets[gate_id].update(cidrs or [])
    groups = {g for r in rows for g in r.groups}
    group_nets: dict[str, list[str]] = defaultdict(list)
    for group, cidr in NetworkSource.objects.filter(group__in=groups, enabled=True).values_list("group", "cidr"):
        group_nets[group].append(cidr)
    pages = tpl.current_refs({r.template_id for r in rows})
    always = [*own(), *LOOPBACK]
    out = {}
    for r in rows:
        allowed = nets[r.pk] | {c for g in r.groups for c in group_nets[g]} | set(always)
        action = gate_action(r.template.status)
        entry = Entry(r.pk, r.name, GATE, "", action, "gate", r.retry_after, template=pages.get(r.template_id),
                      networks=tuple(sorted(allowed)))  # fmt: skip
        out[r.pk] = Gate(entry, tuple(sorted(set(regexes[r.pk]))))
    return out


def _networks(rules, overrides: dict, group_nets: dict) -> list[Entry]:
    """The site's network rules in force: its override, else the rule if enabled; never Allow (it answers nothing),
    nor a group with no enabled network (it answers nobody)."""
    out = []
    for rule in rules:
        if rule.pk in overrides:
            action, source = overrides[rule.pk], "site"
        elif rule.enabled:
            action, source = rule.action, "default"
        else:
            continue
        if action == Action.ALLOW or not group_nets.get(rule.group):
            continue
        out.append(Entry(rule.pk, rule.name, NETWORK, "", action, source, rule.retry_after,
                         networks=tuple(group_nets[rule.group])))  # fmt: skip
    return out


def _site_policy(rules, overrides: dict, test: _Tested | None, defaults: dict, pages: dict) -> AccessPolicy:
    if test is None:
        return _policy(rules, overrides, None, False, defaults, pages)
    if test.scope is None:  # every client gets the variant (all traffic, sandbox): what experiments always did
        return _policy(rules, overrides, test, True, defaults, pages)
    base = _policy(rules, overrides, None, True, defaults, pages)
    base.scope, base.scoped = test.scope, _policy(rules, overrides, test, True, defaults, pages)
    return base


def _policy(rules, overrides: dict, test: _Tested | None, in_experiment: bool, defaults: dict,
            pages: dict) -> AccessPolicy:  # fmt: skip
    entries = []
    tested = set(test.rule_ids) if test else set()
    for rule in rules:
        template = None
        if rule.pk in tested:
            action, source = test.action, f"experiment:{test.exp_id}:{test.key}"
            template = pages.get(test.template_id)
        elif rule.pk in overrides:
            action, source = overrides[rule.pk], "site"
        elif rule.enabled:
            action, source = rule.action, "default"
        else:
            continue
        if rule.category == Category.SEARCH_ENGINES and action in BLOCKING:
            action = Action.LOG  # never reached through validation; kept so no path can block a search engine
        entries.append(Entry(rule.pk, rule.name, rule.category, rule_regex(rule.pattern, rule.match), action, source,
                             rule.retry_after, rule.rate_events, rule.rate_window, rule.sample_user_agent,
                             template))  # fmt: skip
    return AccessPolicy(entries=entries, in_experiment=in_experiment, defaults=defaults)


def effective_policy(site) -> AccessPolicy:
    return policies_for([site])[site.pk]
