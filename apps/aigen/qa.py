"""Quality gate for one page revision and for a whole run. Issues are blockers or warnings, never silently fixed.

A blocker stops approval until the page is edited or regenerated; a warning (or any claim that needs a source)
sends the page to review. Duplicate detection uses word shingles across the run's pages of the same locale - it
is internal QA, nothing is published from it.
"""

import re
from dataclasses import dataclass

from apps.builder.blockstyle import flat

from .validation import check_content

PHONE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
URL = re.compile(r"https?://\S+|www\.\S+", re.I)
MEDICAL = re.compile(
    r"\b(cures?|heals?|treats?|guarantee[ds]?|clinically proven|100\s?%|лікує|виліковує|гарантує|гарантовано"
    r"|клінічно доведено|вылечивает|лечит|гарантирует|leczy|gwarantuje)\b",
    re.I,
)
CYRILLIC = re.compile(r"[а-яіїєґё]", re.I)
LATIN = re.compile(r"[a-z]", re.I)
CYRILLIC_LANGS = {"uk", "ru", "bg", "sr", "mk", "be", "kk"}
SHORT_PAGES = {"home", "category", "about", "contact", "legal"}
DUPLICATE = 0.6


@dataclass
class Issue:
    severity: str  # blocker | warning
    code: str
    message: str

    def as_dict(self):
        return {"severity": self.severity, "code": self.code, "message": self.message}


def text_of(content: dict) -> str:
    parts = [content.get("title", ""), content.get("summary", "")]
    for b in flat(content.get("blocks") or []):
        parts += [b.get("heading", ""), b.get("text", ""), *(b.get("items") or [])]  # a card's heading too
        parts += [x for qa in b.get("qa") or [] for x in (qa.get("q", ""), qa.get("a", ""))]
        parts += [cell for row in b.get("rows") or [] for cell in row]  # a table's cells
        parts += [x for tab in b.get("tabs") or [] for x in (tab.get("label", ""), tab.get("text", ""))]
    return "\n".join(p for p in parts if p)


def shingles(text: str, n: int = 5) -> set[int]:
    words = re.findall(r"\w+", text.lower())
    return {hash(" ".join(words[i : i + n])) for i in range(max(0, len(words) - n + 1))}


def similarity(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def check_page(page, content: dict, ctx: dict) -> list[Issue]:
    """ctx: spec (snapshot), contacts, facts, paths (internal paths that exist), others: {page_id: shingles},
    words: how long the page should be (from the competitors), None for a page short by nature."""
    issues = [Issue("blocker", "schema", p) for p in check_content(content)]
    spec = ctx["spec"]
    text = text_of(content)
    words = len(re.findall(r"\w+", text))
    target = ctx.get("words")
    if page.page_type not in SHORT_PAGES and target and words < target // 2:
        issues.append(Issue("warning", "too_short", f"{words} words; the pages that rank for it have about {target}"))
    if words < 30:
        issues.append(Issue("blocker", "empty", "The page has almost no text"))

    verified = " ".join(str(v) for v in (ctx.get("contacts") or {}).values())
    digits = re.sub(r"\D", "", verified)
    for phone in PHONE.findall(text):
        if re.sub(r"\D", "", phone) not in digits and len(re.sub(r"\D", "", phone)) >= 9:
            issues.append(Issue("blocker", "invented_contact", f"A phone number not among verified contacts: {phone}"))
    for mail in EMAIL.findall(text):
        if mail not in verified:
            issues.append(Issue("blocker", "invented_contact", f"An e-mail not among verified contacts: {mail}"))
    for url in URL.findall(text):
        issues.append(Issue("warning", "external_url", f"An address in the text (links are not rendered): {url}"))
    if page.page_type == "contact" and not ctx.get("contacts"):
        issues.append(Issue("blocker", "no_contacts", "A contact page needs verified contacts in the brand profile"))

    lowered = text.lower()
    for line in (spec.get("forbidden_claims") or "").splitlines():
        if line.strip() and line.strip().lower() in lowered:
            issues.append(Issue("blocker", "forbidden_claim", f"Forbidden claim: {line.strip()}"))
    for m in {m.group(0).lower() for m in MEDICAL.finditer(text)}:
        issues.append(Issue("warning", "health_claim", f"Wording that reads as a promise or medical claim: “{m}”"))
    for claim in content.get("claims") or []:
        if claim.get("basis") == "needs_source":
            issues.append(Issue("warning", "needs_source", f"Needs a source: {claim.get('claim', '')[:200]}"))

    lang = page.locale.split("-")[0].lower()
    cyr, lat = len(CYRILLIC.findall(text)), len(LATIN.findall(text))
    if lang in CYRILLIC_LANGS and cyr < lat:
        issues.append(Issue("warning", "language", f"Mostly Latin text on a {page.locale} page"))
    elif lang not in CYRILLIC_LANGS and cyr > lat:
        issues.append(Issue("warning", "language", f"Mostly Cyrillic text on a {page.locale} page"))

    meta = content.get("meta_description") or ""
    if not 50 <= len(meta) <= 160:
        issues.append(Issue("warning", "meta_length", f"Meta description is {len(meta)} characters (50–160)"))
    if len(content.get("title") or "") > 70:
        issues.append(Issue("warning", "title_length", "Title longer than 70 characters"))
    levels = [b.get("level") for b in flat(content.get("blocks") or []) if b.get("type") == "heading"]
    if levels and levels[0] != 2 or any(b - a > 1 for a, b in zip(levels, levels[1:], strict=False)):
        issues.append(Issue("warning", "headings", "Headings skip a level"))
    for b in flat(content.get("blocks") or []):
        hrefs = [b.get("href")] if b.get("type") in ("cta", "button", "card", "link") else []
        hrefs += [x.get("href") for x in b.get("links") or []]  # a navigation's
        for href in hrefs:  # a page of the site that is not there (a link to another site is not checked here)
            if href and href.startswith("/") and href not in ctx.get("paths", set()):
                issues.append(Issue("blocker", "broken_link", f"A {b['type']} links to a missing page {href}"))

    if ctx.get("site") is not None:
        from .media import check_media

        issues += [Issue(sev, "media", message) for sev, message in check_media(content, ctx["site"], page.locale)]

    own = shingles(text)
    for other_id, other in (ctx.get("others") or {}).items():
        if other_id != page.pk and similarity(own, other) > DUPLICATE:
            issues.append(Issue("warning", "duplicate", "Text largely repeats another page of the site"))
            break
    return issues


def score(issues: list[Issue]) -> int:
    return max(
        0, 100 - 25 * sum(i.severity == "blocker" for i in issues) - 5 * sum(i.severity == "warning" for i in issues)
    )


def verdict(issues: list[Issue], threshold: int) -> str:
    """The page status QA leads to."""
    if any(i.severity == "blocker" for i in issues):
        return "qa_failed"
    if issues or score(issues) < threshold:
        return "needs_review"
    return "draft"
