"""A page through a RuleSet: text nodes, the attributes people read, metadata, JSON-LD and links, edited as splices
of the original HTML (apps.builder.dom): only what a rule changed is rewritten, everything else stays byte for byte,
and CSS, scripts and markup are never touched.

Regions a rule can be scoped to: headings (h1–h6), navigation (nav, header, role=navigation), contact (footer,
address, *contact*), metadata (head: title, description, Open Graph, Twitter, JSON-LD), main (the rest of the body).
"""

import html as htmllib
import json
import re
from dataclasses import dataclass, field

from apps.builder.dom import Edits, Node, parse

from .rules import RuleSet

SKIP = {"script", "style", "noscript", "template", "svg", "textarea", "code", "pre"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
TEXT_ATTRS = ("alt", "title", "aria-label", "placeholder")
URL_ATTRS = ("href", "src", "action", "poster", "data-src")
META_TEXT = re.compile(r"^(description|keywords|author|og:(title|description|site_name|image:alt)|"
                       r"twitter:(title|description|image:alt))$", re.I)  # fmt: skip
META_URL = re.compile(r"^(og:url|og:image|twitter:image|twitter:url)$", re.I)
LD_URL_KEYS = {"url", "@id", "sameas", "logo", "image", "contenturl", "mainentityofpage", "target"}
ATTR_RE = r"""(\s{name}\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+)"""


@dataclass
class Result:
    html: str
    hits: dict = field(default_factory=dict)  # rule key -> replacements
    changes: list = field(default_factory=list)  # (region, before, after) when recorded

    @property
    def changed(self) -> bool:
        return bool(self.hits)


def regions_of(node: Node, cache: dict) -> frozenset:
    if id(node) in cache:
        return cache[id(node)]
    found = set(regions_of(node.parent, cache)) - {"main"} if node.parent is not None else set()
    tag, attrs = node.tag, node.attrs
    if tag in HEADINGS:
        found.add("headings")
    if tag in ("nav", "header") or attrs.get("role") == "navigation":
        found.add("navigation")
    if tag in ("footer", "address") or "contact" in f"{attrs.get('class', '')} {attrs.get('id', '')}".lower():
        found.add("contact")
    if tag == "head":
        found.add("metadata")
    if not found & {"navigation", "contact", "metadata"}:
        found.add("main")
    cache[id(node)] = frozenset(found)
    return cache[id(node)]


def _escape_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class _Page:
    def __init__(self, source: str, rules: RuleSet, record: bool):
        self.src, self.rules, self.record = source, rules, record
        self.edits = Edits(source)
        self.result = Result(source)
        self.cache: dict = {}

    def note(self, region: str, before: str, after: str) -> None:
        if self.record and before != after:
            self.result.changes.append((region, before.strip()[:500], after.strip()[:500]))

    def text(self, value: str, regions) -> str:
        return self.rules.text(value, set(regions), self.result.hits)

    def url(self, value: str) -> str:
        return self.rules.url(value, self.result.hits)

    def run(self) -> Result:
        for node in parse(self.src).iter():
            if node.tag == "#document":
                continue
            regions = regions_of(node, self.cache)
            self.start_tag(node, regions)
            if node.tag == "script" and node.attrs.get("type", "").lower() == "application/ld+json":
                self.json_ld(node)
            elif not any(n.tag in SKIP for n in (node, *node.ancestors())):
                self.texts(node, regions)
        if self.result.hits:
            self.result.html = self.edits.apply()
        return self.result

    def texts(self, node: Node, regions) -> None:
        for offset, _ in node.texts:
            end = self.src.find("<", offset)
            end = len(self.src) if end == -1 else end
            raw = self.src[offset:end]
            decoded = htmllib.unescape(raw)  # the parser's text has its entities decoded: the source span is longer
            new = self.text(decoded, regions)
            if new != decoded:
                self.edits.replace(offset, end, _escape_text(new))
                self.note(min(regions), decoded, new)

    def start_tag(self, node: Node, regions) -> None:
        changes: dict[str, str] = {}
        attrs = node.attrs
        for name in TEXT_ATTRS:
            if attrs.get(name):
                changes[name] = self.text(attrs[name], regions)
        if node.tag == "meta" and attrs.get("content"):
            key = attrs.get("property") or attrs.get("name") or ""
            if META_TEXT.match(key):
                changes["content"] = self.text(attrs["content"], {"metadata"})
            elif META_URL.match(key):
                changes["content"] = self.url(attrs["content"])
        for name in URL_ATTRS:
            if attrs.get(name):
                changes[name] = self.url(attrs[name])
        if attrs.get("srcset"):
            parts = [p.strip().split(None, 1) for p in attrs["srcset"].split(",") if p.strip()]
            changes["srcset"] = ", ".join(" ".join([self.url(p[0]), *p[1:]]) for p in parts)
        changed = {k: v for k, v in changes.items() if v != attrs[k]}
        if not changed:
            return
        tag = self.src[node.start : node.inner_start]
        for name, value in changed.items():
            pattern = re.compile(ATTR_RE.format(name=re.escape(name)), re.I)
            tag = pattern.sub(lambda m, v=value: f'{m.group(1)}"{htmllib.escape(v, quote=True)}"', tag, count=1)
            self.note("metadata" if node.tag == "meta" else min(regions), attrs[name], value)
        self.edits.replace(node.start, node.inner_start, tag)

    def json_ld(self, node: Node) -> None:
        raw = self.src[node.inner_start : node.inner_end]
        try:
            data = json.loads(raw)
        except ValueError:
            return  # not JSON: left as it is

        def walk(value, key=""):
            if isinstance(value, dict):
                return {k: walk(v, k.lower()) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v, key) for v in value]
            if isinstance(value, str) and not key.startswith("@type"):
                if key in LD_URL_KEYS or re.match(r"^(https?:)?//|^mailto:|^tel:", value, re.I):
                    return self.url(value)
                return self.text(value, {"metadata"})
            return value

        new = walk(data)
        if new != data:
            pretty = "\n" in raw.strip()  # the source's own layout: indented or compact
            text = json.dumps(new, ensure_ascii=False, indent=2 if pretty else None,
                              separators=None if pretty else (",", ":"))  # fmt: skip
            self.edits.replace(node.inner_start, node.inner_end, text.replace("</", "<\\/"))
            self.note("metadata", raw, text)


def transform_page(source: str, rules: RuleSet, *, record: bool = False) -> Result:
    """The page with every rule applied once, in order; hits per rule; the changes when `record`."""
    if not rules:
        return Result(source)
    return _Page(source, rules, record).run()


def leftovers(source: str, needles: list[str]) -> dict[str, int]:
    """How often each old value (brand, company, domain, email, phone) is still in the page's text and attributes."""
    text = htmllib.unescape(re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", source)).lower()
    return {n: c for n in needles if n and (c := text.count(n.lower()))}


def brand_images(source: str, names: list[str]) -> list[str]:
    """Images that look branded (a logo, or the old brand in their file name or alt): for a manual replacement."""
    slugs = [re.sub(r"[^a-z0-9]+", "", n.lower()) for n in names if n]
    out = []
    for m in re.finditer(r"<img\b[^>]*>", source, re.I):
        tag = m.group(0)
        src = re.search(r"""\bsrc\s*=\s*["']?([^"'\s>]+)""", tag, re.I)
        squashed = re.sub(r"[^a-z0-9]+", "", tag.lower())
        if src and ("logo" in squashed or any(s and s in squashed for s in slugs)):
            out.append(src.group(1))
    return list(dict.fromkeys(out))
