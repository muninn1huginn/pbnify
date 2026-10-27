"""The run's steps (job "aigen_run"): plan (the blueprint and the design), seo (each page's research and heading
structure) and content (every page, one by one or as a Message Batch), then the QA.
"""

from django.conf import settings
from django.db.models import F, Max
from django.utils import timezone

from apps.core.jobs import StepRetry, register_pipeline
from apps.seo.keywords import normalize
from apps.seo.models import PageSeo
from apps.seo.services import prepare_run, site_words

from ..models import (
    GeneratedPage,
    GenerationRun,
    PageRevision,
    SiteBlueprint,
    UsageRecord,
)
from ..providers import ProviderError, get_provider
from ..runtime import Halt, P, R, call, cost, enter_status, guard, record, run_prompt, step, wait_for_a_slot
from ..validation import (
    RESERVED_SLUGS,
    BlueprintInvalid,
    check_blueprint,
    check_content,
    unique_slugs,
)
from . import layout
from .design import adapt_design
from .prompting import blueprint_request, output_tokens, page_key, page_request, with_source_media
from .revisions import new_revision, qa_run
from .runs import batch_mode


@step(None)
def plan(ctx, run: GenerationRun):
    if run.status == R.QUEUED:
        wait_for_a_slot(run)
    latest = run.blueprint()
    if latest and not latest.data.get("_problems"):
        return {"blueprint": latest.version, "reused": True, **adapt_design(run)}
    enter_status(run, R.PLANNING)
    version = run_prompt(run, "blueprint")
    problems = None
    for attempt in range(settings.AIGEN_REPAIR_ATTEMPTS + 1):
        guard(run, next_cost=cost(run.snapshot["model"], 4000, 350 * run.snapshot["spec"]["page_target"]))
        req = blueprint_request(run.snapshot, version, problems)
        data = call(run, req, key=f"run{run.pk}:blueprint:{attempt}", step="blueprint")
        try:
            if data is None:
                raise BlueprintInvalid(["The answer was not valid JSON"])
            data = check_blueprint(
                data,
                pages=run.snapshot["spec"]["page_target"],
                mix=run.snapshot["spec"]["page_mix"],
                keywords=run.snapshot["spec"].get("keywords"),
            )
            reserve_locales(data, run.locales)
            break
        except BlueprintInvalid as exc:
            problems = exc.problems
            ctx.log(f"blueprint attempt {attempt + 1} invalid: {exc}")
    else:
        SiteBlueprint.objects.create(
            run=run, version=next_blueprint_version(run), data={**(data or {}), "_problems": problems}
        )
        run.transition(R.AWAITING_BLUEPRINT, error="The plan failed validation: " + "; ".join(problems[:10]))
        raise Halt("blueprint needs review")
    SiteBlueprint.objects.create(run=run, version=next_blueprint_version(run), data=data)
    if run.snapshot["spec"]["review_blueprint"]:
        run.transition(R.AWAITING_BLUEPRINT)
        raise Halt("waiting for the blueprint review")
    materialize_pages(run)
    return {"pages": len(data["pages"]), **adapt_design(run)}


def next_blueprint_version(run) -> int:
    return (run.blueprints.aggregate(n=Max("version"))["n"] or 0) + 1


def reserve_locales(data: dict, locales: list[str]) -> None:
    """A page slug can never equal a locale prefix (/en/ is the English site)."""
    taken = {loc.lower() for loc in locales}
    clash = [p for p in data["pages"] if p["slug"] in taken]
    if clash:
        others = {p["slug"] for p in data["pages"]} | RESERVED_SLUGS | taken
        fixed = unique_slugs([(p["id"], f"{p['slug']}-page") for p in clash], others)
        for p in clash:
            p["slug"] = fixed[p["id"]]


def materialize_pages(run: GenerationRun) -> None:
    """One page row per logical page × locale, from the latest blueprint (idempotent)."""
    if run.pages.exists():
        return
    data = run.blueprint().data
    rows = []
    for i, p in enumerate(data["pages"]):
        for locale in run.locales:
            rows.append(
                GeneratedPage(
                    run=run,
                    site=run.site,
                    logical_id=p["id"],
                    locale=locale,
                    page_type=p["page_type"],
                    category_id=p["category_id"],
                    slug=p["slug"],
                    title=p["title"],
                    brief=p["brief"],
                    position=i,
                )
            )
    GeneratedPage.objects.bulk_create(rows)
    seed_page_keywords(run)


def seed_page_keywords(run: GenerationRun) -> None:
    """The plan's keywords become each primary-locale page's SEO keywords (volumes from the site's list)."""

    volumes = {k["keyword"].lower(): k.get("volume") for k in run.snapshot["spec"].get("keywords") or []}
    primary = run.snapshot["spec"]["primary_locale"]
    plan = {p["id"]: p.get("keywords") or [] for p in run.blueprint().data["pages"]}
    for page in run.pages.filter(locale=primary):
        wanted = plan.get(page.logical_id)
        if wanted:
            items = [{"keyword": k, "volume": volumes.get(k.lower()), "primary": i == 0} for i, k in enumerate(wanted)]
            PageSeo.objects.get_or_create(page=page, defaults={"keywords": normalize(items)})


def pending_pages(run: GenerationRun) -> list[GeneratedPage]:
    """Pages still to write: the primary locale first; a translation waits for its source."""
    primary = run.snapshot["spec"]["primary_locale"]
    todo = run.pages.filter(current_revision__isnull=True, attempts__lt=settings.AIGEN_PAGE_ATTEMPTS)
    first = list(todo.filter(locale=primary).order_by("position"))
    if first:
        return first
    return list(todo.exclude(locale=primary).order_by("position", "locale"))


def accept(
    run: GenerationRun, page: GeneratedPage, data: dict | None, *, model: str, author=None, note: str = ""
) -> bool:
    """Turn an answer into the page's next revision; a bad answer counts as a failed attempt. A designed page's
    translation comes as its texts (services.layout), put back on its source's layout."""
    primary = run.snapshot["spec"]["primary_locale"]
    version = None
    if layout.answered(data) and page.locale != primary:
        data, version, missing = layout.content_of(data)
        if missing:
            note = " ".join(x for x in (note, f"{len(missing)} text(s) left in {primary}") if x)
    elif isinstance(data, dict) and page.locale != primary:
        source = run.pages.filter(logical_id=page.logical_id, locale=primary).select_related("current_revision").first()
        data = with_source_media(source.current_revision.content if source and source.current_revision else {}, data)
    problems = ["The answer was not valid JSON"] if data is None else check_content(data)
    if problems:
        GeneratedPage.objects.filter(pk=page.pk).update(
            attempts=F("attempts") + 1, error="; ".join(problems)[:2000], status=P.PLANNED
        )
        page.refresh_from_db()
        if page.attempts >= settings.AIGEN_PAGE_ATTEMPTS:
            GeneratedPage.objects.filter(pk=page.pk).update(status=P.QA_FAILED)
        return False
    version = version or run_prompt(run, "content" if page.locale == primary else "translation")
    new_revision(
        page, data, author_kind=PageRevision.Author.AI, author=author, model=model, prompt_version=version, note=note
    )
    return True


@step(R.GENERATING)
def seo(ctx, run: GenerationRun):
    """For every page the plan gave keywords: SERP, competitors, structure (approved for the first draft)."""

    return prepare_run(run, ctx)


@step(R.GENERATING)
def content(ctx, run: GenerationRun):
    """Write every page (Message Batches for large runs), then check them all: the draft is ready."""
    materialize_pages(run)
    if batch_mode(run.snapshot, run.pages.count()) or run.batch_id:
        out = content_batch(ctx, run)
    else:
        out = {"written": write_pages(ctx, run)}
    counts = qa_run(run)
    run.transition(R.DRAFT_READY)
    return {**out, **counts}


def write_pages(ctx, run: GenerationRun) -> int:
    """One request per page, the primary locale first; a page Claude refuses fails alone."""
    written = 0
    while True:
        todo = pending_pages(run)
        if not todo:
            break
        for page in todo:
            guard(run, next_cost=cost(run.snapshot["model"], 4000, output_tokens(site_words(run.site))))
            req = page_request(run, page)
            if req is None:  # its source failed: nothing to translate
                GeneratedPage.objects.filter(pk=page.pk).update(
                    status=P.QA_FAILED, attempts=settings.AIGEN_PAGE_ATTEMPTS, error="The source page has no content"
                )
                continue
            GeneratedPage.objects.filter(pk=page.pk).update(status=P.GENERATING)
            try:
                data = call(run, req, key=page_key(run, page), step=req.kind, page=page)
            except ProviderError as exc:
                if exc.transient:
                    raise
                # this page's request is the problem (refusal, invalid request): the others go on
                GeneratedPage.objects.filter(pk=page.pk).update(
                    status=P.QA_FAILED, attempts=settings.AIGEN_PAGE_ATTEMPTS, error=str(exc)[:2000]
                )
                continue
            written += accept(run, page, data, model=run.snapshot["model"])
            ctx.heartbeat()
    return written


def content_batch(ctx, run: GenerationRun):
    """Message Batches: submit what is pending, poll with StepRetry, match results by custom_id (any order)."""
    provider = get_provider()
    if run.batch_id:
        status = provider.batch_status(run.batch_id)
        if status != "ended":
            raise StepRetry(f"batch {run.batch_id}: {status}", countdown=settings.AIGEN_BATCH_POLL)
        pages = {p.pk: p for p in run.pages.all()}
        done = 0
        for custom_id, result in provider.batch_results(run.batch_id):
            page_id, key = _parse_custom_id(custom_id, run)
            page = pages.get(page_id)
            if page is None or page.current_revision_id and UsageRecord.objects.filter(idempotency_key=key).exists():
                continue
            if isinstance(result, ProviderError):
                # every failure counts, transient ones too: a request that keeps failing is not sent forever
                GeneratedPage.objects.filter(pk=page.pk).update(
                    error=str(result)[:2000], status=P.PLANNED, attempts=F("attempts") + 1
                )
                page.refresh_from_db()
                if page.attempts >= settings.AIGEN_PAGE_ATTEMPTS:
                    GeneratedPage.objects.filter(pk=page.pk).update(status=P.QA_FAILED)
                continue
            existing = UsageRecord.objects.filter(idempotency_key=key).first()
            if existing is None:
                record(run, result, key=key, step="batch", page=page, batch_id=run.batch_id)
                data = result.data
            else:
                data = existing.result
            done += accept(run, page, data, model=result.model or run.snapshot["model"])
        GenerationRun.objects.filter(pk=run.pk).update(batch_id="", batch_submitted_at=None)
        run.refresh_from_db()
        ctx.log(f"batch processed: {done} pages written")
    todo = pending_pages(run)
    if not todo:
        return {"batch": "done"}
    per_page = cost(run.snapshot["model"], 4000, output_tokens(site_words(run.site)), batch=True)
    guard(run, next_cost=per_page * len(todo))
    requests = []
    for page in todo:
        req = page_request(run, page)
        if req is None:
            GeneratedPage.objects.filter(pk=page.pk).update(
                status=P.QA_FAILED, attempts=settings.AIGEN_PAGE_ATTEMPTS, error="The source page has no content"
            )
            continue
        req.custom_id = f"p{page.pk}-a{page.attempts}-r{page.revisions.count()}"
        requests.append(req)
    if not requests:
        return content_batch(ctx, run)
    batch_id = provider.submit_batch(requests)
    GenerationRun.objects.filter(pk=run.pk).update(batch_id=batch_id, batch_submitted_at=timezone.now())
    run.pages.filter(pk__in=[int(r.custom_id[1:].split("-")[0]) for r in requests]).update(status=P.GENERATING)
    ctx.log(f"batch {batch_id} submitted: {len(requests)} pages")
    raise StepRetry(f"batch {batch_id} submitted", countdown=settings.AIGEN_BATCH_POLL)


def _parse_custom_id(custom_id: str, run) -> tuple[int, str]:
    page_part, attempt, revisions = custom_id[1:].split("-")
    return int(page_part), f"run{run.pk}:page{page_part}:a{attempt[1:]}:r{revisions[1:]}"


@register_pipeline("aigen_run")
def aigen_run_steps():
    return [("plan", plan), ("seo", seo), ("content", content)]


@register_pipeline("aigen_translate")
def aigen_translate_steps():
    """A language added to a written draft: only its pages are left to write (services.locales)."""
    return [("content", content)]
