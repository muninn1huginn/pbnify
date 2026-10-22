"""Keyword lists as operators bring them: typed, pasted (`keyword;volume` per line, also `,`, tab or `|`), or a CSV
export from a keyword tool (a header row with a keyword column and, optionally, a volume column)."""

import csv
import io
import re

MAX_KEYWORDS = 100  # per page
MAX_SITE_KEYWORDS = 1000  # a site's list, shared out by the plan
MAX_LENGTH = 200
KEYWORD_COLUMNS = ("keyword", "keywords", "key", "query", "phrase", "ключ", "ключове слово", "запит", "фраза", "запрос")
VOLUME_COLUMNS = ("volume", "search volume", "avg. monthly searches", "frequency", "частотність", "частота", "обсяг")
SEPARATORS = ";\t|,"


def clean(keyword: str) -> str:
    return re.sub(r"\s+", " ", str(keyword or "")).strip().strip("\"'")[:MAX_LENGTH]


def volume_of(value) -> int | None:
    digits = re.sub(r"[\s ,.]", "", str(value or ""))
    return int(digits) if digits.isdigit() else None


def _header(row: list[str]) -> tuple[int, int | None] | None:
    names = [c.strip().lower() for c in row]
    kw = next((i for i, c in enumerate(names) if c in KEYWORD_COLUMNS), None)
    if kw is None:
        return None
    vol = next((i for i, c in enumerate(names) if c in VOLUME_COLUMNS or "volume" in c), None)
    return kw, vol


def parse(text: str) -> list[dict]:
    """[{keyword, volume}] in the order given, without repeats (case-insensitive)."""
    text = (text or "").lstrip("﻿")
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return []
    try:
        dialect = csv.Sniffer().sniff(lines[0], delimiters=SEPARATORS)
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = next((s for s in SEPARATORS if s in lines[0]), None)
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter)) if delimiter else [[x] for x in lines]
    columns = _header(rows[0])
    if columns:
        rows = rows[1:]
    kw_col, vol_col = columns or (0, 1)
    out, seen = [], set()
    for row in rows:
        if kw_col >= len(row):
            continue
        keyword = clean(row[kw_col])
        if not keyword or keyword.lower() in seen:
            continue
        seen.add(keyword.lower())
        volume = volume_of(row[vol_col]) if vol_col is not None and vol_col < len(row) else None
        out.append({"keyword": keyword, "volume": volume})
    return out


def normalize(items, limit: int = MAX_KEYWORDS) -> list[dict]:
    """The stored form: [{keyword, volume, primary}], at most one primary. Without one, the most searched (or
    the first) keyword is the primary: Title, H1 and the URL need one."""
    if not isinstance(items, list):
        raise ValueError("keywords: a list of {keyword, volume, primary}")
    out, seen = [], set()
    for item in items:
        if isinstance(item, str):
            item = {"keyword": item}
        if not isinstance(item, dict):
            raise ValueError("keywords: a list of {keyword, volume, primary}")
        keyword = clean(item.get("keyword"))
        if not keyword or keyword.lower() in seen:
            continue
        seen.add(keyword.lower())
        out.append({"keyword": keyword, "volume": volume_of(item.get("volume")), "primary": bool(item.get("primary"))})
    if len(out) > limit:
        raise ValueError(f"keywords: at most {limit}")
    primaries = [k for k in out if k["primary"]]
    if len(primaries) > 1:
        raise ValueError("keywords: only one primary keyword")
    if out and not primaries:
        max(out, key=lambda k: (k["volume"] or 0, -out.index(k)))["primary"] = True
    return out
