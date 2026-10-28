"""The words a link to a page is put around, taken from the source page's own text.

What the target page is called is looked for in the source's text, in this order: its H1, its title (without the
site's name), its H2–H3, its SEO keywords; then any words of the source's text made only of the target's words
(natural). The type says how the anchor relates to the target:

    exact     a whole phrase of the target (its H1, title, a heading or a keyword)
    partial   its first or last two to four words
    branded   the site's name, for a link to the home page
    natural   words of the source's own sentence, all of them the target's
    custom    the operator's own (edited on the proposal)

Nothing is made up: words the text does not have are never an anchor. One anchor said over and over for the same
page is avoided while another one is there to take.
"""

import re
from collections import Counter
from dataclasses import dataclass

from apps.seo.text import Tokens, stem

from . import insert
from .crawl import Page
from .index import Index

SEPARATORS = re.compile(r"\s+[|–—\-:·•»/]+\s+")
PARTIAL_WORDS = (4, 3, 2)


@dataclass
class Choice:
    match: insert.Match
    kind: str
    warnings: list


def _phrase_stems(text: str, lang: str) -> list[str]:
    return [stem(w, lang) if not s else w for w, s in zip(*_words(text, lang), strict=True)]


def _words(text: str, lang: str) -> tuple[list[str], list[bool]]:
    t = Tokens(text, lang)
    return t.words, t.stop


def clean_title(title: str, site_title: set[str], lang: str) -> str:
    """The title without the site's name: of its parts ("Serums | Glow"), the one with fewest of the words most
    titles of the site share."""
    parts = [p.strip() for p in SEPARATORS.split(title or "") if p.strip()]
    if len(parts) < 2:
        return (title or "").strip()
    return min(parts, key=lambda p: (sum(stem(w, lang) in site_title for w in _words(p, lang)[0]), -len(p)))


def _own(words: list[str], stop: list[bool], site_title: set[str], lang: str) -> bool:
    """A word of the page's own, not only the site's: "Ice Casino" of "Cadastro no Ice Casino" names the site, a
    link to the sign-up page needs "cadastro"."""
    return any(not s and stem(w, lang) not in site_title for w, s in zip(words, stop, strict=True))


def _subphrases(text: str, lang: str, site_title: set[str] = frozenset()):
    """The phrase's start or end, 2–4 words: a piece cut out of its middle ("hair mask for curly" of "keratin hair
    mask for curly hair") reads as a broken phrase."""
    words, stop = _words(text, lang)
    for n in PARTIAL_WORDS:
        for i in sorted({0, len(words) - n}) if len(words) > n else ():
            if stop[i] or stop[i + n - 1] or sum(not s for s in stop[i : i + n]) < 2:
                continue
            if not _own(words[i : i + n], stop[i : i + n], site_title, lang):
                continue
            yield [stem(w, lang) if not s else w for w, s in zip(words[i : i + n], stop[i : i + n], strict=True)]


def phrases(target: Page, index: Index, brand: str, keywords: list[str]) -> list[tuple[str, list[str]]]:
    """(type, stems) of every phrase worth looking for, in the order they are preferred."""
    lang = target.lang or "en"
    whole = [target.h1, clean_title(target.title, index.site_title, lang),
             *[h[1] for h in target.headings if h[0] in (2, 3)], *keywords]  # fmt: skip
    out, seen = [], set()
    for text in whole:
        stems = _phrase_stems(text or "", lang)
        if not _own(*_words(text or "", lang), index.site_title, lang):
            continue
        if stems and len(stems) <= insert.MAX_ANCHOR_WORDS and tuple(stems) not in seen:
            seen.add(tuple(stems))
            out.append(("exact", stems))
    for text in whole:
        for stems in _subphrases(text or "", lang, index.site_title):
            if tuple(stems) not in seen:
                seen.add(tuple(stems))
                out.append(("partial", stems))
    if target.path == "/" and brand:
        out.append(("branded", _phrase_stems(brand, lang)))
    return out


def choose(fragment: str, target: Page, index: Index, *, lang: str, allowed: list[str], brand: str = "",
           keywords: list[str] | None = None, taken: set[int] = frozenset(), used: Counter | None = None,
           repeat_share: float = 0.5) -> Choice | None:  # fmt: skip
    """The anchor for a link to `target` in this fragment, or None when the text has none to give."""
    used = used or Counter()
    total = sum(used.values())
    fallback = None
    found = []
    for kind, stems in phrases(target, index, brand, keywords or []):
        if kind not in allowed:
            continue
        m = insert.find(fragment, stems, lang, taken=taken)
        if m is not None and not insert.readable(m.surface):
            found.append((kind, m))
    if "natural" in allowed:
        m = insert.natural(fragment, index.targets[target.path].vocab, index.rarity, lang, taken=taken)
        if m is not None and not insert.readable(m.surface):
            found.append(("natural", m))
    found.sort(key=lambda km: allowed.index(km[0]))  # the settings' order of the types; within one, as found
    for kind, m in found:
        n = used.get(m.surface.casefold(), 0)
        if total >= 2 and (n + 1) / (total + 1) > repeat_share:
            fallback = fallback or Choice(m, kind, [f"“{m.surface}” is already the anchor of {n} of the {total} "
                                                    "links to this page"])  # fmt: skip
            continue
        return Choice(m, kind, [])
    return fallback
