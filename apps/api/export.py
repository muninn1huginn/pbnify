"""CSV downloads of lists that are paginated on screen (the web app exports complete lists itself, with the same
rules: frontend/src/lib/csv.ts).

- UTF-8 with a byte order mark, so Excel reads non-ASCII names right;
- a cell starting with = + - @ (or a tab or carriage return) gets a leading apostrophe: a spreadsheet would
  otherwise run it as a formula ("CSV injection");
- dates ISO 8601, booleans yes/no, nothing for None;
- streamed, so a long list never sits in memory whole; LINES_PER_CHUNK lines to a chunk, not one each.
"""

import csv
from collections.abc import Callable, Iterable
from datetime import date, datetime

from django.http import StreamingHttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
MAX_ROWS = 100_000
LINES_PER_CHUNK = 500

Column = tuple[str, Callable[[object], object]]


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, datetime):
        return (
            timezone.localtime(value).isoformat(timespec="seconds") if timezone.is_aware(value) else value.isoformat()
        )
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return "'" + text if text.startswith(FORMULA_START) else text


class _Echo:
    def write(self, value):
        return value


def csv_response(name: str, columns: list[Column], rows: Iterable) -> StreamingHttpResponse:
    """`name`-YYYY-MM-DD.csv with a header row, then one line per row (at most MAX_ROWS)."""
    writer = csv.writer(_Echo())

    def lines():
        chunk = ["﻿" + writer.writerow([header for header, _ in columns])]
        for i, row in enumerate(rows):
            if i >= MAX_ROWS:
                break
            chunk.append(writer.writerow([cell(get(row)) for _, get in columns]))
            if len(chunk) >= LINES_PER_CHUNK:
                yield "".join(chunk)
                chunk = []
        if chunk:
            yield "".join(chunk)

    response = StreamingHttpResponse(lines(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = content_disposition_header(True, f"{name}-{timezone.localdate()}.csv")
    return response
