"""SEO checks of a page revision against the page's SEO work (keywords, approved structure, terms, questions).

Advice, not a gate: the result goes next to the editorial QA (page.qa["seo"]) with a 0–100 score, and nothing
here blocks an approval. Every keyword gets its own row: where it is (title = H1, meta, first 100 words,
headings, slug) and how often, with too much flagged as well as too little.
"""

import re
from collections import Counter

from apps.aigen.validation import slugify
from apps.builder.blockstyle import flat

from . import tfidf
from .text import Tokens, phrase_key, words

DENSITY_MAX = 3.0  # % of the words for a one-word keyword; multi-word keywords are held to less
META = (50, 160)
TITLE_MAX = 70


def text_parts(content: dict) -> tuple[str, list[dict], str]:
    """(body text, headings [{level, text}] with the title as H1, FAQ text)."""
    body, faq = [content.get("summary") or ""], []
    headings = [{"level": 1, "text": content.get("title") or ""}]
    for b in flat(content.get("blocks") or []):
        if b.get("type") == "heading":
            headings.append({"level": b.get("level") or 2, "text": b.get("text") or ""})
            body.append(b.get("text") or "")
        elif b.get("type") == "faq":
            faq += [b.get("text") or ""] + [x for qa in b.get("qa") or [] for x in (qa.get("q", ""), qa.get("a", ""))]
        elif b.get("type") not in ("cta", "button", "link", "navigation"):  # a link's label is not the page's text
            body += [b.get("heading") or "", b.get("text") or "", *(b.get("items") or [])]
            body += [cell for row in b.get("rows") or [] for cell in row]
            body += [x for tab in b.get("tabs") or [] for x in (tab.get("label", ""), tab.get("text", ""))]
    return "\n".join(p for p in body if p), headings, "\n".join(faq)


def norm(text: str) -> str:
    return " ".join(words(text))


def structure_diff(approved: list[dict], actual: list[dict]) -> list[str]:
    """What differs from the approved headings, in reading order (empty = followed)."""
    want = [(h["level"], norm(h["text"])) for h in approved]
    have = [(h["level"], norm(h["text"])) for h in actual]
    if want == have:
        return []
    out = []
    have_texts = {t: lvl for lvl, t in have}
    want_texts = {t: lvl for lvl, t in want}
    for (lvl, t), h in zip(want, approved, strict=True):
        if t not in have_texts:
            out.append(f"missing H{lvl} “{h['text']}”")
        elif have_texts[t] != lvl:
            out.append(f"“{h['text']}” is H{have_texts[t]}, approved as H{lvl}")
    out += [f"added H{lvl} “{h['text']}”" for (lvl, t), h in zip(have, actual, strict=True) if t not in want_texts]
    if not out:
        out.append("the headings are in another order")
    return out


def repeats(tokens: Tokens, allowed: set[str]) -> list[tuple[str, int]]:
    """Phrases (2–3 words) repeated more than a text of this length needs, outside the keywords and terms."""
    limit = max(4, len(tokens) // 120)
    found = Counter()
    forms = {}
    for n in (2, 3):
        for key, surface in tokens.ngrams(n):
            if key not in allowed:
                found[key] += 1
                forms.setdefault(key, surface)
    return [(forms[k], c) for k, c in found.most_common(5) if c > limit]


def check(content: dict, seo, *, locale: str, slug: str, target_words: int) -> dict:
    lang = locale.split("-")[0].lower()
    body, headings, faq = text_parts(content)
    tokens = Tokens(body + "\n" + faq, lang)
    total = len(tokens) or 1
    title = content.get("title") or ""
    meta = content.get("meta_description") or ""
    first = " ".join(Tokens(body, lang).words[:100])
    title_t, meta_t, first_t = Tokens(title, lang), Tokens(meta, lang), Tokens(first, lang)
    heads_t = Tokens("\n".join(h["text"] for h in headings[1:]), lang)
    checks = []

    def add(code: str, ok: bool, message: str, severity: str = "warning"):
        checks.append({"code": code, "ok": bool(ok), "level": severity, "message": message})

    rows = []
    for k in seo.keywords:
        key = phrase_key(k["keyword"], lang)
        count = tokens.count(key)
        n = max(1, len(key.split()))
        density = round(count * n / total * 100, 2)
        top = DENSITY_MAX / n
        row = {
            "keyword": k["keyword"],
            "volume": k["volume"],
            "primary": k["primary"],
            "title": title_t.count(key) > 0,
            "meta": meta_t.count(key) > 0,
            "first_100": first_t.count(key) > 0,
            "headings": heads_t.count(key),
            "slug": slugify(k["keyword"]) in slug if k["primary"] else None,
            "count": count,
            "density": density,
            "status": "missing" if not count else "too_many" if density > top else "ok",
        }
        rows.append(row)
        if k["primary"]:
            add("primary_title", row["title"], f"Primary keyword “{k['keyword']}” in the title and H1", "error")
            add("primary_meta", row["meta"], "Primary keyword in the meta description")
            add("primary_first", row["first_100"], "Primary keyword in the first 100 words")
            add("primary_slug", row["slug"], f"Primary keyword in the URL (/{slug}/)")
        if row["status"] == "too_many":
            add("overuse", False, f"“{k['keyword']}” is {density}% of the text (over {top:.1f}%): reads as spam")
    others = [r for r in rows if not r["primary"]]
    if others:
        used = sum(r["count"] > 0 for r in others)
        add("secondary", used == len(others), f"Additional keywords used: {used} of {len(others)}", "info")

    add("meta_present", bool(meta.strip()), "Meta description is written", "error")
    add(
        "meta_length",
        META[0] <= len(meta) <= META[1],
        f"Meta description is {len(meta)} characters ({META[0]}–{META[1]})",
    )
    add("title_length", 0 < len(title) <= TITLE_MAX, f"Title is {len(title)} characters (up to {TITLE_MAX})")

    if seo.structure_approved:
        diff = structure_diff(seo.structure, headings)
        add(
            "structure",
            not diff,
            "Follows the approved structure" + (": " + "; ".join(diff[:8]) if diff else ""),
            "error",
        )

    words_now = len(Tokens(body, lang))
    if target_words:
        ratio = words_now / target_words
        add("length", 0.85 <= ratio <= 1.35, f"{words_now} words, target {target_words} ({ratio:.0%})")

    plan = seo.term_plan or {}
    briefed = tfidf.brief_terms((seo.terms or {}).get("terms", []), seo.excluded_terms, plan)
    terms = tfidf.mentions(briefed, body + "\n" + faq, lang, target_words or words_now, plan)
    term_score = tfidf.coverage_score(terms) if terms else None
    if terms:
        must_missing = [t["term"] for t in terms if t["importance"] == "must" and t["status"] == "missing"]
        too_many = [t["term"] for t in terms if t["status"] == "too_many"]
        add("terms", term_score >= 60, f"Topic terms in range: {term_score}%")
        if must_missing:
            add("terms_must", False, "MUST terms not used: " + ", ".join(must_missing[:10]), "info")
        if too_many:
            add("terms_many", False, "Used more than competitors do: " + ", ".join(too_many[:10]))

    allowed = {phrase_key(k["keyword"], lang) for k in seo.keywords} | {t["key"] for t in terms}
    repeated = repeats(tokens, allowed)
    sentences = Counter(norm(s) for s in re.split(r"(?<=[.!?])\s+", body) if len(norm(s).split()) >= 5)
    twice = [s for s, c in sentences.items() if c > 1]
    add(
        "repeats",
        not repeated and not twice,
        "No repetitive phrases"
        if not repeated and not twice
        else "Repeats: "
        + ", ".join([f"“{p}” ×{c}" for p, c in repeated] + [f"a sentence ×2: “{s[:60]}”" for s in twice[:3]]),
    )

    if seo.selected_questions:
        asked = {
            norm(qa.get("q", ""))
            for b in flat(content.get("blocks") or [])
            if b.get("type") == "faq"
            for qa in b.get("qa") or []
        }
        missing = [q for q in seo.selected_questions if not _answered(norm(q), asked)]
        add(
            "faq",
            not missing,
            "FAQ answers the selected questions" + (": missing " + " | ".join(missing[:5]) if missing else ""),
        )

    weights = {"error": 3, "warning": 2, "info": 1}
    score = round(100 * sum(weights[c["level"]] for c in checks if c["ok"]) / sum(weights[c["level"]] for c in checks))
    if term_score is not None:
        score = round(score * 0.7 + term_score * 0.3)
    return {
        "score": score,
        "checks": checks,
        "keywords": rows,
        "terms": [{k: t[k] for k in ("term", "importance", "range", "count", "status", "coverage")} for t in terms],
        "words": words_now,
        "target_words": target_words,
    }


def _answered(question: str, asked: set[str]) -> bool:
    if question in asked:
        return True
    q = set(question.split())
    return any(len(q & set(a.split())) >= 0.6 * max(len(q), 1) for a in asked)
