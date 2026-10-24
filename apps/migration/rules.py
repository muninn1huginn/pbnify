"""Replacement rules, compiled: what a migration changes in the text of the pages (docs/MIGRATION.md, section 5).

Pure (no database): a RuleSet is built from plain rule specs (a brand profile's first, then the job's rules by
priority) and only applied to strings. Its `digest` names everything that shapes the result (the rules, their
order, ENGINE_VERSION), so a build with the same snapshot and the same RuleSet is the same artifact.

Kinds: text (with a match type), and typed ones that know their value's forms:
- domain: the host in absolute URLs (href, src, srcset, canonical, og:url, JSON-LD) and as a word in text;
- email: mailto: links (query kept) and the address in text;
- phone: tel: links by their digits, and the number in text however it is spaced or punctuated.
"""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field

ENGINE_VERSION = 1  # bumped when what a rule does changes: every artifact is rebuilt
MATCHES = ("exact", "ci", "word", "phrase", "regex")
KINDS = ("text", "domain", "email", "phone")
SCOPES = ("everywhere", "main", "headings", "navigation", "metadata", "contact")
MAX_FIND = 500
NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{]")  # (a+)+ and the like


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Spec:
    """One rule as given: the job's (id) or a brand profile's (id 0, source "profile")."""

    find: str
    replace: str
    kind: str = "text"
    match: str = "phrase"
    scope: str = "everywhere"
    pages: tuple[int, ...] = ()  # empty: every page
    id: int = 0
    source: str = "rule"


@dataclass
class Rule:
    spec: Spec
    pattern: re.Pattern
    host_pattern: re.Pattern | None = None  # domain: the host inside a URL
    digits: str = ""  # phone

    @property
    def key(self) -> str:
        return f"{self.spec.source}:{self.spec.id}:{self.spec.kind}:{self.spec.find}"


def check(spec: Spec, *, advanced: bool = False) -> None:
    """A rule that can be applied, or RuleError saying why not (shown on the rule's form)."""
    if spec.kind not in KINDS or spec.match not in MATCHES or spec.scope not in SCOPES:
        raise RuleError("Unknown kind, match type or scope")
    if not spec.find.strip() or len(spec.find) > MAX_FIND or len(spec.replace) > MAX_FIND:
        raise RuleError(f"Find: 1 to {MAX_FIND} characters; Replace with: at most {MAX_FIND}")
    if spec.match == "regex":
        if not advanced:
            raise RuleError("Regular expressions are for the Advanced mode")
        if NESTED_QUANTIFIER.search(spec.find):
            raise RuleError("A repeated group that repeats inside ((a+)+): it can take forever on some pages")
        try:
            re.compile(spec.find)
        except re.error as exc:
            raise RuleError(f"Not a regular expression: {exc}") from exc
    if spec.kind == "phone" and len(re.sub(r"\D", "", spec.find)) < 5:
        raise RuleError("A phone number of 5 digits or more")
    if spec.kind == "email" and "@" not in spec.find:
        raise RuleError("An email address")
    if spec.kind == "domain" and ("/" in spec.find or "." not in spec.find):
        raise RuleError("A domain name, like old-site.com")


def _text_pattern(spec: Spec) -> re.Pattern:
    find = spec.find
    if spec.match == "regex":
        return re.compile(find)
    if spec.match == "exact":
        return re.compile(re.escape(find))
    flexible = r"\s+".join(re.escape(w) for w in find.split())
    if spec.match == "ci":
        return re.compile(re.escape(find), re.I)
    if spec.match == "word":
        return re.compile(rf"(?<!\w){re.escape(find)}(?!\w)")
    return re.compile(rf"(?<!\w){flexible}(?!\w)", re.I)  # phrase: words as words, any case, any spacing


def compile_rule(spec: Spec) -> Rule:
    if spec.kind == "domain":
        host = spec.find.lower().removeprefix("www.")
        h = re.escape(host)
        # not right after "@": an address on the domain is the email rule's, which runs first
        return Rule(spec, re.compile(rf"(?<![\w.@-])(?:www\.)?{h}(?![\w-])", re.I),
                    host_pattern=re.compile(rf"^(?:www\.)?{h}$", re.I))  # fmt: skip
    if spec.kind == "email":
        return Rule(spec, re.compile(rf"(?<![\w.+-]){re.escape(spec.find)}(?![\w-])", re.I))
    if spec.kind == "phone":
        digits = re.sub(r"\D", "", spec.find)
        loose = r"[\s().-]*".join(digits)
        return Rule(spec, re.compile(rf"(?<!\d)\+?{loose}(?!\d)"), digits=digits)
    return Rule(spec, _text_pattern(spec))


def _cased(found: str, replacement: str, spec: Spec) -> str:
    """A case-blind match keeps the found text's case where it is plain: OLD CAFE → NEW CAFE."""
    if spec.match in ("ci", "phrase") and spec.kind == "text" and found.isupper() and found.lower() != found:
        return replacement.upper()
    return replacement


@dataclass
class RuleSet:
    rules: list[Rule] = field(default_factory=list)

    @classmethod
    def of(cls, specs: list[Spec]) -> "RuleSet":
        return cls([compile_rule(s) for s in specs])

    @property
    def digest(self) -> str:
        data = [ENGINE_VERSION, [asdict(r.spec) for r in self.rules]]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def __bool__(self) -> bool:
        return bool(self.rules)

    def for_page(self, page_id: int | None) -> "RuleSet":
        return RuleSet([r for r in self.rules if not r.spec.pages or page_id in r.spec.pages])

    def text(self, value: str, regions: set[str], hits: dict) -> str:
        """Every rule whose scope is among `regions`, in order, on a piece of visible text."""
        for rule in self.rules:
            if rule.spec.scope != "everywhere" and rule.spec.scope not in regions:
                continue
            spec = rule.spec

            def sub(m, spec=spec):
                return m.expand(spec.replace) if spec.match == "regex" else _cased(m.group(0), spec.replace, spec)

            value, n = rule.pattern.subn(sub, value)
            if n:
                hits[rule.key] = hits.get(rule.key, 0) + n
        return value

    def url(self, value: str, hits: dict) -> str:
        """An absolute URL or a mailto:/tel: link: the typed rules (host, address, number)."""
        low = value.lower()
        for rule in self.rules:
            spec = rule.spec
            if spec.kind == "domain" and rule.host_pattern is not None:
                m = re.match(r"^(https?:)?//([^/?#:]+)", value, re.I)
                if m and rule.host_pattern.match(m.group(2)):
                    value = value[: m.start(2)] + spec.replace + value[m.end(2) :]
                    hits[rule.key] = hits.get(rule.key, 0) + 1
            elif spec.kind == "email" and low.startswith("mailto:"):
                addr, _, rest = value[7:].partition("?")
                if addr.lower() == spec.find.lower():
                    value = f"mailto:{spec.replace}" + (f"?{rest}" if rest else "")
                    hits[rule.key] = hits.get(rule.key, 0) + 1
            elif spec.kind == "phone" and low.startswith("tel:"):
                if re.sub(r"\D", "", value).endswith(rule.digits):
                    value = "tel:" + re.sub(r"[^\d+]", "", spec.replace)
                    hits[rule.key] = hits.get(rule.key, 0) + 1
        return value


def profile_specs(profile) -> list[Spec]:
    """A brand profile as rules, applied before the job's own: email and phone (before the domain, which an
    address contains), domain, then company, brand and dictionary (longer names first, so "Old Cafe Ltd" is
    replaced whole before "Old Cafe")."""
    out = []
    pairs = (("email", profile.old_email, profile.new_email), ("phone", profile.old_phone, profile.new_phone),
             ("domain", profile.old_domain, profile.new_domain))  # fmt: skip
    for kind, old, new in pairs:
        if old and new:
            out.append(Spec(old, new, kind=kind, source="profile"))
    names = [(profile.old_company, profile.new_company), (profile.old_brand, profile.new_brand)]
    names += [(d.get("find", ""), d.get("replace", "")) for d in profile.dictionary or []]
    for old, new in sorted(((o, n) for o, n in names if o and n), key=lambda p: -len(p[0])):
        out.append(Spec(old, new, kind="text", match="phrase", source="profile"))
    return out
