"""Which pages of a site are about what another page's text talks about: a deterministic score, explained.

Every page is read as stems (apps.seo.text: the language's stemmer and stop words), and every stem weighed by how
rare it is on this site (IDF): a word on every page (the brand, "care" on a care site) says nothing about which
page to link. A target page is described by its title, its headings, its SEO keywords, its address and its text;
a source page by its text. Each signal is the share of the target's informative words the source's text has:

    title      the target's title words (the words most titles of the site share, the brand, left out)
    headings   its H1–H4
    content    the two texts, cosine of their weighted terms
    keywords   its SEO keywords (apps.seo) found whole in the source's text
    slug       the words of its address

The score is their weighted sum (the weights are the site's settings; a signal the target cannot have, keywords
on a site without SEO research, gives its weight to the others). Two informative words in common at least, or a
whole keyword: one shared word, however rare, is never a reason for a link. A word is informative for two pages by
how few of the *other* pages have it (rarity): IDF alone counts the two pages themselves, and on a small site that
makes every word they share look common.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field

from apps.seo.text import Tokens, phrase_key, stem, words

from .crawl import Page

COMMON_TITLE_SHARE = 0.5  # a title word in more than this share of the titles is the site's, not the page's
COMMON_TITLE_MIN = 3  # and in this many titles at least: on a small site two titles sharing a word say nothing
INFORMATIVE = 0.75  # rarity: a shared word is a reason when at most a quarter of the other pages have it
MIN_SHARED = 2
SLUG_NOISE = {"index", "html", "htm", "php", "asp", "aspx", "page", "amp"}


@dataclass
class Target:
    path: str
    title: set = field(default_factory=set)
    headings: set = field(default_factory=set)
    slug: set = field(default_factory=set)
    keywords: list = field(default_factory=list)  # [(phrase, stem key)]
    vocab: set = field(default_factory=set)  # title, headings, keywords: what an anchor may be made of


@dataclass
class Score:
    score: float
    signals: dict
    reasons: list
    shared: list  # the informative stems in common


def _content_stems(text: str, lang: str) -> set[str]:
    t = Tokens(text, lang)
    return {s for s, stop in zip(t.stems, t.stop, strict=True) if not stop}


def slug_words(path: str) -> list[str]:
    parts = [p for p in re.split(r"[/_.\-+]+", path.lower()) if p]
    return [w for p in parts for w in words(p) if w not in SLUG_NOISE and len(w) > 2]


class Index:
    def __init__(self, pages: dict[str, Page], keywords: dict[str, list[str]] | None = None):
        self.pages = pages
        n = len(pages) or 1
        df = Counter()
        for p in pages.values():
            df.update(set(p.terms))
        self.n = n
        self.df = df
        title_df = Counter()
        for p in pages.values():
            title_df.update(_content_stems(p.title, p.lang or "en"))
        self.site_title = {s for s, c in title_df.items() if c >= COMMON_TITLE_MIN and c / n > COMMON_TITLE_SHARE}
        self.targets = {path: self._target(p, (keywords or {}).get(path, [])) for path, p in pages.items()}
        self.norms = {path: self._norm(p.terms) for path, p in pages.items()}
        self.by_stem: dict[str, set[str]] = {}
        for path, t in self.targets.items():
            for s in t.vocab:
                self.by_stem.setdefault(s, set()).add(path)

    def idf(self, s: str) -> float:
        if self.n < 2:
            return 1.0
        return max(0.0, min(1.0, math.log((self.n + 1) / (self.df.get(s, 0) + 1)) / math.log(self.n + 1)))

    def rarity(self, s: str) -> float:
        """For a word two pages share: 1 when no other page has it, 0 when every other page does."""
        pool = self.n - 2
        if pool <= 0:
            return 1.0
        return max(0.0, 1 - max(0, self.df.get(s, 0) - 2) / pool)

    def _norm(self, terms: dict) -> float:
        return math.sqrt(sum((c * self.idf(s)) ** 2 for s, c in terms.items())) or 1.0

    def _target(self, p: Page, keywords: list[str]) -> Target:
        lang = p.lang or "en"
        t = Target(p.path)
        t.title = _content_stems(p.title, lang) - self.site_title
        t.headings = set().union(*(_content_stems(h[1], lang) for h in p.headings)) if p.headings else set()
        t.slug = {stem(w, lang) for w in slug_words(p.path)}
        t.keywords = [(k, phrase_key(k, lang)) for k in keywords if phrase_key(k, lang)]
        t.vocab = t.title | t.headings | {s for _, key in t.keywords for s in key.split()}
        return t

    def _coverage(self, stems: set, terms: dict) -> tuple[float, list]:
        weight = sum(self.idf(s) for s in stems)
        if not weight:
            return 0.0, []
        found = [s for s in stems if s in terms]
        return sum(self.idf(s) for s in found) / weight, found

    def _cosine(self, a: dict, b: dict, na: float, nb: float) -> float:
        dot = sum(c * b[s] * self.idf(s) ** 2 for s, c in a.items() if s in b)
        return dot / (na * nb)

    def score(self, source: str, target: str, weights: dict[str, float]) -> Score:
        src, t = self.pages[source], self.targets[target]
        terms = src.terms
        title, title_found = self._coverage(t.title, terms)
        heads, heads_found = self._coverage(t.headings, terms)
        slug, _ = self._coverage(t.slug, terms)
        content = self._cosine(terms, self.pages[target].terms, self.norms[source], self.norms[target])
        kw_found = [k for k, key in t.keywords if key and all(s in terms for s in key.split())]
        raw = {"title": title, "headings": heads, "content": content, "slug": slug,
               "keywords": len(kw_found) / len(t.keywords) if t.keywords else 0.0}  # fmt: skip
        usable = {k: w for k, w in weights.items() if not (k == "keywords" and not t.keywords)
                  and not (k == "slug" and not t.slug) and not (k == "title" and not t.title)}  # fmt: skip
        total = sum(usable.values()) or 1.0
        signals = {k: round(raw[k] * w / total, 4) for k, w in usable.items()}
        shared = sorted({s for s in (*title_found, *heads_found) if self.rarity(s) >= INFORMATIVE},
                        key=lambda s: -self.rarity(s))  # fmt: skip
        reasons = []
        if title_found:
            reasons.append(f"the text has {len(title_found)} of the {len(t.title)} words of its title")
        if heads_found:
            reasons.append(f"the text has {len(heads_found)} of the {len(t.headings)} words of its headings")
        if kw_found:
            reasons.append("its keywords in the text: " + ", ".join(kw_found[:5]))
        if content >= 0.1:
            reasons.append(f"the two texts are alike ({content:.0%})")
        if len(shared) < MIN_SHARED and not any(" " in k for k in kw_found):
            return Score(0.0, signals, ["fewer than two informative words in common"], shared)
        return Score(round(sum(signals.values()), 4), signals, reasons, shared)

    def alike(self, source: str, target: str) -> float:
        """How alike the two texts are (0–1): the content signal before its weight."""
        return self._cosine(self.pages[source].terms, self.pages[target].terms, self.norms[source], self.norms[target])

    def related(self, source: str) -> set[str]:
        """The pages sharing an informative word of their title, headings or keywords with the source's text: the
        only ones worth scoring (the rest score zero)."""
        found = set()
        for s in self.pages[source].terms:
            if s in self.by_stem and self.rarity(s) >= INFORMATIVE:
                found |= self.by_stem[s]
        found.discard(source)
        return found
