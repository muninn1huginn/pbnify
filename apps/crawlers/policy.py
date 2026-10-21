"""A site's effective crawler policy, its Caddy directives, and the same decision in Python.

Precedence per rule: a running experiment the site takes part in, then the site's override, then the rule's
own action if it is enabled. Within the policy: Allow rules and search engines are exempt from every 403/429
matcher; 403 wins over 429; Log Only changes nothing but turns the site's access log on.

`classify` makes the decision Caddy makes from the rendered config, so metrics read from access logs and
the tests can check one against the other.
"""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field

from django.conf import settings

from .models import BLOCKING, Action, Category, CrawlerRule, Experiment, SiteCrawlerOverride
from .signatures import BROWSER_SAMPLES, SEARCH_ENGINE_SAMPLES, SEARCH_ENGINE_TOKENS

RE2_SPECIAL = set(r"\.+*?()|[]{}^$")
# Constructs Python accepts and Caddy's RE2 does not (lookarounds, backreferences, possessive/atomic groups).
NOT_RE2 = re.compile(r"\(\?[=!<>]|\(\?<[=!]|\(\?P=|\\[1-9]|[*+?}]\+|\(\?>")


class InvalidRule(ValueError):
    pass


def escape(text: str) -> str:
    return "".join(f"\\{c}" if c in RE2_SPECIAL else c for c in text)


def rule_regex(pattern: str, match: str) -> str:
    return pattern if match == CrawlerRule.Match.REGEX else escape(pattern)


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
    try:
        compiled = re.compile(f"(?i){pattern}")
    except re.error as exc:
        raise InvalidRule(f"Invalid regular expression: {exc}") from exc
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


@dataclass
class AccessPolicy:
    entries: list[Entry] = field(default_factory=list)
    in_experiment: bool = False

    def of(self, action: str) -> list[Entry]:
        return [e for e in self.entries if e.action == action]

    @property
    def acting(self) -> list[Entry]:
        """Entries that change or record something; Allow alone only exempts clients from them."""
        return [e for e in self.entries if e.action != Action.ALLOW]

    @property
    def logging(self) -> bool:
        """The access log is on wherever a rule acts or an experiment measures the site."""
        return self.in_experiment or bool(self.acting)

    @property
    def exempt_regex(self) -> str:
        regexes = [escape(t) for t in SEARCH_ENGINE_TOKENS] + [e.regex for e in self.of(Action.ALLOW)]
        return combined(list(dict.fromkeys(regexes)))

    def classify(self, user_agent: str) -> tuple[str | None, Entry | None]:
        """What the rendered config answers this User-Agent: allow, forbid, throttle, log or None (no rule)."""
        ua = user_agent or ""

        def first(action):
            return next((e for e in self.of(action) if re.search(f"(?i){e.regex}", ua)), None)

        if re.search(self.exempt_regex, ua):
            return Action.ALLOW, first(Action.ALLOW)
        for action in (Action.FORBID, Action.THROTTLE, Action.LOG):
            if entry := first(action):
                return action, entry
        return None, None

    def render(self, indent: str = "\t") -> str:
        """Caddyfile lines inside the site block. Patterns go in backticks: Caddy takes them verbatim."""
        if not self.of(Action.FORBID) and not self.of(Action.THROTTLE):
            return ""
        i = indent
        out = [f"{i}# crawler access policy (PBNify → Crawler Access)\n"]

        def matcher(name: str, regexes: list[str]) -> None:
            out.append(f"{i}@{name} {{\n{i}\theader_regexp User-Agent `{combined(regexes)}`\n"
                       f"{i}\tnot header_regexp User-Agent `{self.exempt_regex}`\n{i}}}\n")  # fmt: skip

        if forbid := self.of(Action.FORBID):
            matcher("crawler_forbid", [e.regex for e in forbid])
            out.append(f"{i}respond @crawler_forbid 403\n")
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

    def access_hash(self) -> str:
        return hashlib.sha256(f"{self.logging}\n{self.render()}".encode()).hexdigest()


def access_log_block(path: str, indent: str = "\t") -> str:
    i = indent
    return (f"{i}log {{\n{i}\toutput file {path} {{\n{i}\t\tmode 0640\n{i}\t\troll_size 20MiB\n{i}\t\troll_keep 5\n"
            f"{i}\t}}\n{i}\tformat json\n{i}}}\n")  # fmt: skip


def policies_for(sites) -> dict[int, AccessPolicy]:
    """{site id: effective policy} for many sites in four queries, whatever their number. `sites` is a queryset
    (used as a subquery) or a list of sites."""
    from .models import ExperimentAssignment

    site_filter = {"site__in": sites}
    rules = list(CrawlerRule.objects.all())
    overrides: dict[int, dict[int, str]] = defaultdict(dict)
    for site_id, rule_id, action in SiteCrawlerOverride.objects.filter(**site_filter).values_list(
            "site_id", "rule_id", "action"):  # fmt: skip
        overrides[site_id][rule_id] = action
    assignments = list(ExperimentAssignment.objects.filter(**site_filter, experiment__status=Experiment.Status.RUNNING)
                       .values_list("site_id", "experiment_id", "variant__action", "variant__key"))  # fmt: skip
    tested_rules: dict[int, list[int]] = defaultdict(list)
    for exp_id, rule_id in Experiment.rules.through.objects.filter(
            experiment_id__in={a[1] for a in assignments}).values_list("experiment_id", "crawlerrule_id"):  # fmt: skip
        tested_rules[exp_id].append(rule_id)
    tested: dict[int, dict[int, tuple[str, str]]] = defaultdict(dict)
    for site_id, exp_id, action, key in assignments:
        for rule_id in tested_rules[exp_id]:
            tested[site_id][rule_id] = (action, f"experiment:{exp_id}:{key}")
    in_experiment = {a[0] for a in assignments}
    ids = [s.pk for s in sites] if isinstance(sites, list | tuple) else list(sites.values_list("pk", flat=True))
    return {site_id: _policy(rules, overrides[site_id], tested[site_id], site_id in in_experiment) for site_id in ids}


def _policy(rules, overrides: dict, tested: dict, in_experiment: bool) -> AccessPolicy:
    entries = []
    for rule in rules:
        if rule.pk in tested:
            action, source = tested[rule.pk]
        elif rule.pk in overrides:
            action, source = overrides[rule.pk], "site"
        elif rule.enabled:
            action, source = rule.action, "default"
        else:
            continue
        if rule.category == Category.SEARCH_ENGINES and action in BLOCKING:
            action = Action.LOG  # never reached through validation; kept so no path can block a search engine
        entries.append(Entry(rule.pk, rule.name, rule.category, rule_regex(rule.pattern, rule.match), action, source,
                             rule.retry_after, rule.rate_events, rule.rate_window, rule.sample_user_agent))  # fmt: skip
    return AccessPolicy(entries=entries, in_experiment=in_experiment)


def effective_policy(site) -> AccessPolicy:
    return policies_for([site])[site.pk]
