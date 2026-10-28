"""A link put around words a page's text already has, and nothing else changed.

A fragment of HTML (a restored page's text region, an AI block's inline markup) is read with apps.builder.dom, which
remembers where everything is in the source. Text is looked for only in the raw runs between tags whose every
ancestor may hold a link: never inside a link, a script, style, code or pre block, a heading, a button, a form, the
page's menus, header, footer or aside, or furniture such as breadcrumbs (apps.builder.regions). A comment is never
text. The link is one splice around the words found: the bytes around it stay as they were, and the check after it
is that the visible text is the same and there is exactly one link more.

Words are matched by their stems (apps.seo.text), so an anchor takes the form the sentence has ("догляду за
волоссям" for "догляд за волоссям"): the sentence is never rewritten for the link.
"""

import html
import re
from dataclasses import dataclass
from urllib.parse import quote

from apps.builder import regions
from apps.builder.dom import Node, parse
from apps.builder.sanitize import text_of
from apps.seo.stopwords import for_language
from apps.seo.text import BREAK, WORD, normalize, stem

NO_LINK = {"a", "script", "style", "code", "pre", "kbd", "samp", "var", "nav", "header", "footer", "aside", "button",
           "form", "label", "select", "option", "textarea", "title", "svg", "math", "noscript", "template", "iframe",
           "object", "h1", "h2", "h3", "h4", "h5", "h6", "figcaption", "caption", "th", "summary", "dt", "sup", "sub",
           "time", "address"}  # fmt: skip
BLOCKY = {"p", "li", "dd", "td", "blockquote", "div", "section", "article", "main", "body", "#document"}
MARKUP = re.compile(r"<!--.*?(?:-->|$)|<[^>]*>?", re.S)
ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);?", re.I)
MAX_ANCHOR_WORDS = 8
MAX_ANCHOR_CHARS = 90
PATH_SAFE = "/%:@!$&'()+,;=-._~"
GENERIC = {"click here", "here", "read more", "more", "this", "link", "тут", "тут детальніше", "детальніше",
           "читати далі", "читайте далі", "здесь", "подробнее", "tutaj", "więcej"}  # fmt: skip


class Unsafe(ValueError):
    """The link could not be put in without changing more than the link."""


@dataclass
class Token:
    start: int  # in the fragment
    end: int
    word: str
    stem: str
    stop: bool
    run: int  # words of one run (no punctuation between) share it


@dataclass
class Segment:
    start: int
    end: int
    block: int  # the start of its nearest block element: one new link per block
    before: str  # the tag of the element right before the run ("" for text or none)
    after: str


@dataclass
class Match:
    start: int
    end: int
    surface: str  # the words as the text has them
    block: int
    context: str


def _no_link(node: Node, root: Node) -> bool:
    for n in (node, *node.ancestors()):
        if n is root or n.tag == "#document":
            return False
        if n.tag in NO_LINK or (n.tag in regions.BLOCK_TAGS | {"div", "section", "span"} and regions.chrome(n)):
            return True
    return False


def _block_of(node: Node) -> int:
    for n in (node, *node.ancestors()):
        if n.tag in BLOCKY:
            return n.start
    return 0


def segments(fragment: str) -> list[Segment]:
    """The runs of text a link may go around, in the order they are read."""
    root = parse(fragment)
    out = []

    def gaps(node: Node):
        pos = node.inner_start
        prev = ""
        for child in node.children:
            yield pos, child.start, prev, child.tag
            pos, prev = child.end, child.tag
        yield pos, node.inner_end, prev, ""

    for node in root.iter():
        if node.tag in NO_LINK or _no_link(node, root):
            continue
        if node is not root and node.inner_end <= node.inner_start:
            continue
        block = _block_of(node)
        for a, b, before, after in gaps(node):
            if b <= a:
                continue
            raw = fragment[a:b]
            pos = 0
            for m in MARKUP.finditer(raw):  # a comment or a stray tag inside the run: never part of a link
                if m.start() > pos:
                    out.append(Segment(a + pos, a + m.start(), block, before if pos == 0 else "", ""))
                pos = m.end()
            if pos < len(raw):
                out.append(Segment(a + pos, b, block, before if pos == 0 else "", after))
    return sorted(out, key=lambda s: s.start)


def tokens(fragment: str, seg: Segment, lang: str) -> list[Token]:
    """The words of a run of text with where they are; an entity (&nbsp;, &amp;) is a space between words."""
    masked = ENTITY.sub(lambda m: " " * len(m.group(0)), fragment[seg.start : seg.end])
    stop = for_language(lang)
    out, run, pos = [], 0, 0
    for m in WORD.finditer(masked):
        if BREAK.search(masked[pos : m.start()]):
            run += 1
        word = normalize(m.group(0)).replace("'", "")
        out.append(Token(seg.start + m.start(), seg.start + m.end(), word, stem(word, lang),
                         word in stop or len(word) < 2, run))  # fmt: skip
        pos = m.end()
    return out


def _context(fragment: str, start: int, end: int, seg: Segment) -> str:
    text = html.unescape(fragment[max(seg.start, start - 120) : min(seg.end, end + 120)])
    return " ".join(text.split())


def _adjacent_link(fragment: str, seg: Segment, start: int, end: int) -> bool:
    """A link right before or after the words (nothing but spaces and punctuation between): two links in a row
    read as one."""
    if seg.before == "a" and not fragment[seg.start : start].strip(" \t\n,.;:—–-"):
        return True
    return seg.after == "a" and not fragment[end : seg.end].strip(" \t\n,.;:—–-")


GAP = re.compile(r"[^\W_]")  # a letter or a digit between two words of an anchor: something the words skipped


def _whole(fragment: str, window: list[Token]) -> bool:
    """The words are all there is from the first to the last: no number or other word in between that the
    tokenizer left out ("billion 2020 dollars" is not "billion dollars"), nor one they are cut out of ("Bit Casino"
    of "7Bit Casino")."""
    first, last = window[0].start, window[-1].end
    if GAP.match(fragment[first - 1 : first] or " ") or GAP.match(fragment[last : last + 1] or " "):
        return False
    return not any(
        GAP.search(ENTITY.sub(" ", fragment[a.end : b.start])) for a, b in zip(window, window[1:], strict=False)
    )


def find(fragment: str, phrase_stems: list[str], lang: str, *, taken: set[int] = frozenset()) -> Match | None:
    """The first place the text has these words in a row (by stem; a stop word by itself), in one run of text,
    in a block that got no link yet and not right beside another link."""
    n = len(phrase_stems)
    if not n:
        return None
    for seg in segments(fragment):
        if seg.block in taken:
            continue
        toks = tokens(fragment, seg, lang)
        for i in range(len(toks) - n + 1):
            window = toks[i : i + n]
            if window[0].run != window[-1].run:
                continue
            if all(t.stem == s or t.word == s for t, s in zip(window, phrase_stems, strict=True)):
                if not _whole(fragment, window):
                    continue
                start, end = window[0].start, window[-1].end
                if _adjacent_link(fragment, seg, start, end):
                    continue
                surface = " ".join(html.unescape(fragment[start:end]).split())
                return Match(start, end, surface, seg.block, _context(fragment, start, end, seg))
    return None


def find_text(fragment: str, surface: str, lang: str, *, taken: set[int] = frozenset()) -> Match | None:
    """The words of an anchor chosen before (an operator's own, or a proposal applied later), found again."""
    return find(fragment, [stem(w, lang) for w in surface_words(surface)], lang, taken=taken)


def surface_words(text: str) -> list[str]:
    return [normalize(w).replace("'", "") for w in WORD.findall(text or "")]


def natural(fragment: str, vocab: set[str], informative, lang: str, *, taken: set[int] = frozenset(),
            min_words: int = 2, max_words: int = 4, names: list[list[str]] = ()) -> Match | None:  # fmt: skip
    """The best words of the text to link a page with: 2–4 in a row, starting and ending on a content word, every
    content word one of the target's (its title, headings, keywords), two at least; the rarest on the site win.
    Words joined by a stop word ("income or wealth", "essay into shape") only as the target's own name says them
    (`names`: its names as stems, stop words as words): taken apart and put back, they say something else."""
    best, best_weight = None, 0.0
    for seg in segments(fragment):
        if seg.block in taken:
            continue
        toks = tokens(fragment, seg, lang)
        for n in range(max_words, min_words - 1, -1):
            for i in range(len(toks) - n + 1):
                w = toks[i : i + n]
                if w[0].run != w[-1].run or w[0].stop or w[-1].stop:
                    continue
                content = [t for t in w if not t.stop]
                if len(content) < 2 or any(t.stem not in vocab for t in content) or not _whole(fragment, w):
                    continue
                if len(content) < len(w) and not _said_in(w, names):
                    continue
                weight = sum(informative(t.stem) for t in content)
                if weight > best_weight and not _adjacent_link(fragment, seg, w[0].start, w[-1].end):
                    surface = " ".join(html.unescape(fragment[w[0].start : w[-1].end]).split())
                    best = Match(w[0].start, w[-1].end, surface, seg.block, _context(fragment, w[0].start,
                                                                                     w[-1].end, seg))  # fmt: skip
                    best_weight = weight
    return best


def _said_in(window: list[Token], names: list[list[str]]) -> bool:
    keys = [t.word if t.stop else t.stem for t in window]
    return any(name[i : i + len(keys)] == keys for name in names for i in range(len(name) - len(keys) + 1))


def readable(surface: str) -> str:
    """Why these words cannot be an anchor ("" when they can)."""
    words = surface.split()
    if not words:
        return "no words"
    if len(words) > MAX_ANCHOR_WORDS or len(surface) > MAX_ANCHOR_CHARS:
        return "too long for an anchor"
    if surface.casefold() in GENERIC:
        return "a generic anchor"
    if all(w.isdigit() for w in words):
        return "only numbers"
    return ""


def href_of(path: str) -> str:
    return quote(path, safe=PATH_SAFE)


def link(fragment: str, match: Match, href: str) -> str:
    """The fragment with the link around the match; Unsafe when anything but the link would change."""
    opening = f'<a href="{html.escape(href, quote=True)}">'
    out = fragment[: match.start] + opening + fragment[match.start : match.end] + "</a>" + fragment[match.end :]
    check(fragment, out)
    return out


def links_in(fragment: str) -> list[Node]:
    return parse(fragment).find_all("a")


def check(before: str, after: str) -> None:
    if " ".join(text_of(before).split()) != " ".join(text_of(after).split()):
        raise Unsafe("the visible text would change")
    old, new = links_in(before), links_in(after)
    if len(new) != len(old) + 1:
        raise Unsafe("not exactly one link more")
    if any(any(a.tag == "a" for a in n.ancestors()) for n in new):
        raise Unsafe("a link inside a link")


def unlink(fragment: str, href: str, anchor: str) -> str | None:
    """The fragment without the link to `href` around `anchor` (its words kept), None when it has no such link."""
    for a in parse(fragment).find_all("a"):
        if a.attrs.get("href", "") == href and " ".join(a.text().split()) == " ".join(anchor.split()):
            return fragment[: a.start] + fragment[a.inner_start : a.inner_end] + fragment[a.end :]
    return None
