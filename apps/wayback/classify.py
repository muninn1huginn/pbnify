"""Cheap content signals for archived pages: parking pages, error pages, spam topics, dominant language."""

import re
from collections import Counter

from selectolax.lexbor import LexborHTMLParser

PARKED_PATTERNS = [
    r"domain (name )?(is|may be) for sale", r"buy this domain", r"this domain (has expired|is parked)",
    r"parked (free|domain)", r"sedo(parking)?\.com", r"parkingcrew", r"bodis\.com", r"dan\.com",
    r"hugedomains", r"afternic", r"undeveloped\.com", r"godaddy\.com/park", r"domain(s)? for sale",
    r"why am i seeing this (web ?site|page)",
    r"домен (продается|продається|продаётся)", r"цей домен", r"этот домен",
]  # fmt: skip
SPAM_TERMS = {
    "casino": r"\bcasino|\bslots?\b|\bpoker\b|\bbetting\b|\bsportsbook|казино|ставки на спорт",
    # "pharmacy" alone and "XXX" (a placeholder) are ordinary words on real sites
    "pharma": r"\bviagra|\bcialis|\blevitra|online pharmacy|pharmacy online|\b(?:buy|cheap) \w* ?pills\b",
    "adult": r"\bporn|\bescort|\bsex ?cams?\b",
    "loans": r"\bpayday loans?|\bfast loans?|кредит онлайн|займ",
    "replica": r"\breplica (watch|bag)|\bcheap (jerseys|ugg|nike)",
}
PARKED_RE = re.compile("|".join(PARKED_PATTERNS), re.I)
# Retirement/move notices: the original site is gone even though the page is "clean".
RETIRED_RE = re.compile(
    r"(this|our) (web)?site (has been|was|is being) (retired|archived|decommissioned|discontinued|shut down)"
    r"|(has|have) (been )?(moved|migrated) to (a new|our new|www\.|https?://)"
    r"|is no longer (available|maintained|being updated)"
    r"|(сайт|ресурс) (більше не|закрито|переїхав)",
    re.I,
)
SPAM_RE = {k: re.compile(v, re.I) for k, v in SPAM_TERMS.items()}
# Pages the archive kept with status 200 that are not pages: what their title or main heading says they are.
DEAD_KINDS = {
    "not found (soft 404)": r"\b404\b|page not found|\bnot found\b|nothing (was )?found|no (posts|results) found"
                            r"|сторінк[уиа] не знайден|страниц[аы] не найден|не найдено|página no encontrada"
                            r"|seite (wurde )?nicht gefunden|page introuvable|pagina non trovata|nie znaleziono"
                            r"|página não encontrada",
    "server error": r"internal server error|bad gateway|service (temporarily )?unavailable|gateway time-?out"
                    r"|error establishing a database connection|database error|^\s*fatal error",
    "access denied": r"403 forbidden|^\s*forbidden\s*$|access denied",
    "suspended hosting": r"account (has been )?suspended|(web)?site (is )?(suspended|disabled)"
                         r"|bandwidth limit exceeded",
    "bot challenge": r"just a moment\.\.\.|attention required! ?\| ?cloudflare|checking your browser"
                     r"|ddos protection by",
}  # fmt: skip
DEAD_RE = {k: re.compile(v, re.I) for k, v in DEAD_KINDS.items()}
# Short texts only: a long text is an article about errors, not an error page (a 404 page with a site's menus and
# sidebar still stays well under the first).
DEAD_BY_TITLE_MAX_WORDS = 800
DEAD_BY_HEADING_MAX_WORDS = 300
STOPWORDS = {
    "en": {"the", "and", "of", "to", "in", "is", "for", "with", "that", "on"},
    "de": {"und", "der", "die", "das", "ist", "nicht", "mit", "für", "auf", "ein"},
    "fr": {"le", "la", "les", "et", "des", "est", "pour", "dans", "une", "avec"},
    "es": {"el", "la", "los", "las", "y", "es", "para", "con", "una", "por"},
    "it": {"il", "di", "che", "è", "per", "una", "con", "non", "della", "sono"},
    "pl": {"i", "w", "na", "się", "jest", "nie", "do", "z", "że", "to"},
    "pt": {"o", "a", "os", "de", "e", "é", "para", "com", "não", "uma"},
}


def detect_language(text: str) -> str:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 40:
        return "unknown"
    count = Counter()
    for c in letters:
        o = ord(c)
        if 0x0400 <= o <= 0x04FF:
            count["cyr"] += 1
        elif 0x3040 <= o <= 0x30FF:
            count["kana"] += 1
        elif 0x4E00 <= o <= 0x9FFF:
            count["han"] += 1
        elif 0xAC00 <= o <= 0xD7AF:
            count["ko"] += 1
        elif o < 0x250:
            count["lat"] += 1
    script, n = count.most_common(1)[0]
    if script == "cyr":
        lowered = text.lower()
        return "uk" if sum(lowered.count(c) for c in "іїєґ") > n * 0.01 else "ru"
    if script == "kana" or (script == "han" and count["kana"] > count["han"] * 0.1):
        return "ja"
    if script == "han":
        return "zh"
    if script == "ko":
        return "ko"
    words = Counter(re.findall(r"[a-zà-ÿąćęłńóśźż]+", text.lower()))
    scores = {lang: sum(words[w] for w in sw) for lang, sw in STOPWORDS.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "unknown"


def visible_text(html: str) -> tuple[str, str]:
    tree = LexborHTMLParser(html)
    for node in tree.css("script, style, noscript"):
        node.decompose()
    title = tree.css_first("title")
    body = tree.body
    return (title.text(strip=True) if title else ""), (body.text(separator=" ", strip=True) if body else "")


def dead_page(html: str) -> str | None:
    """Why an archived page is not a page (an error page saved with status 200: not found, a server or database
    error, access denied, a suspended account, a bot challenge; or a parking page), else None.

    Careful on purpose, as the page is deleted: the title or the main heading must say so, and the text must be
    short (an article about 404 errors is a page)."""
    tree = LexborHTMLParser(html)
    for node in tree.css("script, style, noscript"):
        node.decompose()
    title_node, heading_node = tree.css_first("title"), tree.css_first("h1") or tree.css_first("h2")
    title = title_node.text(strip=True) if title_node else ""
    heading = heading_node.text(strip=True) if heading_node else ""
    text = tree.body.text(separator=" ", strip=True) if tree.body else ""
    words = len(text.split())
    for kind, rx in DEAD_RE.items():
        if (rx.search(title) and words <= DEAD_BY_TITLE_MAX_WORDS) or (
            rx.search(heading) and words <= DEAD_BY_HEADING_MAX_WORDS
        ):
            return kind
    if PARKED_RE.search(f"{title} {text}"[:20000]) and len(text) < 3000:
        return "parking page"
    return None


def classify_html(html: str) -> dict:
    title, text = visible_text(html)
    sample = f"{title} {text}"[:20000]
    spam = sorted(k for k, rx in SPAM_RE.items() if len(rx.findall(sample)) >= 3)
    return {
        "title": title[:200],
        "text_len": len(text),
        "lang": detect_language(sample),
        "parked": bool(PARKED_RE.search(sample)) and len(text) < 3000,
        "retired": bool(RETIRED_RE.search(sample)) and len(text) < 3000,
        "spam": spam,
    }
