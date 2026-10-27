"""What Claude must answer (JSON schemas), the checks its answer passes before it becomes a revision, and the
fake provider's answers for tests and the test stand.

Claude's text is data: it is checked here and escaped when it becomes markup (markup.py), never taken as HTML.
"""

import re

from django.utils.text import slugify

TYPES = ["homepage", "existing_page", "new_page"]
BLOCK_TYPES = ["heading", "paragraph", "list"]
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
URLISH = re.compile(r"https?://|www\.|\b[a-z0-9-]+\.(?:com|net|org|io|ua|pl|de|ru|info|biz)\b", re.I)
MARKUP = re.compile(r"[<>]|\]\(|\*\*|^#", re.M)
SENTENCE = re.compile(r"[.!?…]+(?:\s|$)")
MAX_PASSAGE = 800
MIN_PAGE_WORDS = 250

INSERT_SCHEMA = {
    "type": "object",
    "properties": {
        "placement_type": {"enum": TYPES},
        "section_id": {"type": "string",
                       "description": "The place the passage follows: a section, a paragraph in one, or \"end\""},
        "suggested_text": {"type": "string", "description": "2–4 sentences, plain text, with the anchor once"},
        "anchor_text": {"type": "string"},
        "target_url": {"type": "string"},
        "disclosure_required": {"type": "boolean"},
        "relevance": {"type": "integer", "description": "0–100: how well the acceptor fits this page"},
        "fits": {"type": "boolean"},
        "reason": {"type": "string", "description": "Why this place, for the editor"},
        "alternative_page": {"type": "string", "description": "When it does not fit: a better page's path, or empty"},
        "new_page_topic": {"type": "string", "description": "When it does not fit: a new page's topic, or empty"},
    },
    "required": ["placement_type", "section_id", "suggested_text", "anchor_text", "target_url", "disclosure_required",
                 "relevance", "fits", "reason", "alternative_page", "new_page_topic"],
    "additionalProperties": False,
}  # fmt: skip

NEW_PAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "placement_type": {"enum": TYPES},
        "title": {"type": "string", "description": "The page's H1 and <title>"},
        "slug": {"type": "string"},
        "meta_description": {"type": "string"},
        "nav_label": {"type": "string"},
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"enum": BLOCK_TYPES},
                    "level": {"type": "integer", "description": "Headings: 2, 3 or 4; 0 for other blocks"},
                    "text": {"type": "string"},
                    "items": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["type", "level", "text", "items"],
                "additionalProperties": False,
            },
        },
        "anchor_text": {"type": "string"},
        "target_url": {"type": "string"},
        "disclosure_required": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["placement_type", "title", "slug", "meta_description", "nav_label", "blocks", "anchor_text",
                 "target_url", "disclosure_required", "reason"],
    "additionalProperties": False,
}  # fmt: skip


def _plain(text: str, what: str, anchor: str = "") -> list[str]:
    problems = []
    if MARKUP.search(text):
        problems.append(f"{what}: plain text only (no HTML or Markdown)")
    rest = text.replace(anchor, "") if anchor else text
    if URLISH.search(rest):
        problems.append(f"{what}: no URLs or domain names besides the anchor")
    return problems


def _common(data: dict, ctx: dict) -> list[str]:
    problems = []
    if data.get("placement_type") != ctx["placement_type"]:
        problems.append(f"placement_type must be {ctx['placement_type']}")
    if (data.get("anchor_text") or "").strip() != ctx["anchor"]:
        problems.append(f"anchor_text must be exactly “{ctx['anchor']}”")
    if (data.get("target_url") or "").strip() != ctx["url"]:
        problems.append(f"target_url must be exactly {ctx['url']}")
    paid = ctx.get("paid", True)
    if data.get("disclosure_required") is not paid:
        problems.append(f"disclosure_required must be {str(paid).lower()}: "
                        + ("this is a paid placement" if paid else "an editorial link is not labelled"))  # fmt: skip
    return problems


def check_insert(data: dict, ctx: dict) -> list[str]:
    """Problems with a passage answer (empty = it can be used). The passage is checked whatever the relevance:
    the link goes on the chosen page."""
    problems = _common(data, ctx)
    text = (data.get("suggested_text") or "").strip()
    count = text.count(ctx["anchor"])
    if count != 1:
        problems.append(f"suggested_text must contain the anchor “{ctx['anchor']}” exactly once (found {count})")
    if not text or len(text) > MAX_PASSAGE:
        problems.append(f"suggested_text: 2–4 sentences, at most {MAX_PASSAGE} characters")
    elif len(SENTENCE.findall(text + " ")) > 5:
        problems.append("suggested_text: 2–4 sentences")
    problems += _plain(text, "suggested_text", ctx["anchor"])
    places = ctx.get("place_ids") or ctx["section_ids"]
    if data.get("section_id") not in [*places, "end"]:
        problems.append(f"section_id must be one of {', '.join([*places, 'end'])}")
    return problems


def page_words(blocks: list[dict]) -> int:
    return sum(len(b.get("text", "").split()) + sum(len(i.split()) for i in b.get("items") or []) for b in blocks)


def check_new_page(data: dict, ctx: dict) -> list[str]:
    problems = _common(data, ctx)
    blocks = data.get("blocks") or []
    title = (data.get("title") or "").strip()
    if not 5 <= len(title) <= 150:
        problems.append("title: 5–150 characters")
    if not (data.get("meta_description") or "").strip():
        problems.append("meta_description is required")
    level = 1
    for i, b in enumerate(blocks):
        if b.get("type") not in BLOCK_TYPES:
            problems.append(f"block {i + 1}: a heading, a paragraph or a list")
            continue
        if b["type"] == "heading":
            if b["level"] not in (2, 3, 4) or b["level"] > level + 1:
                problems.append(f"block {i + 1}: headings start at level 2 and never skip a level")
            level = b["level"]
        if b["type"] == "list" and not b.get("items"):
            problems.append(f"block {i + 1}: a list needs items")
        problems += _plain(" ".join([b.get("text", ""), *(b.get("items") or [])]), f"block {i + 1}", ctx["anchor"])
    in_paragraphs = sum(b["text"].count(ctx["anchor"]) for b in blocks if b["type"] == "paragraph")
    if in_paragraphs != 1:
        problems.append(f"the anchor “{ctx['anchor']}” must appear in exactly one paragraph, once ({in_paragraphs})")
    if page_words(blocks) < MIN_PAGE_WORDS:
        problems.append(f"the page is too short: at least {MIN_PAGE_WORDS} words of text")
    problems += _plain(title, "title")
    return problems


def clean_slug(value: str, title: str, taken: set[str]) -> str:
    """A slug that is free on the site: Claude's if it is a good one, else from the title; numbered if taken."""
    slug = value.strip().lower() if SLUG.match(value.strip().lower() or "-") else slugify(title, allow_unicode=False)
    slug = (slug or "page")[:80].strip("-")
    candidate, n = slug, 2
    while candidate in taken:
        candidate, n = f"{slug}-{n}", n + 1
    return candidate


# --- the fake provider's answers -------------------------------------------------------------------------


def fake_insert(ctx: dict) -> dict:
    ids = ctx.get("section_ids") or []
    fits = not ctx.get("fake_irrelevant")
    return {
        "placement_type": ctx["placement_type"],
        "section_id": ids[-1] if ids else "end",
        "suggested_text": f"Readers interested in {ctx.get('site_topic') or 'this topic'} often compare options. "
        f"{ctx['anchor']} is one place to look.",
        "anchor_text": ctx["anchor"],
        "target_url": ctx["url"],
        "disclosure_required": ctx.get("paid", True),
        "relevance": 80 if fits else 20,
        "fits": fits,
        "reason": "Continues the last section's subject",
        "alternative_page": "",
        "new_page_topic": "" if fits else f"A guide to {ctx.get('acceptor_topic') or 'the subject'}",
    }


def fake_new_page(ctx: dict) -> dict:
    topic = ctx.get("topic") or "Guide"
    filler = " ".join(f"{topic} detail {i}, explained for readers." for i in range(20))
    return {
        "placement_type": "new_page",
        "title": f"{topic}: a practical guide",
        "slug": slugify(topic) or "guide",
        "meta_description": f"{topic}: what matters, how to choose and where to start, in a short practical guide.",
        "nav_label": topic[:30],
        "blocks": [
            {"type": "paragraph", "level": 0, "text": f"{topic} in brief. {filler}", "items": []},
            {"type": "heading", "level": 2, "text": "What to look at", "items": []},
            {"type": "paragraph", "level": 0, "text": f"{filler} See {ctx['anchor']} for more.", "items": []},
            {"type": "list", "level": 0, "text": "", "items": ["First point", "Second point"]},
            {"type": "heading", "level": 2, "text": "Where to start", "items": []},
            {"type": "paragraph", "level": 0, "text": filler, "items": []},
        ],
        "anchor_text": ctx["anchor"],
        "target_url": ctx["url"],
        "disclosure_required": ctx.get("paid", True),
        "reason": "A guide on the topic with one natural mention",
    }
