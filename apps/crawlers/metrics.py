"""Experiment metrics from Caddy's JSON access logs, measured the same way for every variant.

Each collection reads every experiment site's new log lines at the same moment and summarizes them twice:
all requests, and requests from the experiment's test clients. Latency goes into a fixed histogram, so
samples add up exactly and P50/P95 come from the sum, never from averaging percentiles.

- false blocks: answered 403/410/429/503 although the policy in force does not answer that client so;
- search engines blocked: answered one of those to a search engine's User-Agent (must stay 0);
- repeats: the same client, User-Agent and URL again within REPEAT_WINDOW seconds.

404 and 500 are left out of both: a static site answers them by itself (a missing page, a broken node), so
only statuses that nothing but the policy produces can show a block that should not have happened.

Test traffic is the experiment's test clients (its rules' User-Agents) and, in a controlled experiment, only
from its sources: the requests its variants actually answered.
"""

import json
import math
import re
from datetime import datetime

from .models import BLOCKING
from .policy import SEARCH_ENGINE_RE, AccessPolicy
from .sources import contains

POLICY_ONLY_STATUSES = (403, 410, 429, 503)

REPEAT_WINDOW = 600
BUCKET_BASE_MS, BUCKET_FACTOR, BUCKETS = 0.1, 1.25, 72  # 0.1 ms … ~1 h


def bucket_of(ms: float) -> int:
    if ms <= BUCKET_BASE_MS:
        return 0
    return min(BUCKETS - 1, int(math.log(ms / BUCKET_BASE_MS, BUCKET_FACTOR)) + 1)


def bucket_upper_ms(index: int) -> float:
    return BUCKET_BASE_MS * BUCKET_FACTOR**index


def parse(text: str, since: datetime | None = None) -> list[dict]:
    out = []
    for line in text.splitlines():
        try:
            entry = json.loads(line)
            req = entry["request"]
            ts = float(entry["ts"])
        except (ValueError, KeyError, TypeError):
            continue
        if since is not None and ts < since.timestamp():
            continue
        out.append({
            "ts": ts,
            "ip": req.get("client_ip") or req.get("remote_ip", ""),
            "uri": req.get("uri", ""),
            "ua": ((req.get("headers") or {}).get("User-Agent") or [""])[0],
            "status": int(entry.get("status") or 0),
            "ms": float(entry.get("duration") or 0) * 1000,
        })  # fmt: skip
    return out


def empty() -> dict:
    return {"requests": 0, "statuses": {}, "latency": [0] * BUCKETS, "false_blocks": 0,
            "search_engines_blocked": 0, "repeats": 0}  # fmt: skip


def _add(agg: dict, rec: dict, *, false_block: bool, se_blocked: bool, repeat: bool) -> None:
    agg["requests"] += 1
    code = str(rec["status"])
    agg["statuses"][code] = agg["statuses"].get(code, 0) + 1
    agg["latency"][bucket_of(rec["ms"])] += 1
    agg["false_blocks"] += false_block
    agg["search_engines_blocked"] += se_blocked
    agg["repeats"] += repeat


def summarize(records: list[dict], policy: AccessPolicy, test_regexes: list[str]) -> dict:
    tested = re.compile("(?i)(?:" + "|".join(test_regexes) + ")") if test_regexes else None
    stats = {"all": empty(), "test": empty()}
    last_seen: dict[tuple, float] = {}
    for rec in sorted(records, key=lambda r: r["ts"]):
        blocked = rec["status"] in POLICY_ONLY_STATUSES
        action, _ = policy.classify(rec["ua"], rec["ip"])
        key = (rec["ip"], rec["ua"], rec["uri"])
        repeat = key in last_seen and rec["ts"] - last_seen[key] <= REPEAT_WINDOW
        last_seen[key] = rec["ts"]
        flags = {"false_block": blocked and action not in BLOCKING,
                 "se_blocked": blocked and bool(re.search(SEARCH_ENGINE_RE, rec["ua"])), "repeat": repeat}  # fmt: skip
        _add(stats["all"], rec, **flags)
        if tested and tested.search(rec["ua"]) and (policy.scope is None or contains(policy.scope, rec["ip"])):
            _add(stats["test"], rec, **flags)
    return stats


def merge(parts: list[dict]) -> dict:
    total = empty()
    for p in parts:
        for key in ("requests", "false_blocks", "search_engines_blocked", "repeats"):
            total[key] += p.get(key, 0)
        for code, n in p.get("statuses", {}).items():
            total["statuses"][code] = total["statuses"].get(code, 0) + n
        for i, n in enumerate(p.get("latency", [])):
            total["latency"][i] += n
    return total


def percentile(hist: list[int], q: float) -> float | None:
    n = sum(hist)
    if not n:
        return None
    rank, acc = q * n, 0
    for i, count in enumerate(hist):
        acc += count
        if acc >= rank:
            return round(bucket_upper_ms(i), 2)
    return round(bucket_upper_ms(len(hist) - 1), 2)


def report(agg: dict) -> dict:
    """What the UI shows for one variant: counts, shares and P50/P95 in ms."""
    n = agg["requests"]
    return {
        "requests": n,
        "statuses": dict(sorted(agg["statuses"].items())),
        "p50_ms": percentile(agg["latency"], 0.5),
        "p95_ms": percentile(agg["latency"], 0.95),
        "false_blocks": agg["false_blocks"],
        "search_engines_blocked": agg["search_engines_blocked"],
        "repeats": agg["repeats"],
        "repeat_rate": round(agg["repeats"] / n, 4) if n else None,
    }
