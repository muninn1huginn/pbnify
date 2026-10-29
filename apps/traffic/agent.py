"""The traffic agent: counts a node's sites' visitors and bots from Caddy's JSON access logs (docs/TRAFFIC.md).

Runs on the node, standard library only: the platform sends this file on stdin with its request appended
(`python3 -I -`, see remote_script), so the node needs no install and always runs the platform's own version. The
same module is imported by the platform (the sketch, the formats) and run in-process by the local deployer and
the tests.

Per site it streams the log from the platform's cursor, rotated files included (plain or gzipped), within a byte
budget and a deadline, and replies per UTC hour. Clients fall in three groups: known bots (the registry's names,
"verified" when the address is in the bot's published ranges), estimated people (a browser's User-Agent) and
unknown (everything else: never counted as people). People are counted as a HyperLogLog sketch of a salted hash
of address and User-Agent: no address leaves the node. Nothing is kept on the node; the cursor goes back with
the counts, and the platform stores both in one transaction.
"""

from __future__ import annotations  # the node's Python may be older than the platform's (Debian 11: 3.9)

import base64
import glob
import gzip
import hashlib
import ipaddress
import json
import math
import os
import re
import sys
import time
import zlib
from collections import Counter

VERSION = 2
HLL_P = 10  # 1024 registers, ~3 % standard error
HLL_M = 1 << HLL_P
SPARSE_MAX = 256  # a sketch with fewer set registers travels as (index, rank) pairs
HEAD_BYTES = 65536
LINE_MAX = 65536  # a longer line is skipped, not parsed
PATH_MAX, HOST_MAX = 200, 100  # longer paths and hosts are cut: a key is never a payload
KEYS_MAX = 1000  # distinct keys a counter keeps per site and hour; the rest go under OVERFLOW
OVERFLOW = "(other)"
CHECK_EVERY = 2000  # lines between looks at the clock

OTHER_BOTS = "other"
# A bot not in the registry goes by the name it gives: the token after "compatible;", its "…Bot/…Crawler/…Spider"
# token, or the program at the head of its User-Agent (python-httpx/0.28, curl/8.4); at most this many names
# a collection, the rest under OTHER_BOTS (a scanner making up a name a request cannot grow it without end)
BOT_NAMES_MAX, BOT_NAME_MAX = 100, 40
BOT_TOKEN_RE = re.compile(r"(?i)\b([a-z][\w.-]*?(?:bot|crawler|spider|fetcher|indexer|scraper|agent)|headlesschrome)\b")
COMPATIBLE_RE = re.compile(r"(?i)\bcompatible;\s*([a-z][\w.-]*)")
PROGRAM_RE = re.compile(r"(?i)^([a-z][\w.-]*)/")
# Clients that say they are a program without being in the registry: bots, not people
GENERIC_BOT_RE = re.compile(
    r"(?i)bot\b|bot/|crawl|spider|slurp|scrap|curl/|wget/|python|httpclient|http-client|java/|go-http|okhttp|"
    r"headless|phantomjs|libwww|axios/|node-fetch|monitor|uptime|preview|fetcher|indexer|feed"
)
# What a browser sends: anything else that is not a known bot is "unknown", not a person
BROWSER_RE = re.compile(
    r"^Mozilla/5\.0 \((?:Windows|Macintosh|X11|Linux|iPhone|iPad|iPod|Android|CrOS)[^)]*\)"
    r".*\b(?:Chrome|CriOS|Firefox|FxiOS|Safari|Edg|EdgiOS|OPR|SamsungBrowser)/\d"
)
# Answers only an access policy gives (a gate, a Crawler Access rule): a static site never answers these itself
REFUSED = (403, 410, 429, 503)
PAGE_EXT_RE = re.compile(r"\.(?:html?|php|aspx?)$", re.I)
LOOPBACK = ("127.", "::1", "::ffff:127.")
# A rotated file cut short or not gzip at all (BadGzipFile is an OSError from 3.8; EOFError before)
DAMAGED = (EOFError, zlib.error) + ((gzip.BadGzipFile,) if hasattr(gzip, "BadGzipFile") else ())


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
    """Sparse ("s": index and rank of the set registers) while few are set, dense ("d") after; compressed."""
    nonzero = [(i, r) for i, r in enumerate(registers) if r]
    if len(nonzero) <= SPARSE_MAX:
        raw = b"".join(bytes((i >> 8, i & 255, r)) for i, r in nonzero)
        return "s" + base64.b64encode(zlib.compress(raw, 6)).decode()
    return "d" + base64.b64encode(zlib.compress(bytes(registers), 6)).decode()


def hll_decode(text: str) -> bytearray:
    kind, raw = text[:1], zlib.decompress(base64.b64decode(text[1:]))
    if kind == "d":
        if len(raw) != HLL_M:
            raise ValueError("not a sketch of this size")
        return bytearray(raw)
    if kind != "s" or len(raw) % 3:
        raise ValueError("not a sketch")
    out = hll_new()
    for k in range(0, len(raw), 3):
        out[(raw[k] << 8) | raw[k + 1]] = raw[k + 2]
    return out


# --- bounded counting ----------------------------------------------------------------------------------------
class Bounded(Counter):
    """A counter of at most KEYS_MAX keys (and OVERFLOW): random URLs from a scanner cannot grow it without end."""

    def hit(self, key: str, n: int = 1) -> None:
        if key in self or len(self) < KEYS_MAX:
            self[key] += n
        else:
            self[OVERFLOW] += n


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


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
    try:
        with _open(path) as f:
            line = f.readline(HEAD_BYTES)
    except (FileNotFoundError,) + DAMAGED:  # rotated away meanwhile, or cut short; no permission is an error
        return ""
    return hashlib.sha256(line).hexdigest()[:24] if line.endswith(b"\n") else ""


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:  # rotated away meanwhile
        return 0


def _skip_line(f) -> int | None:
    """Past the end of an over-long line, a chunk at a time: its length, or None if it does not end yet."""
    n = 0
    while True:
        chunk = f.readline(LINE_MAX)
        n += len(chunk)
        if not chunk:
            return None
        if chunk.endswith(b"\n"):
            return n


class SiteLog:
    """One site's new lines, streamed: lines() yields them; afterwards `cursor`, `complete` (everything there was
    is read), `truncated`, `damaged` (a rotated file could not be read and was passed over) and `bytes`."""

    def __init__(self, log: str, cursor: dict, budget: int, deadline: float):
        self.log, self.cursor, self.budget, self.deadline = log, dict(cursor), budget, deadline
        self.complete = self.truncated = self.damaged = False
        self.bytes = 0
        self.min_ts = None  # set when the cursor's file is gone: lines up to the cursor's time were counted
        self.files = log_files(log)
        self.disk = sum(_size(p) for p in self.files)

    def lines(self):
        files = self.files
        if not files:
            self.complete = True
            return
        heads = [head_of(p) for p in files]
        start, offset = 0, 0
        if self.cursor.get("head") and self.cursor["head"] in heads:
            start, offset = heads.index(self.cursor["head"]), int(self.cursor.get("offset") or 0)
        elif self.cursor.get("ts"):
            self.min_ts = float(self.cursor["ts"])
        n = 0
        for i in range(start, len(files)):
            if not heads[i]:
                if files[i] == self.log:  # the live file, empty or its first line still being written
                    self.complete = True
                    return
                self.damaged = True  # an unreadable rotated file: passed over, the period marked incomplete
                continue
            path, pos = files[i], offset if i == start else 0
            if not path.endswith(".gz") and pos > os.path.getsize(path):
                # the file shrank under the cursor (truncated in place): read it again, skip what was counted
                self.truncated, pos = True, 0
                self.min_ts = max(self.min_ts or 0, float(self.cursor.get("ts") or 0)) or None
            self.cursor.update(head=heads[i], offset=pos)
            try:
                with _open(path) as f:
                    skip = pos
                    if path.endswith(".gz"):
                        while skip > 0:  # a gzip stream has no seek: read past it
                            got = f.read(min(1 << 20, skip))
                            if not got:
                                break
                            skip -= len(got)
                    else:
                        f.seek(pos)
                    while True:
                        line = f.readline(LINE_MAX)
                        if not line:
                            break
                        if not line.endswith(b"\n"):
                            if len(line) < LINE_MAX:  # the line is still being written: next time
                                return
                            rest = _skip_line(f)  # too long to be a request: passed over whole
                            if rest is None:
                                return
                            size, line = len(line) + rest, b""
                        else:
                            size = len(line)
                        pos += size
                        self.bytes += size
                        self.cursor["offset"] = pos
                        if line:
                            yield line
                        n += 1
                        if self.bytes >= self.budget:
                            return
                        if n % CHECK_EVERY == 0 and time.monotonic() > self.deadline:
                            return
            except DAMAGED:
                self.damaged = True  # a rotated file cut short: what it had is counted, the period incomplete
        self.complete = True


# --- counting ----------------------------------------------------------------------------------------------
def status_class(code: int) -> str:
    if code == 404:
        return "404"
    return f"{code // 100}xx" if 200 <= code < 600 else "5xx"


def is_page(path: str) -> bool:
    last = path.rsplit("/", 1)[-1]
    return not last or "." not in last or bool(PAGE_EXT_RE.search(last))


def client_of(req: dict, trust_cf: bool) -> str:
    ip = req.get("client_ip") or req.get("remote_ip") or ""
    if trust_cf and ip.startswith(LOOPBACK):
        # behind this server's own Cloudflare Tunnel cloudflared is the peer and passes the visitor on; on any
        # other server the header is the client's own word and is not used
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
    return cut(host[4:] if host.startswith("www.") else host, HOST_MAX)


class Hour:
    def __init__(self):
        self.requests = self.bytes = self.pageviews = self.human_requests = self.unknown_requests = 0
        self.own_requests = 0
        self.status = Counter()
        self.bots, self.verified = Counter(), Counter()
        self.refused, self.verified_refused = Counter(), Counter()  # by kind (human/bot/unknown); by verified bot
        self.pages, self.referrers, self.not_found, self.gb_pages = Bounded(), Bounded(), Bounded(), Bounded()
        self.sketch = hll_new()
        self.bot_last: dict[str, float] = {}
        self.verified_last: dict[str, float] = {}

    def out(self, top: int) -> dict:
        return {
            "requests": self.requests, "bytes": self.bytes, "pageviews": self.pageviews,
            "human_requests": self.human_requests, "unknown_requests": self.unknown_requests,
            "own_requests": self.own_requests,
            "status": dict(self.status), "bots": dict(self.bots), "verified": dict(self.verified),
            "visitors_hll": hll_encode(self.sketch) if any(self.sketch) else "",
            "pages": dict(self.pages.most_common(top)), "referrers": dict(self.referrers.most_common(top)),
            "not_found": dict(self.not_found.most_common(top)), "gb_pages": dict(self.gb_pages.most_common(top)),
            "bot_last": self.bot_last, "verified_last": self.verified_last,
            "refused": dict(self.refused), "verified_refused": dict(self.verified_refused),
        }  # fmt: skip


class Classifier:
    def __init__(self, bots: list, ranges: dict):
        self.bots = [(name, re.compile(rx)) for name, rx in bots]
        self.ranges = {name: [ipaddress.ip_network(c, strict=False) for c in cidrs] for name, cidrs in ranges.items()}
        self.memo: dict[tuple, bool] = {}
        self.names: dict[str, str] = {}  # User-Agent -> the name of a bot not in the registry
        self.kept: set[str] = set()

    def other_name(self, ua: str) -> str:
        name = self.names.get(ua)
        if name is None:
            m = COMPATIBLE_RE.search(ua) or BOT_TOKEN_RE.search(ua) or PROGRAM_RE.match(ua)
            name = m.group(1).lower()[:BOT_NAME_MAX] if m else OTHER_BOTS
            if name == "mozilla" or name not in self.kept and len(self.kept) >= BOT_NAMES_MAX:
                name = OTHER_BOTS
            self.kept.add(name)
            if len(self.names) < 10 * BOT_NAMES_MAX:
                self.names[ua] = name
        return name

    def kind(self, ua: str) -> tuple[str, str | None]:
        """("bot", name) | ("human", None) | ("unknown", None)."""
        if not ua:
            return "unknown", None
        for name, rx in self.bots:
            if rx.search(ua):
                return "bot", name
        if GENERIC_BOT_RE.search(ua):
            return "bot", self.other_name(ua)
        return ("human", None) if BROWSER_RE.search(ua) else ("unknown", None)

    def verified(self, name: str, ip: str) -> bool:
        nets = self.ranges.get(name)
        if not nets:
            return False
        key = (name, ip)
        if key not in self.memo:
            try:
                addr = ipaddress.ip_address(ip)
                self.memo[key] = any(addr in n for n in nets if n.version == addr.version)
            except ValueError:
                self.memo[key] = False
        return self.memo[key]


def count(log: SiteLog, site: str, who: Classifier, salt: bytes, trust_cf: bool, own: frozenset = frozenset()):
    """Per UTC hour (epoch seconds of its start): Hour; and the oldest and newest line's time. The reader's floor
    (log.min_ts: lines already counted) is looked at on every line: it is set as reading finds a lost or shrunk
    file, not before."""
    hours: dict[int, Hour] = {}
    oldest = newest = None
    for raw in log.lines():
        try:
            entry = json.loads(raw)
            req = entry["request"]
            ts = float(entry["ts"])
        except (ValueError, KeyError, TypeError):
            continue
        oldest = ts if oldest is None else min(oldest, ts)
        if log.min_ts is not None and ts <= log.min_ts:
            continue
        newest = ts if newest is None else max(newest, ts)
        h = hours.get(int(ts // 3600) * 3600)
        if h is None:
            h = hours[int(ts // 3600) * 3600] = Hour()
        if own and client_of(req, trust_cf) in own:
            h.own_requests += 1  # the platform's own checks (health, verification): not traffic at all
            continue
        code = int(entry.get("status") or 0)
        path = cut((req.get("uri") or "/").split("?", 1)[0].split("#", 1)[0] or "/", PATH_MAX)
        headers = req.get("headers") or {}
        ua = (headers.get("User-Agent") or [""])[0]
        h.requests += 1
        h.bytes += int(entry.get("size") or 0)
        h.status[status_class(code)] += 1
        if code == 404:
            h.not_found.hit(path)
        kind, name = who.kind(ua)
        if code in REFUSED:
            h.refused[kind] += 1
        if kind == "bot":
            h.bots[name] += 1
            h.bot_last[name] = max(h.bot_last.get(name, 0), ts)
            if who.verified(name, client_of(req, trust_cf)):
                h.verified[name] += 1
                if code in REFUSED:
                    h.verified_refused[name] += 1
                h.verified_last[name] = max(h.verified_last.get(name, 0), ts)
                if name == "googlebot" and 200 <= code < 300:
                    h.gb_pages.hit(path)
            continue
        if kind == "unknown":
            h.unknown_requests += 1
            continue
        h.human_requests += 1
        if req.get("method") == "GET" and code in (200, 304) and is_page(path):
            h.pageviews += 1
            h.pages.hit(path)
            hll_add(h.sketch, salt + client_of(req, trust_cf).encode() + b"\0" + ua.encode())
            ref = referrer_host((headers.get("Referer") or [""])[0], site)
            if ref:
                h.referrers.hit(ref)
    return hours, oldest, newest


def run(request: dict) -> dict:
    who = Classifier(request.get("bots", []), request.get("ranges", {}))
    salt = str(request.get("salt", "")).encode()
    top = int(request.get("top", 20))
    budget = int(request.get("budget", 20 * 1024 * 1024))
    deadline = time.monotonic() + float(request.get("seconds", 80))
    trust_cf = bool(request.get("trust_cf"))
    own = frozenset(request.get("own") or ())
    out = {"version": VERSION, "sites": {}, "disk": 0}
    for site, spec in request.get("sites", {}).items():
        if time.monotonic() > deadline:
            out["sites"][site] = {"skipped": "deadline"}  # the next collection starts with it
            continue
        cursor = spec.get("cursor") or {}
        try:
            log = SiteLog(spec["log"], cursor, budget, deadline)
            hours, oldest, newest = count(log, site, who, salt, trust_cf, own)
        except OSError as exc:  # no permission, a vanished directory: told per site, the others go on
            out["sites"][site] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        out["disk"] += log.disk
        new = log.cursor
        new["ts"] = max(newest or 0, float(cursor.get("ts") or 0)) or None
        lost = log.min_ts is not None and oldest is not None and oldest > log.min_ts
        out["sites"][site] = {
            "cursor": new, "complete": log.complete, "gap": bool(lost or log.damaged), "truncated": log.truncated,
            "bytes": log.bytes, "hours": {str(k): h.out(top) for k, h in hours.items()},
        }  # fmt: skip
    return out


def main(encoded: str) -> None:
    try:  # a guard for the node: the agent never takes more than this much memory, and yields the CPU
        import resource

        limit = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        os.nice(10)
    except (ImportError, ValueError, OSError):
        pass
    request = json.loads(base64.b64decode(encoded))
    json.dump(run(request), sys.stdout, separators=(",", ":"))


def remote_script(request: dict) -> str:
    """This file with the request appended: what `python3 -I -` gets on stdin."""
    with open(__file__, encoding="utf-8") as f:
        source = f.read()
    encoded = base64.b64encode(json.dumps(request).encode()).decode()
    return f"{source}\n\nmain({encoded!r})\n"
