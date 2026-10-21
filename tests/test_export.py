"""CSV downloads: what a spreadsheet opens must read right and must not run anything."""

import csv
import io
from datetime import date

from apps.api.export import cell, csv_response


def test_cells_are_safe_and_plain():
    assert [cell(v) for v in (None, True, False, 3, date(2026, 1, 31), "plain")] == ["", "yes", "no", "3",
                                                                                     "2026-01-31", "plain"]  # fmt: skip
    for formula in ('=HYPERLINK("http://x")', "+1+1", "-2+3", "@SUM(A1)", "\tx", "\rx"):
        assert cell(formula).startswith("'"), formula


def test_csv_response_has_a_bom_a_header_and_quoted_cells():
    rows = [{"n": "a,b", "q": 'say "hi"'}, {"n": "=1+1", "q": "Київ"}]
    r = csv_response("things", [("Name", lambda r: r["n"]), ("Quote", lambda r: r["q"])], rows)
    assert r["Content-Type"] == "text/csv; charset=utf-8" and "things-" in r["Content-Disposition"]
    text = b"".join(r.streaming_content).decode("utf-8")
    assert text.startswith("﻿")
    assert list(csv.reader(io.StringIO(text.lstrip("﻿")))) == [["Name", "Quote"], ["a,b", 'say "hi"'],
                                                                     ["'=1+1", "Київ"]]  # fmt: skip
