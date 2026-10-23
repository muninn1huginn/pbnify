"""What Claude must answer (JSON schemas), the checks an article passes before it becomes a post, and the fake
provider's answers for tests and the test stand.

Claude's text is data: it is checked here and escaped when it becomes markup (render.py), never taken as HTML.
"""

import re

from django.utils.text import slugify

from apps.linkplacement.answers import MARKUP, URLISH, clean_slug

from .render import strip_private

BLOCK_TYPES = ["heading", "paragraph", "list"]
TITLE_MAX = 70
DESCRIPTION = (90, 180)
MIN_HEADINGS = 3
WORDS_LOW, WORDS_HIGH = 0.6, 1.8  # of the words asked for

ARTICLE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "H1 and <title>, at most 65 characters"},
        "slug": {"type": "string"},
        "meta_description": {"type": "string"},
        "summary": {"type": "string", "description": "1–2 sentences for the site's list of articles"},
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"enum": BLOCK_TYPES},
                    "level": {"type": "integer", "description": "Headings: 2 or 3; 0 for other blocks"},
                    "text": {"type": "string"},
                    "items": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["type", "level", "text", "items"],
                "additionalProperties": False,
            },
        },
        "links": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "One of the site's pages given"},
                    "anchor": {"type": "string", "description": "A phrase of one of your paragraphs, verbatim"},
                },
                "required": ["path", "anchor"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["title", "slug", "meta_description", "summary", "blocks", "links"],
    "additionalProperties": False,
}

IDEAS_SCHEMA = {
    "type": "object",
    "properties": {
        "topics": {"type": "array", "items": {"type": "string"}},
        "hub_title": {"type": "string", "description": "The articles section's name"},
        "latest_heading": {"type": "string", "description": "The heading over the newest articles"},
    },
    "required": ["topics", "hub_title", "latest_heading"],
    "additionalProperties": False,
}


def block_text(block: dict) -> str:
    return " ".join([block.get("text") or "", *(block.get("items") or [])])


def word_count(blocks: list[dict]) -> int:
    return sum(len(block_text(b).split()) for b in blocks)


def _plain(text: str, what: str) -> list[str]:
    problems = []
    if MARKUP.search(text):
        problems.append(f"{what}: plain text only (no HTML or Markdown)")
    if URLISH.search(text):
        problems.append(f"{what}: no URLs or domain names")
    return problems


def check_article(data: dict, ctx: dict, *, edited: bool = False) -> list[str]:
    """Why the answer cannot be a post (empty: it can). ctx: keyword, words, pages ({path: title}). An admin's
    edit (edited) is held to the form, not to the length and the keyword Claude was asked for."""
    if not isinstance(data, dict):
        return ["the answer is not the JSON asked for"]
    problems = []
    title = (data.get("title") or "").strip()
    description = (data.get("meta_description") or "").strip()
    blocks = data.get("blocks") or []
    if not title or len(title) > TITLE_MAX:
        problems.append(f"title: 1–{TITLE_MAX} characters (got {len(title)})")
    if not DESCRIPTION[0] <= len(description) <= DESCRIPTION[1]:
        problems.append(f"meta_description: {DESCRIPTION[0]}–{DESCRIPTION[1]} characters (got {len(description)})")
    if not (data.get("summary") or "").strip():
        problems.append("summary: empty")
    for what, text in (("title", title), ("meta_description", description), ("summary", data.get("summary") or "")):
        problems += _plain(text, what)
    for i, b in enumerate(blocks):
        if b.get("type") not in BLOCK_TYPES:
            problems.append(f"block {i + 1}: unknown type {b.get('type')!r}")
        elif b["type"] == "heading" and b.get("level") not in (2, 3):
            problems.append(f"block {i + 1}: a heading is level 2 or 3")
        elif b["type"] == "list" and not b.get("items"):
            problems.append(f"block {i + 1}: an empty list")
        elif b["type"] != "list" and not (b.get("text") or "").strip():
            problems.append(f"block {i + 1}: empty text")
        problems += _plain(block_text(b), f"block {i + 1}")
    if sum(1 for b in blocks if b.get("type") == "heading" and b.get("level") == 2) < MIN_HEADINGS:
        problems.append(f"at least {MIN_HEADINGS} level 2 headings")
    if blocks and blocks[0].get("type") != "paragraph":
        problems.append("the article starts with a paragraph (the answer), not a heading or a list")
    count, asked = word_count(blocks), ctx["words"]
    if not edited and not asked * WORDS_LOW <= count <= asked * WORDS_HIGH:
        problems.append(f"about {asked} words (got {count})")
    keyword = "" if edited else ctx["keyword"].casefold()
    first = next((b.get("text") or "" for b in blocks if b.get("type") == "paragraph"), "")
    if keyword and not _mentions(title, keyword):
        problems.append(f"the title does not mention the keyword “{ctx['keyword']}”")
    if keyword and not _mentions(first, keyword):
        problems.append(f"the first paragraph does not mention the keyword “{ctx['keyword']}”")
    problems += _check_links(data.get("links") or [], blocks, ctx)
    return problems


def _mentions(text: str, keyword: str) -> bool:
    """The keyword's words are all in the text (in any order or form close enough: the stem's first letters)."""
    have = [w[:5] for w in re.findall(r"\w+", text.casefold())]
    return all(any(h.startswith(w[:5]) for h in have) for w in re.findall(r"\w+", keyword) if len(w) > 2)


def _check_links(links: list[dict], blocks: list[dict], ctx: dict) -> list[str]:
    problems, seen = [], set()
    paragraphs = [b.get("text") or "" for b in blocks if b.get("type") == "paragraph"]
    for link in links:
        path, anchor = link.get("path") or "", (link.get("anchor") or "").strip()
        if path not in ctx["pages"]:
            problems.append(f"link to {path!r}: not one of the site's pages given")
        elif path in seen:
            problems.append(f"link to {path}: once only")
        elif not anchor or not any(anchor in p for p in paragraphs):
            problems.append(f"link to {path}: its anchor “{anchor}” is not in any paragraph, verbatim")
        elif not 1 <= len(anchor.split()) <= 8:
            problems.append(f"link to {path}: an anchor of 1–8 words")
        seen.add(path)
    if ctx["pages"] and not links:
        problems.append("no links to the site's own pages")
    return problems


def slug_for(data: dict, taken: set[str]) -> str:
    return clean_slug(data.get("slug") or "", data.get("title") or "", taken)


def clean(data: dict) -> dict:
    """The answer as a post keeps it: stripped, without the private-use characters render.py marks links with."""

    def s(text) -> str:
        return strip_private(text or "").strip()

    return {
        "title": s(data["title"]),
        "meta_description": s(data["meta_description"]),
        "summary": s(data["summary"]),
        "blocks": [{"type": b["type"], "level": b.get("level") or 0, "text": s(b.get("text")),
                    "items": [s(i) for i in b.get("items") or [] if s(i)]} for b in data["blocks"]],
        "links": [{"path": link["path"], "anchor": s(link["anchor"])} for link in data["links"]],
    }  # fmt: skip


# --- the fake provider's answers ------------------------------------------------------------------------------


def fake_article(c: dict) -> dict:
    keyword = c.get("keyword") or "garden care"
    words = int(c.get("words") or 300)
    filler = f"This part explains {keyword} with practical detail for the reader and nothing invented. "
    para = filler * max(1, words // 60)
    pages = list((c.get("pages") or {}).items())[:2]
    first = f"{keyword.capitalize()} is simpler than it seems, and this guide walks through it step by step."
    blocks = [{"type": "paragraph", "level": 0, "text": first + " " + para, "items": []}]
    links = []
    for i, (path, _title) in enumerate(pages):
        anchor = f"related guide {i + 1}"
        blocks[0]["text"] += f" See the {anchor} for more."
        links.append({"path": path, "anchor": anchor})
    for n in range(1, 4):
        blocks += [{"type": "heading", "level": 2, "text": f"Part {n} of {keyword}", "items": []},
                   {"type": "paragraph", "level": 0, "text": para, "items": []}]  # fmt: skip
    blocks.append({"type": "list", "level": 0, "text": "", "items": ["First step", "Second step"]})
    return {
        "title": f"{keyword.capitalize()}: a practical guide"[:TITLE_MAX],
        "slug": slugify(keyword) or "guide",
        "meta_description": f"Everything about {keyword}: what to do, what to avoid and how to start, explained "
        "plainly for beginners and the curious.",
        "summary": f"A practical guide to {keyword}.",
        "blocks": blocks,
        "links": links,
    }


def fake_ideas(c: dict) -> dict:
    seed = c.get("seed") or "garden"
    return {
        "topics": [f"how to start {seed}", f"{seed} for beginners", f"best {seed} tools", f"{seed} mistakes"],
        "hub_title": "Articles",
        "latest_heading": "Latest articles",
    }
