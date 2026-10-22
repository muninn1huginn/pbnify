"""What the competitors' texts have in common: the terms a page on the topic is expected to use, and how often.

For each 1–5-word term (counted by stems, so word forms are one term):

- WDF (within-document frequency, Harman 1992; the SEO "WDF*IDF"): log2(count + 1) / log2(words + 1), so one
  long competitor cannot dominate and a term's weight grows slower than its count;
- IDF against a background, not against the competitors themselves: IDF over the competitors only gives the
  terms every competitor uses (the topic's core) a weight of zero. The background is the other pages fetched for
  other keywords and sites in the same language; with too few of them, IDF is left out (1.0) rather than guessed;
- coverage: the share of competitors that use the term, which decides MUST / SHOULD / LSI;
- the recommended range: the 25th–75th percentile of the term's rate among the competitors that use it, scaled to
  the page's target length, so a 1500-word page and a 600-word page get different numbers for the same term.

A shorter term that almost only occurs inside a longer one ("online" inside "online casino") is folded into it,
and the page's own keywords are left out (they have their own checks). Terms of 1–5 words are kept with a quota
per length and listed longest first: the long phrases (3–5 words) lead, the short ones and single words follow,
so the brief Claude gets (its first BRIEF_TERMS) is mostly phrases.
"""

import math
from statistics import median

from .text import Tokens, counts, phrase_key

MIN_WORDS = 120  # a page shorter than this (a consent wall, a listing) is not a text to learn from
MAX_N = 5
# How many terms of each length are kept, longest first: phrases are what a text is built of, and single words
# (always more frequent) would otherwise crowd them out.
QUOTA = {5: 10, 4: 15, 3: 20, 2: 20, 1: 10}
MUST, SHOULD = 0.6, 0.35
NGRAM_BONUS = {1: 1.0, 2: 1.2, 3: 1.3, 4: 1.4, 5: 1.5}
MIN_BACKGROUND = 25
BRIEF_TERMS = 40  # terms listed in the content brief (and checked by the SEO QA)


def percentile(values: list[float], p: float) -> float:
    values = sorted(values)
    if not values:
        return 0.0
    k = (len(values) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def background_df(texts: list[str], lang: str, keys: set[str]) -> tuple[int, dict[str, int]]:
    """How many background documents contain each candidate key."""
    df = dict.fromkeys(keys, 0)
    for text in texts:
        found, _ = counts(Tokens(text, lang), MAX_N)
        for key in keys & found.keys():
            df[key] += 1
    return len(texts), df


def analyze(docs: list[dict], lang: str, *, keywords=(), background: list[str] | None = None) -> dict:
    """docs: [{url, text}] of the selected competitors. → {"terms": [...], "competitors": n, "median_words": n}.

    Each term: key, term, n (words), df, coverage, weight, avg (mean count where used), rate (per 1000 words:
    [p25, p75]) and importance (must | should | lsi)."""
    parsed, urls = [], []
    for d in docs:
        tokens = Tokens(d.get("text") or "", lang)
        if len(tokens) >= MIN_WORDS:
            found, forms = counts(tokens, MAX_N)
            parsed.append((len(tokens), found, forms))
            urls.append(d.get("url", ""))
    n_docs = len(parsed)
    if not n_docs:
        return {"terms": [], "competitors": 0, "median_words": 0, "docs": []}

    df, total, forms = {}, {}, {}
    for _, found, doc_forms in parsed:
        for key, c in found.items():
            df[key] = df.get(key, 0) + 1
            total[key] = total.get(key, 0) + c
            forms.setdefault(key, {})
            for surface, k in doc_forms[key].items():
                forms[key][surface] = forms[key].get(surface, 0) + k
    min_df = 1 if n_docs < 3 else max(2, math.ceil(n_docs * 0.2))
    own = {phrase_key(k, lang) for k in keywords}
    candidates = {k for k, v in df.items() if v >= min_df and total[k] >= 2 and k not in own}

    bg_n, bg = background_df(background or [], lang, candidates) if background else (0, {})

    def idf(key: str) -> float:
        if bg_n < MIN_BACKGROUND:
            return 1.0
        return math.log((bg_n + 1) / (bg.get(key, 0) + 1)) + 1

    terms = []
    for key in candidates:
        wdf = [math.log2(found.get(key, 0) + 1) / math.log2(words + 1) for words, found, _ in parsed]
        rates = [found[key] / words * 1000 for words, found, _ in parsed if key in found]
        tfidf_value = sum(found.get(key, 0) / words for words, found, _ in parsed) / n_docs * idf(key)
        n = len(key.split())
        terms.append(
            {
                "key": key,
                "term": max(forms[key].items(), key=lambda kv: kv[1])[0],
                "n": n,
                "df": df[key],
                "coverage": round(df[key] / n_docs, 3),
                "weight": round(sum(wdf) / n_docs * idf(key) * NGRAM_BONUS.get(n, 1.3) * 1000, 2),
                "avg": round(total[key] / df[key], 1),
                "rate": [round(percentile(rates, 0.25), 3), round(percentile(rates, 0.75), 3)],
                "rate_median": round(median(rates), 3),
                "tfidf": round(tfidf_value, 4),
                "counts": [found.get(key, 0) for _, found, _ in parsed],
                "importance": "lsi",
            }
        )
    terms = fold(terms, total)
    terms.sort(key=lambda t: (-t["weight"], t["key"]))
    kept = []
    for n in sorted(QUOTA, reverse=True):
        kept += [t for t in terms if t["n"] == n][: QUOTA[n]]
    terms = kept
    for i, t in enumerate(terms):
        t["percentile"] = round(100 * (1 - i / len(terms)))
    for t in terms:
        if n_docs >= 3 and t["coverage"] >= MUST:
            t["importance"] = "must"
        elif t["coverage"] >= SHOULD:
            t["importance"] = "should"
    return {
        "terms": terms,
        "competitors": n_docs,
        "median_words": int(median(words for words, _, _ in parsed)),
        "background": bg_n,
        "docs": urls,
    }


def fold(terms: list[dict], total: dict[str, int]) -> list[dict]:
    """Drop a term that occurs mostly (80%+) inside one longer term that is kept."""
    keys = {t["key"] for t in terms}
    out = []
    for t in terms:
        longer = [k for k in keys if len(k) > len(t["key"]) and f" {t['key']} " in f" {k} "]
        if any(total[k] >= 0.8 * total[t["key"]] for k in longer):
            continue
        out.append(t)
    return out


def target_range(term: dict, target_words: int) -> tuple[int, int]:
    """The term's recommended count for a text of target_words."""
    low = term["rate"][0] * target_words / 1000
    high = term["rate"][1] * target_words / 1000
    lo = max(1, math.floor(low)) if term["importance"] != "lsi" else max(0, math.floor(low))
    return lo, max(lo, math.ceil(high), 1)


def typical(term: dict, target_words: int) -> int:
    """How many times a text of target_words would use the term, by the competitors' median rate."""
    lo, hi = target_range(term, target_words)
    return min(hi, max(lo, round(term.get("rate_median", term["rate"][0]) * target_words / 1000)))


def planned_range(count: int) -> tuple[int, int]:
    """The operator's planned count, give or take a quarter; 0 means the term is to be avoided."""
    return (0, 0) if not count else (max(1, math.floor(count * 0.75)), max(count, math.ceil(count * 1.25)))


def brief_terms(terms: list[dict], excluded, plan: dict) -> list[dict]:
    """The terms the content brief asks for: not excluded, LSI only when planned. The SEO QA checks these."""
    excluded = set(excluded or [])
    rows = [t for t in terms if t["key"] not in excluded and (t["importance"] != "lsi" or plan.get(t["key"]))]
    return rows[:BRIEF_TERMS]


def status(count: int, lo: int, hi: int) -> str:
    if hi == 0:
        return "in_range" if count == 0 else "too_many"
    if count == 0:
        return "missing"
    if count < lo:
        return "too_few"
    if count > hi:
        return "too_many"
    return "in_range"


def mentions(terms: list[dict], text: str, lang: str, target_words: int, plan: dict | None = None) -> list[dict]:
    """Each term with its range and typical count for the target length, its count in our text (or, before
    there is a text, the operator's planned count) and the status. With a text, a planned count is the range."""
    tokens = Tokens(text, lang)
    out = []
    for t in terms:
        planned = text and plan and t["key"] in plan
        lo, hi = planned_range(plan[t["key"]]) if planned else target_range(t, target_words)
        c = tokens.count(t["key"]) if text else (plan or {}).get(t["key"], 0)
        row = {"range": [lo, hi], "typical": typical(t, target_words), "count": c, "status": status(c, lo, hi)}
        out.append({**t, **row})
    return out


def structure_targets(stats: list[dict], words: list[int]) -> dict:
    """What a page on the topic is built of: the competitors' median and middle 50% of each count, and on how
    many of them tables, lists and an FAQ (3+ question headings) appear."""
    out = {"pages": len(stats)}
    if not stats:
        return out
    for name, values in [("words", words), *[(k, [s.get(k, 0) for s in stats]) for k in
                                             ("h2", "h3", "paragraphs", "images", "lists", "tables")]]:  # fmt: skip
        out[name] = {
            "median": round(median(values)),
            "range": [round(percentile(values, 0.25)), round(percentile(values, 0.75))],
        }
    out["tables_on"] = sum(1 for s in stats if s.get("tables"))
    out["lists_on"] = sum(1 for s in stats if s.get("lists"))
    faq = [s.get("questions", 0) for s in stats if s.get("questions", 0) >= 3]
    out["faq_on"], out["faq_questions"] = len(faq), round(median(faq)) if faq else 0
    return out


def coverage_score(rows: list[dict]) -> int:
    """0–100: weighted share of the terms used in range (MUST counts double, too many counts as 60%)."""
    total = got = 0.0
    for r in rows:
        w = r["weight"] * (2 if r["importance"] == "must" else 1)
        total += w
        if r["status"] == "in_range":
            got += w
        elif r["status"] == "too_few":
            got += w * r["count"] / max(r["range"][0], 1)
        elif r["status"] == "too_many":
            got += w * 0.6
    return round(100 * got / total) if total else 100
