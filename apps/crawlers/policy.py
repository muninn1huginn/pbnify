"""A site's effective crawler policy, its Caddy directives, and the same decision in Python.

Precedence per rule: a running experiment the site takes part in, then the site's override, then the rule's
own action if it is enabled. Within the policy: Allow rules and search engines are exempt from every answering
matcher; the answering actions take precedence in ACTION_STATUS order (403 before 429, as always); Log Only
changes nothing but turns the site's access log on.

An answer carries a response template when the variant names one or its status has a default; otherwise it is
the bare status, as before templates existed. A controlled experiment scopes its variants to its test
sources: the site has two policies, the ordinary one for everyone and the experiment's for those addresses,
rendered as matchers that exclude each other by client IP. A site with neither renders exactly as it always did.

`classify` / `decide` make the decision Caddy makes from the rendered config, so metrics read from access logs,
the simulator and the tests can check one against the other.
"""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field

from django.conf import settings

from . import templates as tpl
from .models import (
    ACTION_STATUS,
    BLOCKING,
    WITH_RETRY_AFTER,
    Action,
    Category,
    CrawlerRule,
    Experiment,
    SiteCrawlerOverride,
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
    not_re2 = InvalidRule("Not supported by Caddy (RE2): \\Z \\N \\u \\U, the a/u/x flags, (?#…), [[:class:]], {$…} "
                          f"or repetitions over {RE2_MAX_REPEAT}")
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


@dataclass(frozen=True)
class Decision:
    """What a client is answered: the action, the rule that decided, the status and page, which policy applied."""

    action: str | None
    entry: Entry | None
    status: int | None  # None: the site itself answers (usually 200)
    template: TemplateRef | None
    scoped: bool  # decided by a controlled experiment's policy (the client is in its sources)


@dataclass
class AccessPolicy:
    entries: list[Entry] = field(default_factory=list)
    in_experiment: bool = False
    defaults: dict[int, TemplateRef] = field(default_factory=dict)  # status -> default template
    # A controlled experiment: `scoped` answers clients in `scope` (CIDRs; empty = nobody), this policy the rest.
    scope: tuple[str, ...] | None = None
    scoped: "AccessPolicy | None" = None

    def of(self, action: str) -> list[Entry]:
        return [e for e in self.entries if e.action == action]

    @property
    def acting(self) -> list[Entry]:
        """Entries that change or record something; Allow alone only exempts clients from them."""
        return [e for e in self.entries if e.action != Action.ALLOW]

    @property
    def logging(self) -> bool:
        """The access log is on wherever a rule acts or an experiment measures the site."""
        return self.in_experiment or bool(self.acting) or bool(self.scoped and self.scoped.logging)

    def template_for(self, entry: Entry) -> TemplateRef | None:
        status = ACTION_STATUS.get(entry.action)
        if status is None:
            return None
        if entry.template is not None and entry.template.status == status:
            return entry.template
        return self.defaults.get(status)

    @property
    def uses_templates(self) -> bool:
        own = any(self.template_for(e) for e in self.entries if e.action in BLOCKING)
        return own or bool(self.scoped and self.scope and self.scoped.uses_templates)

    @property
    def extended(self) -> bool:
        """Rendered as one `handle` per answer (templates, scopes); otherwise the original bare `respond`s."""
        return self.scope is not None or self.uses_templates

    @property
    def exempt_regex(self) -> str:
        regexes = [escape(t) for t in SEARCH_ENGINE_TOKENS] + [e.regex for e in self.of(Action.ALLOW)]
        return combined(list(dict.fromkeys(regexes)))

    def in_scope(self, ip: str | None) -> bool:
        return self.scoped is not None and bool(self.scope) and contains(self.scope, ip)

    def classify(self, user_agent: str, ip: str | None = None) -> tuple[str | None, Entry | None]:
        """What the rendered config answers this User-Agent (from this client address): an action or None."""
        if self.in_scope(ip):
            return self.scoped.classify(user_agent)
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
        policy = self.scoped if self.in_scope(ip) else self
        action, entry = policy.classify(user_agent)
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
        body = ""
        if self.scope is not None:
            nets = " ".join(self.scope)
            body += self._groups(i, "crawler_", f"not client_ip {nets}" if nets else "")
            if nets:  # an empty scope answers nobody from the experiment's policy
                body += self.scoped._groups(i, "crawler_test_", f"client_ip {nets}")
        else:
            body = self._groups(i, "crawler_", "")
        return f"{i}# crawler access policy (PBNify → Crawler Access)\n{body}" if body else ""

    def _groups(self, i: str, prefix: str, ip_clause: str) -> str:
        """One matcher and one `handle` per (action, page, Retry-After), in precedence order: handles are
        exclusive and tried in the order written, as `classify` tries the actions."""
        out = []
        extra = f"{i}\t{ip_clause}\n" if ip_clause else ""
        for action in BLOCKING:
            entries = self.of(action)
            if not entries:
                continue
            if action == Action.THROTTLE and settings.CRAWLER_RATE_LIMIT_PLUGIN:
                out.append(self._rate_limit(i, prefix, entries, ip_clause))
                continue
            groups: dict[tuple, list[Entry]] = {}
            for e in entries:
                page = self.template_for(e)
                key = (page.key if page else "", e.retry_after if action in WITH_RETRY_AFTER else 0)
                groups.setdefault(key, []).append(e)
            for n, ((_, seconds), group) in enumerate(groups.items(), start=1):
                name = f"{prefix}{action}_{n}"
                page = self.template_for(group[0])
                out.append(f"{i}@{name} {{\n{i}\theader_regexp User-Agent `{combined([e.regex for e in group])}`\n"
                           f"{i}\tnot header_regexp User-Agent `{self.exempt_regex}`\n{extra}{i}}}\n"
                           f"{i}handle @{name} {{\n")  # fmt: skip
                if seconds:
                    out.append(f'{i}\theader Retry-After "{seconds}"\n')
                status = ACTION_STATUS[action]
                if page:
                    out.append(tpl.header_lines(page, i + "\t") + tpl.heredoc(page.body, status, i + "\t"))
                else:
                    out.append(f"{i}\trespond {status}\n")
                out.append(f"{i}}}\n")
        return "".join(out)

    def _rate_limit(self, i: str, prefix: str, entries: list[Entry], ip_clause: str) -> str:
        """github.com/mholt/caddy-ratelimit answers with its own empty 429: no page there."""
        out = [f"{i}rate_limit {{\n"]
        scope = f"{i}\t\t\t{ip_clause}\n" if ip_clause else ""
        for e in entries:
            out.append(f"{i}\tzone {prefix}{e.rule_id} {{\n{i}\t\tmatch {{\n"
                       f"{i}\t\t\theader_regexp User-Agent `(?i){e.regex}`\n"
                       f"{i}\t\t\tnot header_regexp User-Agent `{self.exempt_regex}`\n{scope}"
                       f"{i}\t\t}}\n{i}\t\tkey {{remote_host}}\n{i}\t\tevents {e.rate_events}\n"
                       f"{i}\t\twindow {e.rate_window}s\n{i}\t}}\n")  # fmt: skip
        out.append(f"{i}}}\n")
        return "".join(out)

    def access_hash(self) -> str:
        return hashlib.sha256(f"{self.logging}\n{self.render()}".encode()).hexdigest()


def _by_retry_after(action: str, entries: list[Entry]) -> list[tuple[int, list[Entry]]]:
    """Entries of an action that sends Retry-After, grouped by its value; others as one group (0)."""
    if action not in WITH_RETRY_AFTER:
        return [(0, entries)] if entries else []
    return [(sec, [e for e in entries if e.retry_after == sec]) for sec in sorted({e.retry_after for e in entries})]


def access_log_block(path: str, indent: str = "\t") -> str:
    i = indent
    return (f"{i}log {{\n{i}\toutput file {path} {{\n{i}\t\tmode 0640\n{i}\t\troll_size 20MiB\n{i}\t\troll_keep 5\n"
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
    ids = [s.pk for s in sites] if isinstance(sites, list | tuple) else list(sites.values_list("pk", flat=True))
    # Most sites have the same settings (no override, no experiment): they share one policy object, built once,
    # so its rendering and hash can be computed once too (see pending_sites). Policies are not changed afterwards.
    shared: dict[tuple, AccessPolicy] = {}
    out = {}
    for site_id in ids:
        key = (tuple(sorted(overrides[site_id].items())), tested.get(site_id))
        if key not in shared:
            shared[key] = _site_policy(rules, overrides[site_id], key[1], defaults, pages)
        out[site_id] = shared[key]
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
