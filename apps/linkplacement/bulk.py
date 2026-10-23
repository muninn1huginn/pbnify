"""Placements from a CSV file, into a plan: the whole file is checked first (a dry run shows every row's verdict),
then made all at once and, if asked, prepared in the background (the prepare jobs queue themselves: at most
LinkPlacementSettings.max_parallel at once and max_per_site on one site).

Every row goes through the same checks as the form (services.check_new), plus one more: two rows of the file
that are the same placement.
"""

import csv
import io
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Acceptor, AnchorPlan, LinkPlacementSettings, Placement
from .pages import Pages, target_path

MAX_ROWS = 500
COLUMNS = ("acceptor", "anchor", "donor", "type", "page_url", "topic", "path", "nav", "disclosure", "link_kind")
REQUIRED = ("acceptor", "anchor", "donor")
TYPES = {"homepage": "homepage", "home": "homepage", "existing_page": "existing_page", "page": "existing_page",
         "existing": "existing_page", "new_page": "new_page", "new": "new_page"}  # fmt: skip


@dataclass
class Row:
    line: int
    data: dict
    placement: Placement | None = None
    errors: dict = field(default_factory=dict)
    duplicates: list = field(default_factory=list)

    @property
    def blocking(self) -> list[dict]:
        return [d for d in self.duplicates if d["blocking"]]

    def report(self) -> dict:
        p = self.placement
        return {
            "line": self.line,
            "ok": not self.errors and not self.blocking,
            "errors": self.errors,
            "duplicates": self.duplicates,
            "donor": self.data.get("donor", ""),
            "acceptor": p.acceptor.name if p and p.acceptor_id else self.data.get("acceptor", ""),
            "anchor": self.data.get("anchor", ""),
            "type": p.placement_type if p else self.data.get("type", ""),
            "page": (target_path(p) or p.new_page_topic) if p else "",
        }


def parse(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    headers = {(h or "").strip().lower() for h in reader.fieldnames or []}
    if missing := [c for c in REQUIRED if c not in headers]:
        raise ValidationError(f"Missing column(s): {', '.join(missing)}. Columns: {', '.join(COLUMNS)}")
    rows = [{(k or "").strip().lower(): (v or "").strip() for k, v in row.items()} for row in reader]
    rows = [r for r in rows if any(r.values())]
    if not rows:
        raise ValidationError("No rows")
    if len(rows) > MAX_ROWS:
        raise ValidationError(f"At most {MAX_ROWS} rows at once")
    return rows


def check(plan: AnchorPlan, user, text: str) -> list[Row]:
    from apps.projects.access import sites_for

    from .services import acceptors_for, check_new

    cfg = LinkPlacementSettings.current()
    acceptors = list(acceptors_for(user).filter(status=Acceptor.Status.ACTIVE))
    by_key = {}
    for a in acceptors:
        for key in (str(a.pk), a.name.casefold(), a.target_url.casefold()):
            by_key.setdefault(key, a)
    sites = {s.domain.name: s for s in sites_for(user).select_related("domain", "server__provider")}
    pages: dict[int, Pages] = {}
    seen: dict[tuple, int] = {}
    out = []
    try:
        for line, data in enumerate(parse(text), start=2):
            row = Row(line, data)
            out.append(row)
            acceptor = by_key.get(data.get("acceptor", "").casefold())
            site = sites.get(data.get("donor", "").lower().removeprefix("https://").removeprefix("www.").strip("/"))
            kind = TYPES.get((data.get("type") or "homepage").lower())
            if acceptor is None:
                row.errors["acceptor"] = "No active acceptor of yours with this id, name or URL"
            if site is None:
                row.errors["donor"] = "No site of yours on this domain"
            if kind is None:
                row.errors["type"] = "homepage, existing_page or new_page"
            if row.errors:
                continue
            row.placement = Placement(
                plan=plan, acceptor=acceptor, donor_site=site, anchor_text=data.get("anchor", ""), placement_type=kind,
                source_page_url=data.get("page_url", ""), new_page_topic=data.get("topic", ""),
                new_page_path=data.get("path", ""), nav_placement=(data.get("nav") or cfg.default_nav).lower(),
                disclosure_type=(data.get("disclosure") or Placement.Disclosure.SPONSORED).lower(),
                link_kind=(data.get("link_kind") or Placement.LinkKind.SPONSORED).lower(), created_by=user,
            )  # fmt: skip
            if row.placement.disclosure_type not in Placement.Disclosure.values:
                row.errors["disclosure"] = ", ".join(Placement.Disclosure.values)
                continue
            if site.pk not in pages:
                pages[site.pk] = Pages(site)
            row.errors, row.duplicates = check_new(row.placement, user, pages[site.pk])
            key = (site.pk, acceptor.pk, kind, target_path(row.placement) or row.placement.new_page_topic.casefold(),
                   row.placement.anchor_text.casefold())  # fmt: skip
            if key in seen:
                row.duplicates.append({"blocking": True, "placement": None, "reason": f"the same as line {seen[key]}"})
            seen.setdefault(key, line)
    finally:
        for p in pages.values():
            p.close()
    return out


def import_csv(plan: AnchorPlan, user, text: str, *, dry_run: bool = True, confirm_duplicates: bool = False,
               run: bool = False) -> dict:  # fmt: skip
    """{"rows": [verdict per row], "applied": bool, "why", "created": [ids], "started": n}. Nothing is made unless
    every row is valid and every duplicate is confirmed."""
    from .services import audit, confirm_duplicate, prepare, refresh_plan

    rows = check(plan, user, text)
    report = [r.report() for r in rows]
    result = {"rows": report, "applied": False, "created": [], "started": 0,
              "errors": sum(1 for r in rows if r.errors), "duplicates": sum(1 for r in rows if r.blocking)}  # fmt: skip
    if result["errors"]:
        result["why"] = "Fix the rows with errors first"
    elif result["duplicates"] and not confirm_duplicates:
        result["why"] = "Some rows look like duplicates: confirm them to import anyway"
    elif dry_run:
        result["why"] = "Checked: nothing was made yet"
    else:
        with transaction.atomic():
            for row in rows:
                row.placement.save()
                if row.blocking:
                    confirm_duplicate(row.placement, user, row.blocking)
        result["applied"] = True
        result["created"] = [r.placement.pk for r in rows]
        audit("bulk_import", plan, actor=user, rows=len(rows), confirmed_duplicates=result["duplicates"])
        refresh_plan(plan)
        if run:
            result["started"] = len([prepare(r.placement, user) for r in rows])
    return result
