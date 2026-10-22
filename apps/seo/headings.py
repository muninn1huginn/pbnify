"""The competitors' headings grouped by meaning: "Casino payment methods", "Payment methods at casinos" and
"4. Casino payment methods" are one section. A group says how many competitors have it and how they word it,
which is what a structure is built from (and what a structure is missing).
"""

import math
import re
from collections import Counter

from .text import Tokens

SIMILAR = 0.5  # Jaccard of the headings' content stems
NUMBERING = re.compile(r"^\s*(?:\d+[.)]|[ivx]+\.)\s*", re.I)


def stems(text: str, lang: str) -> frozenset[str]:
    tokens = Tokens(NUMBERING.sub("", text), lang)
    return frozenset(s for s, stop in zip(tokens.stems, tokens.stop, strict=True) if not stop)


def similar(a: frozenset, b: frozenset) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= SIMILAR


def groups(competitors: list[dict], lang: str, limit: int = 40) -> list[dict]:
    """[{text, level, competitors, also: [other wordings], first}] from the competitors' H2–H4, the most shared
    first. `first` is the average place of the section in the competitors' pages (0 = top), to order it."""
    found: list[dict] = []
    readable = [c for c in competitors if not c.get("error") and c.get("headings")]
    for n, c in enumerate(readable):
        total = len(c["headings"])
        for i, h in enumerate(c["headings"]):
            key = stems(h["text"], lang)
            if not key or h["level"] == 1:  # a page has its own H1: only the sections are shared
                continue
            group = next((g for g in found if similar(g["key"], key)), None)
            if group is None:
                group = {"key": key, "texts": Counter(), "levels": Counter(), "who": set(), "places": []}
                found.append(group)
            group["texts"][NUMBERING.sub("", h["text"]).strip()] += 1
            group["levels"][min(h["level"], 4)] += 1
            if n not in group["who"]:
                group["who"].add(n)
                group["places"].append(i / max(total, 1))
    out = []
    for g in found:
        texts = [t for t, _ in g["texts"].most_common()]
        out.append(
            {
                "text": texts[0],
                "level": g["levels"].most_common(1)[0][0],
                "competitors": len(g["who"]),
                "also": texts[1:4],
                "first": round(sum(g["places"]) / len(g["places"]), 3),
            }
        )
    out.sort(key=lambda g: (-g["competitors"], g["first"]))
    return out[:limit]


def missing(suggested: list[dict], structure: list[dict], lang: str, pages: int) -> list[dict]:
    """Sections half the competitors (or more) have and the structure does not."""
    ours = [stems(h["text"], lang) for h in structure]
    needed = max(2, math.ceil(pages / 2))
    return [
        g for g in suggested if g["competitors"] >= needed and not any(similar(stems(g["text"], lang), o) for o in ours)
    ]
