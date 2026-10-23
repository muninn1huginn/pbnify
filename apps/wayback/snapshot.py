"""Choose the snapshot date: the newest homepage capture from the original owner's era.

Signals of a drop / ownership change: parking or "for sale" pages, spam topics, a change of the
dominant language, an empty homepage. The operator can always override the date manually.
"""

import re
from collections import Counter, defaultdict

from apps.infra.egress import AsyncPool

from .cdx import Capture, archive_get, raw_url
from .classify import classify_html
from .content import PAGE, SCRIPT, STYLE, kind_of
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
    if info.get("retired"):
        reasons.append("site retired / moved notice")
    if info.get("spam"):
        reasons.append("spam: " + ", ".join(info["spam"]))
    if not info.get("error") and info.get("text_len", 0) < MIN_TEXT_LEN:
        reasons.append("nearly empty page")
    if baseline and not reasons and info.get("lang") != baseline:
        reasons.append(f"language {info.get('lang')} ≠ baseline {baseline}")
    return reasons


ERA_GAP_YEARS = 2  # no homepage capture for longer than this = the domain changed hands


GENERIC_TITLE_WORDS = {
    "home", "homepage", "welcome", "page", "the", "and", "for", "official", "site", "website", "web",
    "www", "com", "gov", "org", "net", "index",
}  # fmt: skip


def title_tokens(title: str) -> set[str]:
    words = re.findall(r"[^\W_]{3,}", (title or "").lower())
    return {w for w in words if w not in GENERIC_TITLE_WORDS}


def same_site_identity(a: dict, b: dict, threshold: float = 0.5) -> bool:
    """Do two homepage samples look like the same site? (title token overlap)"""
    ta, tb = title_tokens(a.get("title", "")), title_tokens(b.get("title", ""))
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= threshold


def split_eras(samples: list[tuple[Capture, dict]]) -> list[list[tuple[Capture, dict]]]:
    """Newest-first samples -> eras (newest first).

    A new era starts where the homepage was not captured for more than ERA_GAP_YEARS *and* the site's
    identity (title) differs across the gap. Rarely archived sites keep their title, so they stay one era.
    """
    eras: list[list[tuple[Capture, dict]]] = []
    for cap, info in samples:
        if eras:
            prev_cap, prev_info = eras[-1][-1]
            gap = int(prev_cap.timestamp[:4]) - int(cap.timestamp[:4]) > ERA_GAP_YEARS
            if gap and not same_site_identity(prev_info, info):
                eras.append([])
        else:
            eras.append([])
        eras[-1].append((cap, info))
    return eras


def choose(
    samples: list[tuple[Capture, dict]], year_weights: Counter
) -> tuple[str | None, list[dict], str | None, str]:
    """Pure decision over classified samples (newest first).

    -> (chosen timestamp, report, baseline language, era cutoff).
    The site's main era is the one with the most captures; a later era after a long gap (e.g. the
    domain now serving someone else's content) is cut off even if it looks clean.
    """
    good = [(cap, info) for cap, info in samples if not rejection_reasons(info)]
    baseline = None
    if good:
        lang_weight = defaultdict(int)
        for cap, info in good:
            lang_weight[info["lang"]] += year_weights.get(cap.timestamp[:4], 1)
        baseline = max(lang_weight, key=lang_weight.get)

    eras = split_eras(samples)

    def era_weight(era):
        years = range(int(era[-1][0].timestamp[:4]), int(era[0][0].timestamp[:4]) + 1)
        return sum(year_weights.get(str(y), 0) for y in years)

    candidates = [i for i, era in enumerate(eras) if any(not rejection_reasons(info, baseline) for _, info in era)]
    main = max(candidates, key=lambda i: era_weight(eras[i])) if candidates else None
    era_of = {cap.timestamp: i for i, era in enumerate(eras) for cap, _ in era}
    report = []
    for cap, info in samples:
        reasons = rejection_reasons(info, baseline)
        if main is not None and era_of[cap.timestamp] < main and not reasons:
            reasons = [f"later era after a >{ERA_GAP_YEARS}-year gap (domain changed hands)"]
        report.append({"timestamp": cap.timestamp, **{k: v for k, v in info.items() if k != "error"},
                       "rejected": reasons})  # fmt: skip
    if main is None:
        return None, report, baseline, ""
    chosen = next(cap.timestamp for cap, info in eras[main] if not rejection_reasons(info, baseline))
    # Nothing after the main era's last year is trusted: neither the later era (whose first captures
    # may predate the sampled one) nor stray captures inside the gap. Cut at Jan 1st of the next year,
    # so the drop-date bisection below only refines inside the main era's final year.
    era_cutoff = f"{int(eras[main][0][0].timestamp[:4]) + 1}0101000000" if main > 0 else ""
    return chosen, report, baseline, era_cutoff


def older_era_floor(report: list[dict], chosen: str) -> str:
    """The newest rejected homepage sample older than the chosen one, or ''.

    Captures up to it belong to an earlier era of the domain (parking, spam, another owner): a file
    missing from the chosen era must not be filled in from there.
    """
    older_bad = [r["timestamp"] for r in report
                 if r["timestamp"] < chosen and r["rejected"] and "HTTP" not in " ".join(r["rejected"])]  # fmt: skip
    return max(older_bad, default="")


async def _classify(client, cap: Capture) -> dict:
    resp = await archive_get(client, raw_url(cap.timestamp, cap.original))
    return classify_html(resp.text) if resp.status_code == 200 else {"error": f"HTTP {resp.status_code}"}


async def select_snapshot(client: AsyncPool, captures: list[Capture]) -> tuple[str | None, str, dict]:
    """-> (last good homepage timestamp, cutoff timestamp or '' if the site never changed, report)."""
    samples = [(cap, await _classify(client, cap)) for cap in homepage_samples(captures)]
    weights = Counter(c.timestamp[:4] for c in captures)
    chosen, report, baseline, era_cutoff = choose(samples, weights)
    if not chosen:
        return None, "", {"chosen": None, "samples": report}
    # First content-based rejection newer than the chosen sample = the drop happened before it.
    newer_bad = [r["timestamp"] for r in report
                 if r["timestamp"] > chosen and r["rejected"] and "HTTP" not in " ".join(r["rejected"])]  # fmt: skip
    if era_cutoff:
        newer_bad.append(era_cutoff)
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
    return chosen, cutoff, {"chosen": chosen, "cutoff": cutoff, "floor": older_era_floor(report, chosen),
                            "baseline_lang": baseline, "samples": report, "bisect": bisect_log}  # fmt: skip


def composite_file_list(
    captures: list[Capture], cutoff: str, max_files: int, scope: Scope | None = None, floor: str = ""
) -> list[Capture]:
    """For each file id, the newest capture strictly before `cutoff` (wmd-straw's composite snapshot).

    Files that only exist after the cutoff belong to a later era of the domain and are skipped, and so
    are captures up to `floor` (an earlier era: parking or spam before the chosen site).
    An empty cutoff means the site never changed hands: newest capture of everything.
    CSS/JS first (few, small, and without them no page renders), then HTML, then everything else,
    so the cap drops images before pages and never drops a stylesheet for a page.
    The scope (if given) applies subdomain prefixes, URL filters and the lower date bound.
    """
    best: dict[str, Capture] = {}
    for c in captures:
        if (cutoff and c.timestamp >= cutoff) or (floor and c.timestamp <= floor):
            continue
        if scope is not None and not (
            scope.in_date_range(c.timestamp)
            and scope.wanted(c.original)
            and scope.content_ok(c.original, c.mimetype, c.size)
        ):
            continue
        fid = scope.file_id(c.original) if scope else file_id_for(c.original)
        if fid not in best or c.timestamp > best[fid].timestamp:
            best[fid] = c

    def rank(item):
        fid, cap = item
        group = {STYLE: 0, SCRIPT: 0, PAGE: 1}.get(kind_of(cap.original, cap.mimetype), 2)
        return (group, fid.count("/"), fid)

    return [cap for _, cap in sorted(best.items(), key=rank)][:max_files]
