"""Rules from a CSV (source_url, destination_url, status_code), never applied unseen: preview() reads and checks
every row and keeps the batch; apply() creates or updates the rows the operator confirms (all valid ones, or
some), as drafts that are then validated with the site's other rules.

A row is checked alone (urls.py), against the other rows (a source twice), against the site's rules (exists:
skipped or updated, by the batch's mode) and with all of them together (graph.validate: loops, chains, prefixes),
as they would be once applied.
"""

import csv
import io

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.notifications.events import emit

from . import graph, services
from .models import RedirectImportBatch, RedirectRule, RedirectSettings
from .site import site_pages

COLUMNS = ("source_url", "destination_url", "status_code")
MAX_ROWS = 5000
MAX_BYTES = 2 * 1024 * 1024
STATUSES = {"301", "302", "307", "308"}
M = RedirectImportBatch.Mode


def read(text: str) -> list[dict]:
    """The CSV's rows ({column: value}); ValidationError on a file that is not the expected CSV."""
    if len(text.encode()) > MAX_BYTES:
        raise ValidationError(f"At most {MAX_BYTES // 1024 // 1024} MB")
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    missing = [c for c in COLUMNS[:2] if c not in (reader.fieldnames or [])]
    if missing:
        raise ValidationError(f"Columns {', '.join(COLUMNS)} expected; missing: {', '.join(missing)}")
    rows = list(reader)
    if len(rows) > MAX_ROWS:
        raise ValidationError(f"At most {MAX_ROWS} rows a file")
    return rows


def preview(site, text: str, *, filename: str = "", mode: str = M.SKIP, user=None) -> RedirectImportBatch:
    rows = []
    existing = {(r.source_host, r.source_path, r.source_query, r.match_type): r
                for r in RedirectRule.objects.filter(site=site, remove_on_deploy=False)}  # fmt: skip
    seen: dict[tuple, int] = {}
    allow_external = RedirectSettings.current().allow_external
    for n, raw in enumerate(read(text), start=2):  # the header is line 1
        row = {"line": n, "source": (raw.get("source_url") or "").strip(),
               "destination": (raw.get("destination_url") or "").strip(),
               "status": (raw.get("status_code") or "301").strip() or "301", "errors": [], "warnings": []}  # fmt: skip
        try:
            fields = services.cleaned(site, {"source": row["source"], "destination_url": row["destination"]},
                                      allow_external=allow_external)  # fmt: skip
        except ValidationError as exc:
            row["errors"] += [m for ms in exc.message_dict.values() for m in ms]
            fields = None
        if row["status"] not in STATUSES:
            row["errors"].append(f"status_code is 301, 302, 307 or 308 (not {row['status']})")
        if fields:
            key = (fields["source_host"], fields["source_path"], fields["source_query"], RedirectRule.Match.EXACT)
            row |= {"path": fields["source_path"], "query": fields["source_query"], "url": fields["destination_url"]}
            if key in seen:
                row["errors"].append(f"the same source as line {seen[key]}")
            seen.setdefault(key, n)
            if (rule := existing.get(key)) is not None:
                row["existing"] = rule.pk
                same = rule.destination_url == fields["destination_url"] and str(rule.status_code) == row["status"]
                if same:
                    row["action"] = "skip"
                    row["warnings"].append("the site has this rule already")
                elif mode == M.UPDATE:
                    row["action"] = "update"
                    row["warnings"].append(f"replaces {rule.destination_url} ({rule.status_code})")
                else:
                    row["action"] = "skip"
                    row["warnings"].append(f"the site sends it to {rule.destination_url} already (skip existing)")
        row.setdefault("action", "create")
        rows.append(row)
    _check_together(site, rows)
    for row in rows:
        if row["errors"]:
            row["action"] = "invalid"
    valid = sum(1 for r in rows if r["action"] in ("create", "update"))
    return RedirectImportBatch.objects.create(
        site=site, filename=filename[:255], mode=mode, rows=rows, total_rows=len(rows), valid_rows=valid,
        invalid_rows=sum(1 for r in rows if r["action"] == "invalid"),
        created_by=user if getattr(user, "pk", None) else None,
    )  # fmt: skip


def _check_together(site, rows: list[dict]) -> None:
    """The rows as they would be among the site's rules: a loop or a chain they make is found on them."""
    updating = {r["existing"]: r for r in rows if r.get("action") == "update" and not r["errors"]}
    rules = [services.as_graph(r) for r in services.candidates(site) if r.pk not in updating]
    for row in rows:
        if row.get("action") in ("create", "update") and not row["errors"]:
            rules.append(graph.Rule(f"line {row['line']}", row["path"], row["url"], int(row["status"]),
                                    query=row["query"]))  # fmt: skip
    by_line = {f"line {r['line']}": r for r in rows}
    for issue in graph.validate(rules, pages=site_pages(site)):
        for key in issue.rules:
            if key in by_line:
                by_line[key]["errors" if issue.severity == "error" else "warnings"].append(issue.message)


def apply(batch: RedirectImportBatch, user, lines: list[int] | None = None) -> dict:
    """The confirmed rows (`lines`, or every valid one) created or updated as drafts, then validated with the
    site's rules. Rows that were invalid at the preview are never applied."""
    if batch.status != RedirectImportBatch.Status.PREVIEWED:
        raise ValidationError("This import was applied or discarded already")
    chosen = [r for r in batch.rows if r["action"] in ("create", "update") and (lines is None or r["line"] in lines)]
    site, done, failed = batch.site, 0, []
    allow_external = RedirectSettings.current().allow_external
    with transaction.atomic():
        for row in chosen:
            data = {"source": row["source"], "destination_url": row["destination"], "status_code": int(row["status"]),
                    "origin": "csv"}  # fmt: skip
            rule = RedirectRule.objects.filter(pk=row.get("existing")).first() if row["action"] == "update" else None
            try:
                services.save_rule(site, data, user, rule, check=False, allow_external=allow_external)  # checked below
                done += 1
            except ValidationError as exc:
                failed.append({"line": row["line"], "error": "; ".join(exc.messages)})
        batch.status, batch.applied_rows = RedirectImportBatch.Status.APPLIED, done
        batch.save(update_fields=["status", "applied_rows", "updated_at"])
    services.validate(site)
    services.audit("imported", site, user, batch=batch.pk, applied=done, failed=len(failed))
    emit("redirects.batch_completed", obj=site, title=f"{site}: {done} redirect(s) imported",
         message=f"{batch.filename or 'CSV'}: {done} applied, {len(failed)} failed, "
                 f"{batch.total_rows - len(chosen)} not chosen or invalid", target_url="/redirects")  # fmt: skip
    return {"applied": done, "failed": failed}
