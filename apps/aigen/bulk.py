"""Many sites at once: specs from a CSV, a dry-run estimate, and starting, pausing, resuming or cancelling a group.

A group is just the runs it started: every action takes the explicit list of run ids, and each run keeps its
own budget and approvals. Nothing here approves or publishes; that stays per page and per release.
"""

import csv
import io
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.core.models import AuditLog

from . import services
from .models import GenerationRun, GenerationSpec
from .validation import validate_spec

COLUMNS = (
    "domain",
    "brand_name",
    "topic",
    "primary_locale",
    "extra_locales",
    "page_target",
    "budget_cap_usd",
    "audience",
    "length",
    "site_type",
)
MAX_ROWS = 500
MAX_BYTES = 512 * 1024


def parse_csv(text: str, sites) -> tuple[list[dict], list[dict]]:
    """Rows → (valid spec values per site, errors per row). Only sites in `sites` (the user's) are matched."""
    if len(text.encode()) > MAX_BYTES:
        raise ValidationError(f"The file is over {MAX_BYTES // 1024} KiB")
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    missing = {"domain", "topic", "brand_name"} - set(reader.fieldnames or [])
    if missing:
        raise ValidationError(f"Missing columns: {', '.join(sorted(missing))}")
    by_domain = {s.domain.name: s for s in sites.select_related("domain")}
    rows, errors = [], []
    for line, row in enumerate(reader, start=2):
        if line - 1 > MAX_ROWS:
            raise ValidationError(f"At most {MAX_ROWS} rows")
        if None in row:
            errors.append({"line": line, "errors": {"row": "More values than columns"}})
            continue
        domain = (row.get("domain") or "").strip().lower()
        site = by_domain.get(domain)
        if site is None:
            errors.append({"line": line, "domain": domain, "errors": {"domain": "No such site of yours"}})
            continue
        if site.kind != site.Kind.GENERATED:
            errors.append({"line": line, "domain": domain, "errors": {"domain": "Not a generated site"}})
            continue
        spec = GenerationSpec.objects.filter(site=site).first() or GenerationSpec(site=site)
        values = {k: (row.get(k) or "").strip() for k in COLUMNS if (row.get(k) or "").strip()}
        values.pop("domain", None)
        if "extra_locales" in values:
            values["extra_locales"] = [x.strip() for x in values["extra_locales"].split(";") if x.strip()]
        try:
            if "page_target" in values:
                values["page_target"] = int(values["page_target"])
            if "budget_cap_usd" in values:
                values["budget_cap_usd"] = Decimal(values["budget_cap_usd"])
        except (ValueError, InvalidOperation):
            errors.append({"line": line, "domain": domain, "errors": {"row": "page_target / budget_cap_usd: numbers"}})
            continue
        for k, v in values.items():
            setattr(spec, k, v)
        problems = validate_spec(spec)
        if problems:
            errors.append({"line": line, "domain": domain, "errors": problems})
        else:
            rows.append({"site": site, "values": values, "line": line})
    return rows, errors


def import_specs(text: str, sites, user, *, dry_run: bool) -> dict:
    rows, errors = parse_csv(text, sites)
    if errors or dry_run:
        return {"valid": len(rows), "errors": errors, "applied": 0, "dry_run": dry_run}
    with transaction.atomic():
        for r in rows:
            spec = GenerationSpec.objects.filter(site=r["site"]).first() or GenerationSpec(site=r["site"], owner=user)
            for k, v in r["values"].items():
                setattr(spec, k, v)
            spec.full_clean()
            spec.save()
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        None,
        actor=user,
        action="aigen_specs_imported",
        rows=len(rows),
        sites=[r["site"].domain.name for r in rows][:200],
    )
    return {"valid": len(rows), "errors": [], "applied": len(rows), "dry_run": False}


def estimate_group(specs) -> dict:
    """Per-site estimates and the total, before anything is spent."""
    rows, total = [], Decimal(0)
    for spec in specs:
        est = services.estimate(spec)
        total += Decimal(est["usd"])
        rows.append(
            {
                "site": spec.site_id,
                "domain": spec.site.domain.name,
                "usd": est["usd"],
                "within_budget": est["within_budget"],
                "localized_urls": est["localized_urls"],
                "problems": est["problems"],
            }
        )
    quota = services.claude_quota()
    left = None if quota is None else quota - services.claude_month_spend()
    return {
        "is_estimate": True,
        "sites": rows,
        "usd": str(total.quantize(Decimal("0.01"))),
        "monthly_budget_left": None if left is None else str(left.quantize(Decimal("0.01"))),
        "within_monthly_budget": left is None or total <= left,
    }


def start_group(specs, user, key: str) -> dict:
    """One run per site; a failure on one site does not stop the others. The same key never starts twice."""
    started, refused = [], []
    for spec in specs:
        try:
            run = services.start_run(spec, user, f"bulk:{key}:site{spec.site_id}")
            started.append({"site": spec.site_id, "domain": spec.site.domain.name, "run": run.pk})
        except ValidationError as exc:
            refused.append({"site": spec.site_id, "domain": spec.site.domain.name, "reason": " ".join(exc.messages)})
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        None,
        actor=user,
        action="aigen_bulk_started",
        key=key,
        runs=[s["run"] for s in started],
        refused=len(refused),
    )
    return {"started": started, "refused": refused}


def act_on_group(runs, action: str, user) -> dict:
    fn = {"pause": services.pause, "resume": services.resume, "cancel": services.cancel}[action]
    done, skipped = [], []
    for run in runs:
        try:
            fn(run, user)
            done.append(run.pk)
        except ValidationError as exc:
            skipped.append({"run": run.pk, "reason": " ".join(exc.messages)})
    return {"done": done, "skipped": skipped}


def group_runs(run_ids, sites):
    return GenerationRun.objects.filter(pk__in=run_ids, site__in=sites).select_related("site__domain")
