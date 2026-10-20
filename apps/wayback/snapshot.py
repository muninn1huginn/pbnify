"""Choose the snapshot date: the newest homepage capture from the original owner's era.

Signals of a drop / ownership change: parking or "for sale" pages, spam topics, a change of the
dominant language, an empty homepage. The operator can always override the date manually.
"""

from collections import Counter, defaultdict

import httpx

from .cdx import Capture, archive_get, raw_url
from .classify import classify_html
from .ids import file_id_for, is_html_path
from .scope import Scope

MAX_HOMEPAGE_SAMPLES = 8
MIN_TEXT_LEN = 200


def cdx_stats(captures: list[Capture], scope: Scope | None = None) -> dict:
    years = Counter(c.timestamp[:4] for c in captures)
    mimes = Counter(c.mimetype.split(";")[0] for c in captures)
    urls = {(scope.file_id(c.original) if scope else file_id_for(c.original)) for c in captures}
    return {
        "captures": len(captures),
        "unique_urls": len(urls),
        "html_captures": sum(1 for c in captures if c.mimetype.startswith("text/html")),
        "first": min((c.timestamp for c in captures), default=""),
        "last": max((c.timestamp for c in captures), default=""),
        "by_year": dict(sorted(years.items())),
        "top_mimetypes": dict(mimes.most_common(8)),
    }


def homepage_samples(captures: list[Capture], limit: int = MAX_HOMEPAGE_SAMPLES) -> list[Capture]:
    """Newest homepage capture per year, newest years first."""
    per_year: dict[str, Capture] = {}
    for c in captures:
        if file_id_for(c.original) == "" and is_html_path("", c.mimetype):
            year = c.timestamp[:4]
            if year not in per_year or c.timestamp > per_year[year].timestamp:
                per_year[year] = c
    return [per_year[y] for y in sorted(per_year, reverse=True)][:limit]


def rejection_reasons(info: dict, baseline: str | None = None) -> list[str]:
    reasons = []
    if info.get("error"):
        reasons.append(info["error"])
    if info.get("parked"):
        reasons.append("parking / domain for sale")
    if info.get("spam"):
        reasons.append("spam: " + ", ".join(info["spam"]))
    if not info.get("error") and info.get("text_len", 0) < MIN_TEXT_LEN:
        reasons.append("nearly empty page")
    if baseline and not reasons and info.get("lang") != baseline:
        reasons.append(f"language {info.get('lang')} ≠ baseline {baseline}")
    return reasons


def choose(samples: list[tuple[Capture, dict]], year_weights: Counter) -> tuple[str | None, list[dict], str | None]:
    """Pure decision over classified samples (newest first) -> (chosen timestamp, report, baseline language)."""
    good = [(cap, info) for cap, info in samples if not rejection_reasons(info)]
    baseline = None
    if good:
        lang_weight = defaultdict(int)
        for cap, info in good:
            lang_weight[info["lang"]] += year_weights.get(cap.timestamp[:4], 1)
        baseline = max(lang_weight, key=lang_weight.get)
    report = [
        {"timestamp": cap.timestamp, **{k: v for k, v in info.items() if k != "error"},
         "rejected": rejection_reasons(info, baseline)}
        for cap, info in samples
    ]  # fmt: skip
    chosen = next((row["timestamp"] for row in report if not row["rejected"]), None)
    return chosen, report, baseline


async def _classify(client, cap: Capture) -> dict:
    resp = await archive_get(client, raw_url(cap.timestamp, cap.original))
    return classify_html(resp.text) if resp.status_code == 200 else {"error": f"HTTP {resp.status_code}"}


async def select_snapshot(client: httpx.AsyncClient, captures: list[Capture]) -> tuple[str | None, str, dict]:
    """-> (last good homepage timestamp, cutoff timestamp or '' if the site never changed, report)."""
    samples = [(cap, await _classify(client, cap)) for cap in homepage_samples(captures)]
    weights = Counter(c.timestamp[:4] for c in captures)
    chosen, report, baseline = choose(samples, weights)
    if not chosen:
        return None, "", {"chosen": None, "samples": report}
    # First content-based rejection newer than the chosen sample = the drop happened before it.
    newer_bad = [r["timestamp"] for r in report
                 if r["timestamp"] > chosen and r["rejected"] and "HTTP" not in " ".join(r["rejected"])]  # fmt: skip
    cutoff = min(newer_bad) if newer_bad else ""
    bisect_log = []
    if cutoff:
        homepage = sorted(
            (c for c in captures if file_id_for(c.original) == "" and chosen < c.timestamp < cutoff),
            key=lambda c: c.timestamp,
        )
        lo, hi = 0, len(homepage)
        while lo < hi:  # invariant: everything before lo is good, everything from hi on is bad
            mid = (lo + hi) // 2
            reasons = rejection_reasons(await _classify(client, homepage[mid]), baseline)
            bisect_log.append({"timestamp": homepage[mid].timestamp, "rejected": reasons})
            if reasons:
                hi = mid
            else:
                lo = mid + 1
        if lo > 0:
            chosen = homepage[lo - 1].timestamp
        if hi < len(homepage):
            cutoff = homepage[hi].timestamp
    return chosen, cutoff, {"chosen": chosen, "cutoff": cutoff, "baseline_lang": baseline,
                            "samples": report, "bisect": bisect_log}  # fmt: skip


def composite_file_list(
    captures: list[Capture], cutoff: str, max_files: int, scope: Scope | None = None
) -> list[Capture]:
    """For each file id, the newest capture strictly before `cutoff` (wmd-straw's composite snapshot).

    Files that only exist after the cutoff belong to a later era of the domain and are skipped.
    An empty cutoff means the site never changed hands: newest capture of everything.
    HTML first, then CSS/JS, then everything else, so the cap drops images before pages.
    The scope (if given) applies subdomain prefixes, URL filters and the lower date bound.
    """
    best: dict[str, Capture] = {}
    for c in captures:
        if cutoff and c.timestamp >= cutoff:
            continue
        if scope is not None and not (scope.in_date_range(c.timestamp) and scope.wanted(c.original)):
            continue
        fid = scope.file_id(c.original) if scope else file_id_for(c.original)
        if fid not in best or c.timestamp > best[fid].timestamp:
            best[fid] = c

    def rank(item):
        fid, cap = item
        mime = cap.mimetype
        if mime.startswith("text/html"):
            group = 0
        elif "css" in mime or "javascript" in mime:
            group = 1
        else:
            group = 2
        return (group, fid.count("/"), fid)

    return [cap for _, cap in sorted(best.items(), key=rank)][:max_files]
