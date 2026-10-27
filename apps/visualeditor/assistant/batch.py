"""One request for several pages (aieditor.EditBatch): a run of the assistant for each page, named one by one, on the
page as saved, its scope the whole page. The runs are planned and checked each on its own (one page refused does not
stop the others); nothing is applied until the operator applies one page's proposal or all of them, each as that
page's next revision through the editor's own save (its lock, checks, QA). Publishing stays Content's.

    estimate(site, paths)                 what it may cost, page by page and in all, before anything is asked
    start(site, paths, prompt, user, key) the batch and its runs (the same batch again for the same key)
    apply(batch, user, runs)              the proposals saved: applied, stale (the page changed since), refused
    discard(batch, user)                  the open proposals discarded, the runs still being planned cancelled
"""

import json
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.aieditor import services as runs
from apps.aieditor.models import EditBatch, EditRun
from apps.aieditor.planner import MAX_PAGE_CHARS, MAX_TOKENS, model
from apps.aigen.runtime import claude_month_spend, claude_quota, cost
from apps.core.models import AuditLog

from .. import services
from .services import ENGINE

MAX_PAGES = 30
PROMPT_TOKENS = 3000  # the instructions and the request, around a page


def _pages(site, paths) -> list[str]:
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
        raise ValidationError({"paths": "The pages: a list of their addresses"})
    paths = list(dict.fromkeys(paths))  # each once, in the operator's order
    if len(paths) > MAX_PAGES:
        raise ValidationError({"paths": f"At most {MAX_PAGES} pages at a time"})
    src = services.source(site)
    for path in paths:
        if src._find(path).archived_at:
            raise ValidationError({"paths": f"{path} is archived"})
    return paths


def estimate(site, paths) -> dict:
    """Each page's cost: its document in and a plan out, twice at most (one more try when a plan is refused)."""
    paths = _pages(site, paths)
    rows, total = [], Decimal(0)
    for path in paths:
        doc = services.open_page(site, path)
        chars = len(json.dumps(doc["blocks"], ensure_ascii=False)) + len(doc["title"]) + len(doc["description"])
        usd = cost(model(), chars // 3 + PROMPT_TOKENS, min(chars // 6 + 500, MAX_TOKENS))
        rows.append({"path": path, "usd": str(usd.quantize(Decimal("0.001"))), "too_large": chars > MAX_PAGE_CHARS})
        total += usd
    quota = claude_quota()
    left = None if quota is None else max(quota - claude_month_spend(), Decimal(0))
    return {"pages": rows, "usd": str(total.quantize(Decimal("0.001"))),
            "usd_max": str((total * 2).quantize(Decimal("0.001"))),
            "budget_left": None if left is None else str(left.quantize(Decimal("0.01")))}  # fmt: skip


def start(site, paths, prompt: str, user, *, key: str = "") -> EditBatch:
    """The batch: a run for each page, planned on Claude's worker. Refused whole when it may cost more than the
    month's budget has left, or a page is too large to ask about."""
    prompt, key = runs.checked_prompt(prompt), (key or "")[:64]
    if key and (same := EditBatch.objects.filter(site=site, created_by=user, key=key).first()):
        return same
    est = estimate(site, paths)
    if large := [r["path"] for r in est["pages"] if r["too_large"]]:
        raise ValidationError({"paths": f"Too large to ask about: {', '.join(large)}"})
    if est["budget_left"] is not None and Decimal(est["usd_max"]) > Decimal(est["budget_left"]):
        raise ValidationError(f"These pages may cost up to ${est['usd_max']}; the month's Claude budget has "
                              f"${est['budget_left']} left: ask about fewer pages or raise it in Costs")  # fmt: skip
    try:
        with transaction.atomic():
            batch = EditBatch.objects.create(site=site, prompt=prompt, paths=[r["path"] for r in est["pages"]],
                                             key=key, engine=ENGINE, estimate_usd=Decimal(est["usd"]),
                                             created_by=user)  # fmt: skip
    except IntegrityError:  # the same key at the same moment: the other request's batch
        return EditBatch.objects.get(site=site, created_by=user, key=key)
    for path in batch.paths:
        page = services.open_page(site, path)
        base = {k: page[k] for k in ("schema_version", "title", "description", "summary", "blocks")}
        runs.create_run(site, path, prompt, user, key="", base=base, base_revision=page["revision"],
                        source_kind="ai", engine=ENGINE, scope={"level": "page"}, batch=batch)  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="visual_ai_batch", batch=batch.pk,
                    pages=len(batch.paths), estimate=est["usd"])  # fmt: skip
    return batch


def apply(batch: EditBatch, user, run_ids: list[int] | None = None) -> list[dict]:
    """Each chosen proposal (all of them: None) saved as its page's next revision; one that cannot be is said, the
    others are applied. A page changed since it was asked about is stale: its proposal is never written over it."""
    out = []
    chosen = batch.runs.select_related("site__domain").order_by("pk")
    if run_ids is not None:
        chosen = chosen.filter(pk__in=run_ids)
    for run in chosen:
        row = {"run": run.pk, "path": run.path}
        if run.status != EditRun.Status.PROPOSED:
            out.append({**row, "result": "skipped", "message": run.get_status_display()})
            continue
        if run.blockers:
            out.append({**row, "result": "refused", "message": "; ".join(run.blockers[:3])})
            continue
        try:
            with transaction.atomic():
                locked = EditRun.objects.select_for_update().get(pk=run.pk)
                if locked.status != EditRun.Status.PROPOSED:
                    raise ValidationError("applied or discarded meanwhile")
                page = services.save(batch.site, run.path, run.proposed, user, base=run.base_revision)
                locked.status, locked.applied_by, locked.applied_at = EditRun.Status.APPLIED, user, timezone.now()
                locked.applied_revision = page["revision"]
                locked.save(update_fields=["status", "applied_by", "applied_at", "applied_revision", "updated_at"])
        except ValidationError as exc:
            text = " ".join(exc.messages)
            if "changed since" in text:
                why = "The page was changed after this proposal was made"
                EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.STALE, updated_at=timezone.now(),
                                                         error=why)  # fmt: skip
                out.append({**row, "result": "stale", "message": "The page changed since: ask again"})
            else:
                out.append({**row, "result": "refused", "message": text[:500]})
            continue
        out.append({**row, "result": "applied", "revision": page["revision"]})
    applied = [r["run"] for r in out if r["result"] == "applied"]
    AuditLog.record(AuditLog.Kind.CONFIG, batch.site, actor=user, action="visual_ai_batch_applied", batch=batch.pk,
                    runs=applied)  # fmt: skip
    return out


def discard(batch: EditBatch, user) -> None:
    for run in batch.runs.all():
        if run.status in EditRun.OPEN:
            runs.discard(run, user)
        elif run.status in EditRun.ACTIVE:
            runs.cancel(run, user)


def as_json(batch: EditBatch, row) -> dict:
    """The batch with each page's run (`row`: the API's run serializer)."""
    items = list(batch.runs.select_related("created_by", "applied_by", "prompt_version").order_by("pk"))
    counts: dict[str, int] = {}
    for r in items:
        counts[r.status] = counts.get(r.status, 0) + 1
    return {"id": batch.pk, "prompt": batch.prompt, "paths": batch.paths, "estimate_usd": str(batch.estimate_usd),
            "usd": str(sum((r.usd for r in items), Decimal(0))), "counts": counts,
            "done": not any(r.status in EditRun.ACTIVE for r in items), "created_at": batch.created_at,
            "runs": [row(r) for r in items]}  # fmt: skip
