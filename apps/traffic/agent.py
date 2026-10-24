"""The traffic agent: counts a node's sites' visitors and bots from Caddy's JSON access logs (docs/TRAFFIC.md).

Runs on the node, standard library only: the platform sends this file on stdin with its request appended
(`python3 -I -`, see run_remote), so the node needs no install and always runs the platform's own version. The
same module is imported by the platform (the sketch, the request and reply formats) and run in-process by the
local deployer and the tests.

Per site it reads the log from the platform's cursor, including rotated files (plain or gzipped), and replies
per UTC hour: requests, page views, bytes, status classes, bots by name, a HyperLogLog sketch of the visitors
(a salted hash of address and User-Agent: no address leaves the node), the top pages, referrers and 404s, and
the last time Googlebot came. Nothing is kept on the node; the cursor goes back with the counts.
"""

from __future__ import annotations  # the node's Python may be older than the platform's (Debian 11: 3.9)

import base64
import glob
import gzip
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter

VERSION = 1
HLL_P = 10  # 1024 registers, ~3 % standard error
HLL_M = 1 << HLL_P
HEAD_BYTES = 65536
CHUNK = 1 << 20

STATUS_CLASSES = ("2xx", "3xx", "404", "4xx", "5xx")
OTHER_BOTS = "other"
# Clients that say what they are without being in the registry: counted as bots, not people
GENERIC_BOT_RE = re.compile(
    r"(?i)bot\b|bot/|crawl|spider|slurp|scrap|curl/|wget/|python|httpclient|http-client|java/|go-http|okhttp|"
    r"headless|phantomjs|libwww|axios/|node-fetch|monitor|uptime|preview|fetcher|feed"
)
PAGE_EXT_RE = re.compile(r"\.(?:html?|php|aspx?)$", re.I)
LOOPBACK = ("127.", "::1", "::ffff:127.")


# --- HyperLogLog -----------------------------------------------------------------------------------------
def hll_new() -> bytearray:
    return bytearray(HLL_M)


def hll_add(registers: bytearray, key: bytes) -> None:
    h = int.from_bytes(hashlib.blake2b(key, digest_size=8).digest(), "big")
    index = h >> (64 - HLL_P)
    rest = (h << HLL_P) & ((1 << 64) - 1)
    rank = 64 - HLL_P + 1 if rest == 0 else (64 - rest.bit_length()) + 1
    if rank > registers[index]:
        registers[index] = rank


def hll_merge(into: bytearray, other: bytes) -> None:
    for i, r in enumerate(other):
        if r > into[i]:
            into[i] = r


def hll_count(registers: bytes) -> int:
    alpha = 0.7213 / (1 + 1.079 / HLL_M)
    estimate = alpha * HLL_M * HLL_M / sum(2.0**-r for r in registers)
    zeros = registers.count(0)
    if estimate <= 2.5 * HLL_M and zeros:
        estimate = HLL_M * math.log(HLL_M / zeros)  # linear counting: exact-ish for small sets
    return round(estimate)


def hll_encode(registers: bytes) -> str:
    return base64.b64encode(bytes(registers)).decode()


def hll_decode(text: str) -> bytearray:
    data = bytearray(base64.b64decode(text))
    if len(data) != HLL_M:
        raise ValueError("not a sketch of this size")
    return data


# --- the log files -----------------------------------------------------------------------------------------
def _open(path: str):
    return gzip.open(path, "rb") if path.endswith(".gz") else open(path, "rb")


def log_files(log: str) -> list[str]:
    """The site's log files, oldest first: rotated ones (Caddy names them <stem>-<time>.log, gzipped in the
    background, so for a while one rotation may be there twice: the plain one is complete), then the live one."""
    stem = log[:-4] if log.endswith(".log") else log
    rotated: dict[str, str] = {}
    for path in glob.glob(glob.escape(stem) + "-*.log*"):
        if not (path.endswith(".log") or path.endswith(".log.gz")):
            continue
        key = path[: -len(".gz")] if path.endswith(".gz") else path
        if key not in rotated or not path.endswith(".gz"):
            rotated[key] = path
    files = [rotated[k] for k in sorted(rotated)]  # the time in the name sorts as the time
    return files + ([log] if os.path.exists(log) else [])


def head_of(path: str) -> str:
    """A fingerprint of the file's first line ("" while it has none): how a file is found again after rotation."""
    with _open(path) as f:
        line = f.readline(HEAD_BYTES)
    return hashlib.sha256(line).hexdigest()[:24] if line.endswith(b"\n") else ""


def read_from(path: str, offset: int, budget: int) -> tuple[bytes, int, bool]:
    """Whole lines from `offset`, at most `budget` bytes: (data, offset after it, whether the file ended)."""
    with _open(path) as f:
        if path.endswith(".gz"):
            skip = offset
            while skip > 0:  # a gzip stream has no seek: read past it
                got = f.read(min(CHUNK, skip))
                if not got:
                    break
                skip -= len(got)
        else:
            f.seek(offset)
        data = f.read(budget + 1)
    ended = len(data) <= budget
    data = data[:budget]
    end = data.rfind(b"\n") + 1
    return data[:end], offset + end, ended and end == len(data)


def read_site(log: str, cursor: dict, budget: int) -> tuple[list[bytes], dict, float | None]:
    """New log data since the cursor: (chunks, new cursor, min_ts). min_ts is set when the cursor's file was not
    found: lines up to cursor["ts"] are skipped then (already counted), and the caller tells a gap from the
    oldest line read."""
    files = log_files(log)
    if not files:
        return [], dict(cursor), None
    heads = [head_of(p) for p in files]
    start, offset, min_ts = 0, 0, None
    if cursor.get("head") and cursor["head"] in heads:
        start, offset = heads.index(cursor["head"]), int(cursor.get("offset", 0))
    elif cursor.get("ts"):
        min_ts = float(cursor["ts"])  # its file is gone: read everything, skip what was counted
    chunks, left = [], budget
    new = dict(cursor)
    for i in range(start, len(files)):
        if not heads[i]:  # an empty live file: nothing yet
            break
        data, end, ended = read_from(files[i], offset if i == start else 0, left)
        chunks.append(data)
        left -= len(data)
        new.update(head=heads[i], offset=end)
        if not ended or left <= 0:
            break
    return chunks, new, min_ts


# --- counting ----------------------------------------------------------------------------------------------
def status_class(code: int) -> str:
    if code == 404:
        return "404"
    return f"{code // 100}xx" if 200 <= code < 600 else "5xx"


def is_page(path: str) -> bool:
    last = path.rsplit("/", 1)[-1]
    return not last or "." not in last or bool(PAGE_EXT_RE.search(last))


def client_of(req: dict) -> str:
    ip = req.get("client_ip") or req.get("remote_ip") or ""
    if ip.startswith(LOOPBACK):  # behind a Cloudflare Tunnel: cloudflared on the node is the peer
        forwarded = (req.get("headers") or {}).get("Cf-Connecting-Ip") or [""]
        ip = forwarded[0] or ip
    return ip


def referrer_host(referer: str, site: str) -> str:
    m = re.match(r"(?i)^[a-z][a-z0-9+.-]*://([^/:?#]+)", referer or "")
    if not m:
        return ""
    host = m.group(1).lower()
    if host in (site, f"www.{site}"):
        return ""
    return host[4:] if host.startswith("www.") else host


class Hour:
    def __init__(self):
        self.requests = self.pageviews = self.bytes = 0
        self.status = Counter()
        self.bots = Counter()
        self.pages, self.referrers, self.not_found = Counter(), Counter(), Counter()
        self.sketch = hll_new()
        self.googlebot_last = 0.0

    def out(self, top: int) -> dict:
        return {
            "requests": self.requests, "pageviews": self.pageviews, "bytes": self.bytes,
            "status": dict(self.status), "bots": dict(self.bots),
            "visitors_hll": hll_encode(self.sketch) if any(self.sketch) else "",
            "pages": dict(self.pages.most_common(top)), "referrers": dict(self.referrers.most_common(top)),
            "not_found": dict(self.not_found.most_common(top)), "googlebot_last": self.googlebot_last or None,
        }  # fmt: skip


def classify(ua: str, bots: list) -> str | None:
    if not ua:
        return OTHER_BOTS
    for name, rx in bots:
        if rx.search(ua):
            return name
    return OTHER_BOTS if GENERIC_BOT_RE.search(ua) else None


def count(chunks: list[bytes], site: str, bots: list, salt: bytes, top: int, min_ts: float | None):
    """Per UTC hour (epoch seconds of its start): Hour. Also the oldest line's time and the newest one's."""
    hours: dict[int, Hour] = {}
    oldest = newest = None
    for chunk in chunks:
        for raw in chunk.splitlines():
            try:
                entry = json.loads(raw)
                req = entry["request"]
                ts = float(entry["ts"])
            except (ValueError, KeyError, TypeError):
                continue
            oldest = ts if oldest is None else min(oldest, ts)
            if min_ts is not None and ts <= min_ts:
                continue
            newest = ts if newest is None else max(newest, ts)
            h = hours.setdefault(int(ts // 3600) * 3600, Hour())
            code = int(entry.get("status") or 0)
            path = (req.get("uri") or "/").split("?", 1)[0].split("#", 1)[0] or "/"
            headers = req.get("headers") or {}
            ua = (headers.get("User-Agent") or [""])[0]
            h.requests += 1
            h.bytes += int(entry.get("size") or 0)
            h.status[status_class(code)] += 1
            if code == 404:
                h.not_found[path] += 1
            bot = classify(ua, bots)
            if bot:
                h.bots[bot] += 1
                if bot == "googlebot":
                    h.googlebot_last = max(h.googlebot_last, ts)
                continue
            if req.get("method") == "GET" and code in (200, 304) and is_page(path):
                h.pageviews += 1
                h.pages[path] += 1
                hll_add(h.sketch, salt + client_of(req).encode() + b"\0" + ua.encode())
                ref = referrer_host((headers.get("Referer") or [""])[0], site)
                if ref:
                    h.referrers[ref] += 1
    return hours, oldest, newest


def run(request: dict) -> dict:
    bots = [(name, re.compile(rx)) for name, rx in request.get("bots", [])]
    salt = str(request.get("salt", "")).encode()
    top = int(request.get("top", 50))
    budget = int(request.get("budget", 20 * 1024 * 1024))
    out = {"version": VERSION, "sites": {}}
    for site, spec in request.get("sites", {}).items():
        cursor = spec.get("cursor") or {}
        try:
            chunks, new, min_ts = read_site(spec["log"], cursor, budget)
            hours, oldest, newest = count(chunks, site, bots, salt, top, min_ts)
        except OSError as exc:  # no such directory, no permission: told per site, the others go on
            out["sites"][site] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        if newest is not None:
            new["ts"] = max(newest, float(cursor.get("ts") or 0))
        gap = min_ts is not None and oldest is not None and oldest > min_ts
        out["sites"][site] = {"cursor": new, "gap": gap, "hours": {str(k): h.out(top) for k, h in hours.items()}}
    return out


def main(encoded: str) -> None:
    request = json.loads(base64.b64decode(encoded))
    json.dump(run(request), sys.stdout, separators=(",", ":"))


def remote_script(request: dict) -> str:
    """This file with the request appended: what `python3 -I -` gets on stdin."""
    with open(__file__, encoding="utf-8") as f:
        source = f.read()
    encoded = base64.b64encode(json.dumps(request).encode()).decode()
    return f"{source}\n\nmain({encoded!r})\n"
