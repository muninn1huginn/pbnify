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
            piece = list(zip(words[i : i + n], stop[i : i + n], strict=True))
            yield [stem(w, lang) if not s else w for w, s in piece], [stem(w, lang) for w, s in piece if not s]


FEW_PAGES = 0.1  # a word in the names or headings of at most this share of the pages (and at least 2) tells a page


def _content(text: str, lang: str) -> list[str]:
    words, stop = _words(text or "", lang)
    return [stem(w, lang) for w, s in zip(words, stop, strict=True) if not s]


def _vocabulary(index: Index) -> tuple[dict[str, set[str]], Counter, int]:
    """Each page's name as stems (its H1 and its title without the site's name), on how many pages each word is in
    the name or a heading, and how many pages is "few": once per index."""
    if not hasattr(index, "_vocabulary"):
        names, common = {}, Counter()
        for path, p in index.pages.items():
            lang = p.lang or "en"
            names[path] = {s for t in (p.h1, clean_title(p.title, index.site_title, lang)) for s in _content(t, lang)}
            heads = {s for h in p.headings if h[0] in (2, 3) for s in _content(h[1], lang)}
            common.update((names[path] | heads) - index.site_title)
        index._vocabulary = names, common, max(2, round(FEW_PAGES * len(index.pages)))
    return index._vocabulary


def distinctive(text: str, target: Page, index: Index) -> bool:
    """Whether words of the target can be the anchor of a link to it. On a catalogue every page has a "Payments" and
    a "Welcome bonus" section and a title starting "Best online…": so the words need one that few pages have in their
    name or headings, and none of them may name another page instead ("Classic blackjack" of the live casino page,
    while /online-blackjack/ is the blackjack page)."""
    return distinctive_stems(_content(text, target.lang or "en"), target, index)


def carries_core(content: list[str], target: Page, index: Index) -> bool:
    """Whether the words have the page's core: the word of its name fewest pages have in theirs. "Грінки в духовці з
    вершковим маслом" is about toast, and butter is in the names of dozens of recipes: "вершковим маслом" is not
    its anchor, nor "томатами чері" of "Брускети з сиром і томатами чері"."""
    names, common, _ = _vocabulary(index)
    # its H1 when it has one: a title carries an SEO tail ("Рибний суп. Найкращі рецепти … та поради з
    # приготування"), whose rarest word is not what the page is
    h1 = set(_content(target.h1, target.lang or "en")) - index.site_title
    own = h1 or names.get(target.path, set()) - index.site_title
    if not own:
        return True
    rarest = min(common[s] for s in own)
    return any(s in own and common[s] == rarest for s in content)


def names_it(heading: str, target: Page, index: Index) -> bool:
    """A heading is a section of the page, and often about something else: a review of a software maker has "N1
    Casino" (a casino carrying its games), a bonus page "Playthrough requirements". It is an anchor for the page only
    with the core of the page's own name in it ("Speed baccarat" of the baccarat page) and when it is distinctive."""
    content = _content(heading, target.lang or "en")
    return carries_core(content, target, index) and distinctive_stems(content, target, index)


def anchor_vocabulary(target: Page, index: Index, keywords: list[str]) -> set[str]:
    """The words a natural anchor may be made of: the page's name and its keywords. Not its headings: a heading
    lends its other words ("SSL encryption" of the baccarat page's section on safety, "приготування супу" of a fish
    soup's "Поради з приготування")."""
    lang = target.lang or "en"
    names, _, _ = _vocabulary(index)
    return names.get(target.path, set()) | {s for k in keywords for s in _content(k, lang)}


def distinctive_stems(content: list[str], target: Page, index: Index) -> bool:
    names, common, few = _vocabulary(index)
    stems = [s for s in content if s not in index.site_title]
    if not any(common[s] <= few for s in stems):
        return False
    own, phrase = names.get(target.path, set()), set(stems)
    others = [name for path, name in names.items() if path != target.path]
    # a word that names another page, or the whole phrase in another page's name too ("two kinds": "Two Kinds of
    # Judgement" and "Two Kinds of Moderate"; "silicon valley": two essays called so)
    return not any(s not in own and s in name for s in stems for name in others) and not any(
        phrase <= name for name in others
    )


def phrases(target: Page, index: Index, brand: str, keywords: list[str]) -> list[tuple[str, list[str]]]:
    """(type, stems) of every phrase worth looking for, in the order they are preferred."""
    lang = target.lang or "en"
    # the page's name and its SEO keywords are its own; its headings only when they tell it from the other pages
    headings = [h[1] for h in target.headings if h[0] in (2, 3) and names_it(h[1], target, index)]
    whole = [target.h1, clean_title(target.title, index.site_title, lang), *headings, *keywords]
    out, seen = [], set()
    for text in whole:
        stems = _phrase_stems(text or "", lang)
        if not _own(*_words(text or "", lang), index.site_title, lang):
            continue
        if stems and len(stems) <= insert.MAX_ANCHOR_WORDS and tuple(stems) not in seen:
            seen.add(tuple(stems))
            out.append(("exact", stems))
    for text in whole:
        for stems, content in _subphrases(text or "", lang, index.site_title):
            # "best online" of "Best online baccarat"; "вершковим маслом" of "Грінки … з вершковим маслом"
            if not distinctive_stems(content, target, index) or not carries_core(content, target, index):
                continue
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
        vocab = anchor_vocabulary(target, index, keywords or [])
        said = [_phrase_stems(t, lang) for t in (target.h1, clean_title(target.title, index.site_title, lang)) if t]
        m = insert.natural(fragment, vocab, index.rarity, lang, taken=taken, names=said)
        # words of its sentence, so like a heading it must name the page: not "Casino Canada" (the site's own words)
        # or "choose the best" (a heading's that names it)
        if m is not None and not insert.readable(m.surface) and names_it(m.surface, target, index):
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
