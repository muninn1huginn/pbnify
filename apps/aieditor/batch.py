"""One request for several pages (EditBatch), whichever editor asks it: a run for each page, named one by one, on the
page as saved. The runs are planned and checked each on its own (one page refused does not stop the others); nothing
is applied until the operator applies one page's proposal or all of them, each as that page's next revision through
its editor's own save (its lock and checks). Publishing stays Content's.

An editor takes part by registering its engine (register): how its pages are checked, what asking about one may
cost, its run on a page, and how a proposal is saved. The Visual Editor's (engine "visual", an AI site's blocks) and
the Content editor's (engine "content", any page's HTML: a restored or migrated site's too).

    estimate(site, paths, engine)                  each page's cost and in all, before anything is asked
    start(site, paths, prompt, user, engine, key)  the batch and its runs (the same batch again for the same key)
    apply(batch, user, runs)                       the proposals saved: applied, stale (changed since), refused
    discard(batch, user)                           the open proposals discarded, the runs being planned cancelled
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.aigen.runtime import claude_month_spend, claude_quota
from apps.core.models import AuditLog

from . import services as runs
from .models import EditBatch, EditRun

MAX_PAGES = 30


class Stale(Exception):
    """The page changed after its proposal was made: never written over."""


@dataclass(frozen=True)
class Engine:
    check: Callable  # (site, path) → None, or ValidationError: not a page this engine may ask about
    cost: Callable  # (site, path) → (usd: Decimal, too_large: bool)
    create: Callable  # (site, path, prompt, user, batch) → the page's run
    save: Callable  # (run, user) → the page's new revision; Stale when it changed since


ENGINES: dict[str, Engine] = {}


def register(name: str, engine: Engine) -> None:
    ENGINES[name] = engine


def _engine(name: str) -> Engine:
    if name not in ENGINES:
        raise ValidationError(f"No batch for the {name!r} editor")
    return ENGINES[name]


def _pages(site, paths, engine: Engine) -> list[str]:
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
        raise ValidationError({"paths": "The pages: a list of their addresses"})
    paths = list(dict.fromkeys(paths))  # each once, in the operator's order
    if len(paths) > MAX_PAGES:
        raise ValidationError({"paths": f"At most {MAX_PAGES} pages at a time"})
    for path in paths:
        engine.check(site, path)
    return paths


def estimate(site, paths, engine: str) -> dict:
    """Each page's cost: its document in and a plan out, twice at most (one more try when a plan is refused)."""
    e = _engine(engine)
    rows, total = [], Decimal(0)
    for path in _pages(site, paths, e):
        usd, too_large = e.cost(site, path)
        rows.append({"path": path, "usd": str(usd.quantize(Decimal("0.001"))), "too_large": too_large})
        total += usd
    quota = claude_quota()
    left = None if quota is None else max(quota - claude_month_spend(), Decimal(0))
    return {"pages": rows, "usd": str(total.quantize(Decimal("0.001"))),
            "usd_max": str((total * 2).quantize(Decimal("0.001"))),
            "budget_left": None if left is None else str(left.quantize(Decimal("0.01")))}  # fmt: skip


def start(site, paths, prompt: str, user, *, engine: str, key: str = "") -> EditBatch:
    """The batch: a run for each page, planned on Claude's worker. Refused whole when it may cost more than the
    month's budget has left, or a page is too large to ask about."""
    prompt, key = runs.checked_prompt(prompt), (key or "")[:64]
    if key and (same := EditBatch.objects.filter(site=site, created_by=user, key=key).first()):
        return same
    est = estimate(site, paths, engine)
    if large := [r["path"] for r in est["pages"] if r["too_large"]]:
        raise ValidationError({"paths": f"Too large to ask about: {', '.join(large)}"})
    if est["budget_left"] is not None and Decimal(est["usd_max"]) > Decimal(est["budget_left"]):
        raise ValidationError(f"These pages may cost up to ${est['usd_max']}; the month's Claude budget has "
                              f"${est['budget_left']} left: ask about fewer pages or raise it in Costs")  # fmt: skip
    try:
        with transaction.atomic():
            batch = EditBatch.objects.create(site=site, prompt=prompt, paths=[r["path"] for r in est["pages"]],
                                             key=key, engine=engine, estimate_usd=Decimal(est["usd"]),
                                             created_by=user)  # fmt: skip
    except IntegrityError:  # the same key at the same moment: the other request's batch
        return EditBatch.objects.get(site=site, created_by=user, key=key)
    e = _engine(engine)
    for path in batch.paths:
        e.create(site, path, prompt, user, batch)
    AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action=f"{engine}_ai_batch", batch=batch.pk,
                    pages=len(batch.paths), estimate=est["usd"])  # fmt: skip
    return batch


def apply(batch: EditBatch, user, run_ids: list[int] | None = None) -> list[dict]:
    """Each chosen proposal (all of them: None) saved as its page's next revision; one that cannot be is said, the
    others are applied. A page changed since it was asked about is stale: its proposal is never written over it."""
    e = _engine(batch.engine)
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
            revision = e.save(run, user)
        except Stale:
            why = "The page was changed after this proposal was made"
            EditRun.objects.filter(pk=run.pk).update(status=EditRun.Status.STALE, updated_at=timezone.now(), error=why)
            out.append({**row, "result": "stale", "message": "The page changed since: ask again"})
            continue
        except ValidationError as exc:
            out.append({**row, "result": "refused", "message": " ".join(exc.messages)[:500]})
            continue
        out.append({**row, "result": "applied", "revision": revision})
    applied = [r["run"] for r in out if r["result"] == "applied"]
    AuditLog.record(AuditLog.Kind.CONFIG, batch.site, actor=user, action=f"{batch.engine}_ai_batch_applied",
                    batch=batch.pk, runs=applied)  # fmt: skip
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
    return {"id": batch.pk, "prompt": batch.prompt, "paths": batch.paths, "engine": batch.engine,
            "estimate_usd": str(batch.estimate_usd), "usd": str(sum((r.usd for r in items), Decimal(0))),
            "counts": counts, "done": not any(r.status in EditRun.ACTIVE for r in items),
            "created_at": batch.created_at, "runs": [row(r) for r in items]}  # fmt: skip


# --- the Content editor's engine: a page's HTML, any site's (a restored or migrated site's too) -----------------
def _content_check(site, path: str) -> None:
    runs.source_for(site).open(path)  # a page the site has, or why not


def _content_cost(site, path: str) -> tuple[Decimal, bool]:
    est = runs.estimate(site, path)
    return Decimal(est["usd"]), est["too_large"]


def _content_create(site, path: str, prompt: str, user, batch) -> EditRun:
    source = runs.source_for(site)
    doc, revision = runs._page(source, path)
    return runs.create_run(site, path, prompt, user, key="", base=doc, base_revision=revision,
                           source_kind=source.capabilities.kind, batch=batch)  # fmt: skip


def _content_save(run: EditRun, user) -> int | None:
    try:
        page = runs.apply(run, user)
    except ValidationError as exc:
        if "changed after this proposal" in " ".join(exc.messages):
            raise Stale from exc
        raise
    return (page.get("revision") or {}).get("id")


register("content", Engine(check=_content_check, cost=_content_cost, create=_content_create, save=_content_save))
