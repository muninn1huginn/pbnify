"""The editor's HTML made into page HTML, and an edited region merged into the page it came from.

    normalize(body, policy)       what the editor sent → markup a hand-written page would have (sanitised,
                                  no <p> inside a lone list item or cell, no empty paragraphs)
    merge(original, edited)       the edited region with the original bytes of every block that did not change
    canonical(fragment)           the form two fragments are compared in

A restored page keeps its own way of writing HTML (quotes, entities, line breaks, attribute order). Writing the
whole region out again would give every edited page the same, different style: a footprint. merge() therefore
keeps each top-level block that is unchanged, byte for byte, and writes only the blocks the operator changed.
"""

import re
from collections import Counter
from difflib import SequenceMatcher

from apps.builder.dom import BLOCKS, Edits, parse
from apps.builder.sanitize import Policy, clean

TOP_BLOCKS = BLOCKS | {"li", "dd", "dt", "tr", "tbody", "thead", "tfoot", "caption", "figcaption"}
WRAPPERS = ("li", "td", "th", "dd", "dt")  # a lone <p> inside is the editor's, not the page's
EMPTY_P = re.compile(r"<p>(?:\s|&nbsp;| |<br>)*</p>")
BETWEEN_TAGS = re.compile(r">\s+<")
SPACE = re.compile(r"\s+")
TBODY = re.compile(r"</?tbody>")


def _unwrap_lone_paragraphs(markup: str) -> str:
    """<li><p>text</p></li> → <li>text</li>: ProseMirror wraps every list item and cell in a paragraph."""
    for _ in range(8):  # nested lists: each pass unwraps one level
        root = parse(markup)
        edits = Edits(markup)
        for node in root.iter():
            if node.tag not in WRAPPERS:
                continue
            kids = node.children
            if len(kids) == 1 and kids[0].tag == "p" and not node.texts:
                p = kids[0]
                if any(n.tag in TOP_BLOCKS for n in p.children):
                    continue
                edits.replace(p.start, p.end, markup[p.inner_start : p.inner_end])
        if not edits.spans:
            return markup
        markup = edits.apply()
    return markup


def normalize(body: str, policy: Policy) -> str:
    out = clean(body, policy)
    out = _unwrap_lone_paragraphs(out)
    out = EMPTY_P.sub("", out)
    return out.strip()


def canonical(fragment: str, policy: Policy) -> str:
    """Equal for two fragments a reader cannot tell apart: sanitised, tbody implied, whitespace between tags
    and runs of spaces ignored."""
    out = TBODY.sub("", clean(fragment, policy))
    return SPACE.sub(" ", BETWEEN_TAGS.sub("><", out)).strip()


def _spans(text: str) -> list[tuple[int, int]]:
    """The top-level blocks of a fragment as (start, end); loose text and inline elements in a row are one."""
    root = parse(text)
    spans: list[tuple[int, int]] = []
    run: list[int] = []  # [start, end] of the inline run being collected

    def loose(a: int, b: int) -> None:
        seg = text[a:b]
        if seg.strip():
            start, end = a + len(seg) - len(seg.lstrip()), b - (len(seg) - len(seg.rstrip()))
            if run:
                run[1] = end
            else:
                run.extend([start, end])

    def flush() -> None:
        if run:
            spans.append((run[0], run[1]))
            run.clear()

    pos = 0
    for child in root.children:
        loose(pos, child.start)
        if child.tag in TOP_BLOCKS:
            flush()
            spans.append((child.start, child.end))
        elif run:
            run[1] = child.end
        else:
            run.extend([child.start, child.end])
        pos = child.end
    loose(pos, len(text))
    flush()
    return spans


def spans_of(text: str) -> list[tuple[int, int]]:
    """Where the top-level blocks of a fragment are: (start, end) each."""
    return _spans(text)


def blocks_of(text: str) -> list[str]:
    """The top-level blocks of a fragment, as written (what merge() keeps or replaces one by one)."""
    return [text[a:b] for a, b in _spans(text)]


def _separator(text: str, spans: list[tuple[int, int]]) -> str:
    gaps = Counter(text[a[1] : b[0]] for a, b in zip(spans, spans[1:], strict=False))
    return gaps.most_common(1)[0][0] if gaps else "\n"


def merge(original: str, edited: str, policy: Policy) -> str:
    """The region as published: the original's unchanged blocks as they were, the changed ones as edited.

    A block the editor cannot show (a script, an embed: nothing of it survives sanitising) cannot have been
    removed by the operator, so it stays where it was. A changed block keeps the spacing of the one it replaces."""
    old, new = _spans(original), _spans(edited)
    old_c = [canonical(original[a:b], policy) for a, b in old]
    new_c = [canonical(edited[a:b], policy) for a, b in new]
    if [c for c in old_c if c] == new_c:
        return original
    sep = _separator(original, old)
    prefix = original[: old[0][0]] if old else "\n"
    suffix = original[old[-1][1] :] if old else "\n"
    out: list[str] = []

    def gap_before(i: int) -> str:
        return original[old[i - 1][1] : old[i][0]] if i > 0 else sep

    def emit(gap: str, text: str) -> None:
        out.append((gap if out else "") + text)

    for op, i1, i2, j1, j2 in SequenceMatcher(None, old_c, new_c, autojunk=False).get_opcodes():
        if op == "equal":
            for i in range(i1, i2):
                emit(gap_before(i), original[old[i][0] : old[i][1]])
            continue
        replaced = [i for i in range(i1, i2) if old_c[i]]  # the visible blocks this edit replaces
        for i in range(i1, i2):
            if not old_c[i]:
                emit(gap_before(i), original[old[i][0] : old[i][1]])
        for k, j in enumerate(range(j1, j2)):
            emit(gap_before(replaced[k]) if k < len(replaced) else sep, edited[new[j][0] : new[j][1]])
    return prefix + "".join(out) + suffix
