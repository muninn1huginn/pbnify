"""AI Generator pipeline and editorial actions.

A run is driven by the platform's job engine (job type "aigen_run", queue "generation") in three steps:
plan (the blueprint, then the design tokens if Claude may pick them), seo (for pages with keywords: Google's
results, the competitors, a heading structure) and content (every page, then the QA). Every step first checks
the run: cancel and pause requests, and the budget before each paid call. Every external call is recorded in
the ledger under a key made of the run, the page, the attempt and the revision count, with the validated
answer, so a step re-run after a crash reuses what was already paid for instead of calling again.

Nothing here publishes. A release is built for preview, approved against the exact revisions it contains, and
handed to the platform's own launch/redeploy jobs, whose build step rebuilds it and checks it file by file.
"""

import json
import logging
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import F, Max
from django.utils import timezone

from apps.core.jobs import StepContext, StepRetry, create_job, register_pipeline
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.core.tasks import enqueue_job
from apps.projects.access import is_admin
from apps.seo import technical

from . import prompts, qa
from .builder import BuilderUnavailable, button_classes, get_builder, page_paths
from .models import (
    EditorialApproval,
    GeneratedPage,
    GenerationRun,
    GenerationSpec,
    LookAdaptation,
    PageRevision,
    PromptPreset,
    PromptVersion,
    SiteBlueprint,
    SiteRelease,
    UsageRecord,
    content_hash,
)
from .providers import Completion, ProviderError, Request, backoff, get_provider
from .validation import (
    BLUEPRINT_SCHEMA,
    CONTENT_SCHEMA,
    RESERVED_SLUGS,
    BlueprintInvalid,
    check_blueprint,
    check_content,
    default_mix,
    design_schema,
    unique_slugs,
    validate_design,
)

log = logging.getLogger(__name__)
R = GenerationRun.Status
P = GeneratedPage.Status
OUTPUT_TOKENS = {"short": 1500, "medium": 2600, "long": 4500}  # a page as JSON blocks, for estimates


class Halt(Exception):
    """The run is cancelled or waits for a person: the remaining steps of this job do nothing."""


# --- money ----------------------------------------------------------------------------------------------


def prices(model: str) -> dict:
    table = settings.AIGEN_MODEL_PRICES
    return table.get(model) or table["default"]


def cost(model: str, input_tokens=0, output_tokens=0, cache_read=0, cache_write=0, *, batch=False) -> Decimal:
    p = prices(model)
    usd = (
        input_tokens * p["input"]
        + output_tokens * p["output"]
        + cache_read * p["cache_read"]
        + cache_write * p["cache_write"]
    ) / 1_000_000
    return Decimal(str(round(usd * (settings.AIGEN_BATCH_DISCOUNT if batch else 1), 6)))


def claude_month_spend() -> Decimal:
    start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return UsageRecord.objects.filter(created_at__gte=start).aggregate(s=models.Sum("cost_usd"))["s"] or Decimal(0)


def claude_quota() -> Decimal | None:
    """The monthly Claude cap (Costs → budgets, bucket "claude"), if one is set."""
    from apps.core.models import ApiQuota

    quota = ApiQuota.objects.filter(bucket="claude").first()
    return quota.monthly_limit if quota else None


def can_approve(user) -> bool:
    return is_admin(user) or bool(user and user.is_authenticated and user.has_perm("aigen.approve_content"))


# --- spec → snapshot → estimate → run -------------------------------------------------------------------


def published_prompts() -> dict[str, PromptVersion]:
    out = {}
    for preset in PromptPreset.objects.filter(is_active=True):
        version = preset.published()
        if version:
            out[preset.purpose] = version
    missing = {"blueprint", "content", "translation", "design"} - set(out)
    if missing:
        raise ValidationError(f"No published prompt for: {', '.join(sorted(missing))}")
    return out


def brand_data(spec: GenerationSpec) -> dict:
    """What Claude may state about the brand and what the footer shows: the spec's own facts, contacts and legal
    text (an AI site has no separate brand profile)."""
    return {"facts": spec.facts or {}, "contacts": spec.contacts or {}, "legal_disclosures": spec.legal_disclosures}


def snapshot(spec: GenerationSpec) -> dict:
    from apps.ai.models import ClaudeAccount

    site = spec.site
    has_contacts = bool(spec.contacts)
    fields = {
        f.name: getattr(spec, f.name)
        for f in GenerationSpec._meta.fields
        if f.name not in ("id", "site", "owner", "created_at", "updated_at")
    }
    fields["budget_cap_usd"] = str(spec.budget_cap_usd)
    fields["page_mix"] = spec.page_mix or default_mix(spec.page_target, has_contacts)
    return {
        "spec": fields,
        "model": spec.model or ClaudeAccount.current().model,
        "prompts": {purpose: v.pk for purpose, v in published_prompts().items()},
        "look_seed": site.look_seed,
        "base_url": site.base_url,
        "since": site.created_at.year,
        "brand": brand_data(spec),
        "provider": settings.AIGEN_PROVIDER,
    }


def batch_mode(snap: dict, pages: int) -> bool:
    """Message Batches (half the price, slower) once a run is large enough for the wait to pay off."""
    return pages >= settings.AIGEN_BATCH_MIN_PAGES


def estimate(spec: GenerationSpec) -> dict:
    """Tokens and dollars before anything is spent. It is an estimate: the ledger records what calls report."""
    from .validation import validate_spec

    problems = validate_spec(spec)
    snap = snapshot(spec)
    s = snap["spec"]
    locales = [s["primary_locale"], *[x for x in s["extra_locales"] if x != s["primary_locale"]]]
    pages = s["page_target"]
    provider = get_provider()
    versions = {k: PromptVersion.objects.get(pk=v) for k, v in snap["prompts"].items()}
    plan_req = blueprint_request(snap, versions["blueprint"])
    page_req = Request(
        kind="content",
        model=snap["model"],
        system=versions["content"].system,
        prompt=prompts.fill(versions["content"].template, page_values(snap, {}, "")),
        schema=CONTENT_SCHEMA,
    )
    try:
        plan_in, page_in, counted = provider.count_tokens(plan_req), provider.count_tokens(page_req) + 400, True
    except (ProviderError, RateLimited, ValueError):
        plan_in, page_in, counted = len(plan_req.system + plan_req.prompt) // 4, len(page_req.system) // 4 + 600, False
    page_out = OUTPUT_TOKENS[s["length"]]
    batch = batch_mode(snap, pages * len(locales))
    from apps.seo.models import DataForSeoAccount

    seo_account = DataForSeoAccount.current()
    seo_pages = min(pages, len(s.get("keywords") or [])) if seo_account.has_key and seo_account.is_active else 0
    lines = [
        ("blueprint", 1, plan_in, 350 * pages + 600, False),
        ("design", 1 if (s.get("design_brief") or "").strip() else 0, 600, 300, False),
        ("seo_structure", seo_pages, 6000, 1500, False),  # DataForSEO itself is billed apart (~$0.002 a SERP)
        ("content", pages, page_in, page_out, batch),
        ("translation", pages * (len(locales) - 1), page_in + page_out, page_out, batch),
    ]
    rows, total = [], Decimal(0)
    for step, calls, tin, tout, is_batch in lines:
        usd = cost(snap["model"], tin * calls, tout * calls, batch=is_batch)
        total += usd
        rows.append(
            {
                "step": step,
                "calls": calls,
                "input_tokens": tin * calls,
                "output_tokens": tout * calls,
                "usd": str(usd),
                "batch": is_batch,
            }
        )
    cap = Decimal(s["budget_cap_usd"])
    return {
        "is_estimate": True,
        "counted_with_api": counted,
        "model": snap["model"],
        "logical_pages": pages,
        "locales": locales,
        "localized_urls": pages * len(locales),
        "page_mix": s["page_mix"],
        "mode": "batch" if batch else "sync",
        "steps": rows,
        "usd": str(total.quantize(Decimal("0.01"))),
        "budget_cap_usd": str(cap),
        "within_budget": total <= cap,
        "problems": problems,
    }


def start_run(spec: GenerationSpec, user, idempotency_key: str) -> GenerationRun:
    """A new run from the spec, or the same run again for the same key (a double click starts one run)."""
    existing = GenerationRun.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.spec_id != spec.pk:
            raise ValidationError("This idempotency key belongs to another site's run")
        return existing
    spec.full_clean()
    active = spec.site.ai_runs.exclude(
        status__in=[*GenerationRun.FINAL, R.DRAFT_READY, R.AWAITING_APPROVAL, R.READY_TO_DEPLOY]
    ).first()
    if active:
        raise ValidationError(f"Run #{active.pk} is still {active.get_status_display().lower()}")
    since = timezone.now() - timedelta(days=1)
    if spec.site.ai_runs.filter(created_at__gte=since).count() >= settings.AIGEN_RUNS_PER_SITE_PER_DAY:
        raise ValidationError(f"At most {settings.AIGEN_RUNS_PER_SITE_PER_DAY} runs per site a day")
    est = estimate(spec)
    if not est["within_budget"]:
        raise ValidationError(f"The estimate ${est['usd']} is over the budget cap ${est['budget_cap_usd']}")
    quota = claude_quota()
    if quota is not None and claude_month_spend() + Decimal(est["usd"]) > quota:
        raise ValidationError(
            f"The monthly Claude budget (${quota}) would be exceeded: "
            f"${claude_month_spend():.2f} spent, ${est['usd']} estimated"
        )
    try:
        with transaction.atomic():
            run = GenerationRun.objects.create(
                site=spec.site,
                spec=spec,
                snapshot=snapshot(spec),
                estimate=est,
                idempotency_key=idempotency_key,
                started_by=user,
            )
    except IntegrityError:
        return GenerationRun.objects.get(idempotency_key=idempotency_key)
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        run,
        actor=user,
        action="aigen_run_started",
        estimate_usd=est["usd"],
        pages=est["logical_pages"],
        locales=est["locales"],
        model=est["model"],
    )
    _launch(run, user)
    return run


def _launch(run: GenerationRun, user=None) -> None:
    job = create_job("aigen_run", run, user=user)
    GenerationRun.objects.filter(pk=run.pk).update(job=job)
    run.job = job
    enqueue_job(job, queue="generation")


# --- ledger ---------------------------------------------------------------------------------------------


def call(run: GenerationRun, request: Request, *, key: str, step: str, page=None, batch_id="") -> dict | None:
    """The validated-or-not answer for this key: from the ledger if it was already paid for, else from Claude."""
    done = UsageRecord.objects.filter(idempotency_key=key).first()
    if done is not None:
        return done.result
    completion = get_provider().complete_json(request)
    record(run, completion, key=key, step=step, page=page, batch_id=batch_id)
    return completion.data


def record(run, completion: Completion, *, key: str, step: str, page=None, batch_id="") -> None:
    u = completion.usage
    usd = cost(
        completion.model or run.snapshot["model"],
        u.input_tokens,
        u.output_tokens,
        u.cache_read_tokens,
        u.cache_write_tokens,
        batch=bool(batch_id),
    )
    try:
        with transaction.atomic():
            UsageRecord.objects.create(
                run=run,
                page=page,
                step=step,
                idempotency_key=key,
                model=completion.model or "",
                request_id=completion.request_id,
                batch_id=batch_id,
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cache_read_tokens=u.cache_read_tokens,
                cache_write_tokens=u.cache_write_tokens,
                cost_usd=usd,
                result=completion.data,
            )
    except IntegrityError:
        return  # recorded by an earlier attempt of the same call
    if run is not None:
        GenerationRun.objects.filter(pk=run.pk).update(
            cost_usd=F("cost_usd") + usd,
            input_tokens=F("input_tokens") + u.input_tokens,
            output_tokens=F("output_tokens") + u.output_tokens,
            cache_read_tokens=F("cache_read_tokens") + u.cache_read_tokens,
            cache_write_tokens=F("cache_write_tokens") + u.cache_write_tokens,
            retry_count=0,
        )


# --- requests -------------------------------------------------------------------------------------------


def _version(run, purpose: str) -> PromptVersion:
    return PromptVersion.objects.get(pk=run.snapshot["prompts"][purpose])


def _common(snap: dict) -> dict:
    s, b = snap["spec"], snap["brand"]
    return {
        "brand_name": s["brand_name"],
        "topic": s["topic"],
        "subtopics": ", ".join(s["subtopics"]),
        "audience": s["audience"],
        "countries": ", ".join(s["countries"]),
        "primary_locale": s["primary_locale"],
        "extra_locales": ", ".join(s["extra_locales"]),
        "content_policy": s["content_policy"],
        "forbidden_claims": s["forbidden_claims"],
        "facts": json.dumps(b["facts"], ensure_ascii=False) if b["facts"] else "none",
        "contacts": json.dumps(b["contacts"], ensure_ascii=False) if b["contacts"] else "none",
        "tone": s["tone"],
        "length": s["length"],
        "operator_notes": "",
    }


def keywords_brief(keywords: list[dict]) -> str:
    """The blueprint's part of the SEO work: share the operator's keywords out between the pages."""
    if not keywords:
        return ""
    listed = "\n".join(f"- {k['keyword']} ({k['volume'] if k.get('volume') is not None else '?'})" for k in keywords)
    return (
        "KEYWORDS (the operator's list, monthly search volume in brackets). In each page's \"keywords\" list the "
        "ones that page should rank for, written exactly as here; the first one is the page's primary keyword "
        "(its title, H1 and URL are built on it). A primary keyword belongs to one page only: two pages for one "
        "query compete with each other. Group close variants of one query on the same page; give the broad, "
        "high-volume keywords to the home and category pages and the specific ones to articles. About, contact "
        "and legal pages get no keywords. A keyword that fits no page may stay unused.\n" + listed
    )


def blueprint_request(snap: dict, version: PromptVersion, problems: list[str] | None = None) -> Request:
    s = snap["spec"]
    values = {
        **_common(snap),
        "mix": json.dumps(s["page_mix"]),
        "pages": s["page_target"],
        "seo": keywords_brief(s.get("keywords") or []),
    }
    if problems:
        values["operator_notes"] = (
            "Your previous plan was rejected by validation. Fix exactly these problems:\n- " + "\n- ".join(problems)
        )
    ctx = {
        "mix": s["page_mix"],
        "topic": s["topic"],
        "brand_name": s["brand_name"],
        "keywords": [k["keyword"] for k in s.get("keywords") or []],
    }
    return Request(
        kind="blueprint",
        model=snap["model"],
        system=version.system,
        prompt=prompts.fill(version.template, values),
        schema=BLUEPRINT_SCHEMA,
        effort="high",
        context=ctx,
    )


def page_values(snap: dict, plan: dict, locale: str, links: str = "", notes: str = "") -> dict:
    return {
        **_common(snap),
        "locale": locale,
        "page_type": plan.get("page_type", ""),
        "title": plan.get("title", ""),
        "intent": plan.get("intent", ""),
        "brief": plan.get("brief", ""),
        "outline": "; ".join(plan.get("outline") or []),
        "links": links,
        "operator_notes": notes,
    }


def page_request(run: GenerationRun, page: GeneratedPage, *, notes: str = "") -> Request | None:
    from apps.seo.services import brief, fake_context

    snap = run.snapshot
    primary = snap["spec"]["primary_locale"]
    plan = next((p for p in run.blueprint().data["pages"] if p["id"] == page.logical_id), {})
    if page.locale == primary:
        version = _version(run, "content")
        links = ", ".join(f"{q.title} ({q.path})" for q in run.pages.filter(locale=primary).exclude(pk=page.pk))
        values = {**page_values(snap, plan, page.locale, links, notes), "seo": brief(page)}
        ctx = {
            **plan,
            "locale": page.locale,
            "primary_locale": primary,
            "topic": snap["spec"]["topic"],
            "audience": snap["spec"]["audience"],
            "length": snap["spec"]["length"],
            "slug": page.slug,
            **fake_context(page),
        }
        return Request(
            kind="content",
            model=snap["model"],
            system=version.system,
            prompt=prompts.fill(version.template, values),
            schema=CONTENT_SCHEMA,
            max_tokens=settings.AIGEN_MAX_TOKENS,
            context=ctx,
        )
    source = run.pages.filter(logical_id=page.logical_id, locale=primary).select_related("current_revision").first()
    if source is None or source.current_revision is None:
        return None
    version = _version(run, "translation")
    values = {
        **_common(snap),
        "locale": page.locale,
        "source_locale": primary,
        "operator_notes": notes,
        "source": json.dumps(source.current_revision.content, ensure_ascii=False),
        "seo": brief(page),
    }
    ctx = {
        **plan,
        "title": source.current_revision.content["title"],
        "locale": page.locale,
        "primary_locale": primary,
        "topic": snap["spec"]["topic"],
        "length": snap["spec"]["length"],
        "slug": source.slug,
        **fake_context(page),
    }
    return Request(
        kind="translation",
        model=snap["model"],
        system=version.system,
        prompt=prompts.fill(version.template, values),
        schema=CONTENT_SCHEMA,
        max_tokens=settings.AIGEN_MAX_TOKENS,
        context=ctx,
    )


def page_key(run, page) -> str:
    return f"run{run.pk}:page{page.pk}:a{page.attempts}:r{page.revisions.count()}"


# --- the pipeline ---------------------------------------------------------------------------------------


def _run(ctx: StepContext) -> GenerationRun:
    return GenerationRun.objects.select_related("site__domain", "spec").get(pk=ctx.job.object_id)


def fail(run: GenerationRun, message: str) -> None:
    run.refresh_from_db()
    if run.status not in (R.FAILED, R.CANCELLED):
        GenerationRun.objects.filter(pk=run.pk).update(
            status=R.FAILED, error=message[:2000], finished_at=timezone.now()
        )


def cancel_now(run: GenerationRun) -> None:
    if run.batch_id:
        try:
            get_provider().cancel_batch(run.batch_id)
        except ProviderError as exc:
            log.warning("cancelling batch %s: %s", run.batch_id, exc)
        note = f"batch {run.batch_id} cancelled; requests it had already finished may still be billed"
        GenerationRun.objects.filter(pk=run.pk).update(batch_id="")
    else:
        note = ""
    run.pages.filter(status__in=[P.PLANNED, P.GENERATING]).update(status=P.PLANNED)
    if run.status != R.CANCELLED:
        run.transition(R.CANCELLED, error=note)


def guard(run: GenerationRun, next_cost: Decimal = Decimal(0)) -> None:
    run.refresh_from_db()
    if run.status in (R.CANCELLED, R.FAILED):
        raise Halt(run.status)
    if run.status == R.AWAITING_BLUEPRINT:
        raise Halt("waiting for the blueprint review")
    if run.status == R.AWAITING_STRUCTURE:
        raise Halt("waiting for the structure review")
    if run.cancel_requested:
        cancel_now(run)
        raise Halt("cancelled")
    if run.pause_requested:
        if run.status != R.PAUSED:
            run.transition(R.PAUSED)
        raise StepRetry("paused by an operator", countdown=settings.AIGEN_PAUSE_POLL)
    quota = claude_quota()
    if quota is not None and claude_month_spend() + next_cost > quota:
        if run.status != R.PAUSED_BUDGET:
            run.transition(
                R.PAUSED_BUDGET,
                error=f"The monthly Claude budget (${quota}) is used up; raise it in Costs or wait for the next month.",
            )
        raise StepRetry("monthly Claude budget reached", countdown=settings.AIGEN_PAUSE_POLL)
    cap = Decimal(run.snapshot["spec"]["budget_cap_usd"])
    if run.cost_usd + next_cost > cap:
        if run.status != R.PAUSED_BUDGET:
            run.transition(
                R.PAUSED_BUDGET,
                error=f"Spent ${run.cost_usd:.4f}; the next step would pass the ${cap} cap. Raise the cap to continue.",
            )
        raise StepRetry("budget cap reached", countdown=settings.AIGEN_PAUSE_POLL)


def _enter(run: GenerationRun, status: str) -> None:
    if run.status in (R.PAUSED, R.PAUSED_BUDGET):
        run.transition(R.QUEUED)
    if run.status != status:
        run.transition(status)


def step(status: str | None):
    """Wrap a pipeline step: halts end quietly, transient provider errors retry with backoff, the rest fail."""

    def deco(fn):
        def wrapped(ctx: StepContext):
            run = _run(ctx)
            try:
                guard(run)
                if status:
                    _enter(run, status)
                return fn(ctx, run) or {}
            except Halt as h:
                return {"halted": str(h)}
            except (StepRetry, RateLimited):
                raise
            except ProviderError as exc:
                if exc.transient:
                    GenerationRun.objects.filter(pk=run.pk).update(retry_count=F("retry_count") + 1)
                    run.refresh_from_db()
                    if run.retry_count <= settings.AIGEN_MAX_RETRIES:
                        raise StepRetry(str(exc), countdown=max(exc.retry_after, backoff(run.retry_count))) from exc
                fail(run, str(exc))
                raise
            except Exception as exc:
                fail(run, f"{fn.__name__}: {exc}")
                raise

        wrapped.__name__ = fn.__name__
        return wrapped

    return deco


def wait_for_a_slot(run: GenerationRun) -> None:
    """At most AIGEN_MAX_ACTIVE_RUNS write at once; the others wait their turn, oldest first."""
    busy = GenerationRun.objects.filter(status__in=[R.PLANNING, R.GENERATING]).exclude(pk=run.pk)
    ahead = GenerationRun.objects.filter(status=R.QUEUED, created_at__lt=run.created_at).exclude(pk=run.pk)
    if busy.count() + ahead.count() >= settings.AIGEN_MAX_ACTIVE_RUNS:
        raise StepRetry(f"queued: {busy.count()} running, {ahead.count()} ahead", countdown=settings.AIGEN_QUEUE_POLL)


@step(None)
def plan(ctx, run: GenerationRun):
    if run.status == R.QUEUED:
        wait_for_a_slot(run)
    latest = run.blueprint()
    if latest and not latest.data.get("_problems"):
        return {"blueprint": latest.version, "reused": True, **adapt_design(run)}
    _enter(run, R.PLANNING)
    version = _version(run, "blueprint")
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
            run=run, version=_next_blueprint(run), data={**(data or {}), "_problems": problems}
        )
        run.transition(R.AWAITING_BLUEPRINT, error="The plan failed validation: " + "; ".join(problems[:10]))
        raise Halt("blueprint needs review")
    SiteBlueprint.objects.create(run=run, version=_next_blueprint(run), data=data)
    if run.snapshot["spec"]["review_blueprint"]:
        run.transition(R.AWAITING_BLUEPRINT)
        raise Halt("waiting for the blueprint review")
    materialize_pages(run)
    return {"pages": len(data["pages"]), **adapt_design(run)}


def _next_blueprint(run) -> int:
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
    from apps.seo.keywords import normalize
    from apps.seo.models import PageSeo

    volumes = {k["keyword"].lower(): k.get("volume") for k in run.snapshot["spec"].get("keywords") or []}
    primary = run.snapshot["spec"]["primary_locale"]
    plan = {p["id"]: p.get("keywords") or [] for p in run.blueprint().data["pages"]}
    for page in run.pages.filter(locale=primary):
        wanted = plan.get(page.logical_id)
        if wanted:
            items = [{"keyword": k, "volume": volumes.get(k.lower()), "primary": i == 0} for i, k in enumerate(wanted)]
            PageSeo.objects.get_or_create(page=page, defaults={"keywords": normalize(items)})


def adapt_design(run: GenerationRun, *, again: bool = False, user=None) -> dict:
    """With the operator's design instructions, Claude designs the site: tokens, its own CSS for whatever they do
    not cover, header buttons, and a list of what it could not do. Without instructions the site keeps its Look.
    again=True designs anew (the spec's current instructions and the published prompt) and voids the release."""
    spec = run.snapshot["spec"]
    if again:
        current = GenerationSpec.objects.get(site=run.site)
        spec = {**spec, "design_brief": current.design_brief, "header_buttons": current.header_buttons}
    buttons = operator_buttons(spec.get("header_buttons"))
    brief = (spec.get("design_brief") or "").strip()
    if buttons:  # set by the operator: Claude styles them and never invents a link
        fixed = "; ".join(f"{b['label']} → {b['href']} ({b['variant']})" for b in buttons)
        brief = f"{brief or 'A clean design that suits the topic.'}\nHeader buttons (already set; style them): {fixed}"
    if not brief or (run.look_adaptations.exists() and not again):
        return {}
    guard(run, next_cost=cost(run.snapshot["model"], 3000, 4000))
    version = published_prompts()["design"] if again else _version(run, "design")
    revision = (run.look_adaptations.aggregate(n=Max("revision"))["n"] or 0) + 1
    req = Request(
        kind="design",
        model=run.snapshot["model"],
        system=version.system,
        prompt=prompts.fill(
            version.template,
            {
                **_common({**run.snapshot, "spec": spec}),
                "design_brief": brief,
                "classes": design_classes(run.snapshot["look_seed"]),
                "serp": serp_brief(run),
            },
        ),
        schema=design_schema(),
        max_tokens=8000,
        effort="low",
    )
    data = call(run, req, key=f"run{run.pk}:design:{revision - 1}", step="design") or {}
    design, problems, not_done = validate_design(data)
    design.pop("header_buttons", None)
    if buttons:
        design["header_buttons"] = buttons
    LookAdaptation.objects.create(run=run, revision=revision, tokens=design, problems=problems, not_done=not_done)
    if again:
        _void_release(run, "design changed", user)
        AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_redesign", revision=revision)
    return {"design_tokens": design, "design_rejected": problems, "design_not_done": not_done}


def operator_buttons(items) -> list[dict]:
    """The operator's header buttons as the builder takes them: the first one is the main action."""
    return [
        {"label": str(b["label"]).strip(), "href": str(b["href"]).strip(), "variant": "secondary" if i else "primary"}
        for i, b in enumerate(items or [])
    ]


def redesign(run: GenerationRun, user) -> dict:
    """The design again from the site's current design settings: only the design, the pages stay. A preview is
    built right away when the draft is ready, so the operator sees the result."""
    _editable(run)
    spec = GenerationSpec.objects.get(site=run.site)
    if not (spec.design_brief or "").strip() and not spec.header_buttons:
        raise ValidationError("Describe the design or add header buttons first")
    out = adapt_design(run, again=True, user=user)
    run.refresh_from_db()
    if run.status == R.DRAFT_READY:
        try:
            out["preview"] = build_preview(run, user).pk
        except ValidationError as exc:
            out["preview_error"] = exc.messages[0]
    return out


def design_classes(seed: str) -> str:
    """The site's own class names (they differ per site), for Claude's CSS to target."""
    from apps.builder.look import Look

    look = Look.from_seed(seed) if seed else Look.neutral()
    actions, button = button_classes(seed)
    roles = {**look.cls, "header buttons (wrapper)": actions, "header button": button}
    return "; ".join(f"{role}: .{name}" for role, name in roles.items()) + (
        f"; a button also has .{button}-primary or .{button}-secondary"
    )


def serp_brief(run: GenerationRun) -> str:
    """The top of the search results for the site's keywords: what the operator may want the design to match."""
    from apps.seo.models import SiteResearch

    research = SiteResearch.objects.filter(spec__site=run.site).first()
    rows = [r for r in (research.serp if research else []) if r.get("domain")][:10]
    return "\n".join(f"- {r['domain']}: {r.get('title') or ''}" for r in rows)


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
    """Turn an answer into the page's next revision; a bad answer counts as a failed attempt."""
    problems = ["The answer was not valid JSON"] if data is None else check_content(data)
    if problems:
        GeneratedPage.objects.filter(pk=page.pk).update(
            attempts=F("attempts") + 1, error="; ".join(problems)[:2000], status=P.PLANNED
        )
        page.refresh_from_db()
        if page.attempts >= settings.AIGEN_PAGE_ATTEMPTS:
            GeneratedPage.objects.filter(pk=page.pk).update(status=P.QA_FAILED)
        return False
    version = _version(run, "content" if page.locale == run.snapshot["spec"]["primary_locale"] else "translation")
    new_revision(
        page, data, author_kind=PageRevision.Author.AI, author=author, model=model, prompt_version=version, note=note
    )
    return True


@step(R.GENERATING)
def seo(ctx, run: GenerationRun):
    """For every page the plan gave keywords: SERP, competitors, structure (approved for the first draft)."""
    from apps.seo.services import prepare_run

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
            guard(run, next_cost=cost(run.snapshot["model"], 4000, OUTPUT_TOKENS[run.snapshot["spec"]["length"]]))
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
    per_page = cost(run.snapshot["model"], 4000, OUTPUT_TOKENS[run.snapshot["spec"]["length"]], batch=True)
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


# --- revisions and QA -----------------------------------------------------------------------------------


def new_revision(
    page: GeneratedPage,
    data: dict,
    *,
    author_kind: str,
    author=None,
    model: str = "",
    prompt_version=None,
    note: str = "",
    base=None,
) -> PageRevision:
    with transaction.atomic():
        page = GeneratedPage.objects.select_for_update().get(pk=page.pk)
        number = (page.revisions.aggregate(n=Max("number"))["n"] or 0) + 1
        rev = PageRevision.objects.create(
            page=page,
            number=number,
            content=data,
            author_kind=author_kind,
            author=author,
            model=model,
            prompt_version=prompt_version,
            base=base or page.current_revision,
            note=note,
        )
        page.current_revision = rev
        page.title = (data.get("title") or page.title)[:300]
        if page.page_type != "home" and page.locale != page.run.snapshot["spec"]["primary_locale"] and data.get("slug"):
            taken = set(page.run.pages.filter(locale=page.locale).exclude(pk=page.pk).values_list("slug", flat=True))
            taken |= RESERVED_SLUGS | {loc.lower() for loc in page.run.locales}
            page.slug = unique_slugs([(page.logical_id, data["slug"])], taken)[page.logical_id]
        page.status = P.DRAFT
        page.error = ""
        page.save()
    return rev


def qa_context(run: GenerationRun) -> dict:
    pages = [p for p in run.pages.select_related("current_revision") if p.current_revision_id]
    rows = [_page_row(p) for p in pages]
    paths = page_paths(rows, run.snapshot["spec"]["primary_locale"])
    return {
        "site": run.site,
        "spec": run.snapshot["spec"],
        "contacts": run.snapshot["brand"]["contacts"],
        "paths": set(paths.values()),
        "others": {p.pk: qa.shingles(qa.text_of(p.current_revision.content)) for p in pages},
        "by_locale": {p.pk: p.locale for p in pages},
    }


def qa_page(page: GeneratedPage, ctx: dict) -> dict:
    from apps.seo.models import PageSeo

    others = {k: v for k, v in ctx["others"].items() if ctx["by_locale"].get(k) == page.locale}
    issues = qa.check_page(page, page.current_revision.content, {**ctx, "others": others})
    result = {"score": qa.score(issues), "issues": [i.as_dict() for i in issues], "revision": page.current_revision_id}
    seo = PageSeo.objects.filter(page=page).first()
    if seo is not None and seo.keywords:
        from apps.seo import qa as seo_qa
        from apps.seo.services import target_words

        result["seo"] = seo_qa.check(
            page.current_revision.content, seo, locale=page.locale, slug=page.slug, target_words=target_words(seo)
        )
    status = page.status if page.is_approved else qa.verdict(issues, ctx["spec"]["quality_threshold"])
    GeneratedPage.objects.filter(pk=page.pk).update(qa=result, status=status)
    return result


def qa_run(run: GenerationRun) -> dict:
    ctx = qa_context(run)
    counts = {"pages": 0, "blockers": 0, "warnings": 0}
    for page in run.pages.select_related("current_revision", "run").filter(current_revision__isnull=False):
        result = qa_page(page, ctx)
        counts["pages"] += 1
        counts["blockers"] += sum(i["severity"] == "blocker" for i in result["issues"])
        counts["warnings"] += sum(i["severity"] == "warning" for i in result["issues"])
    return counts


# --- editorial actions ----------------------------------------------------------------------------------


def _void_release(run: GenerationRun, reason: str, user=None) -> None:
    """A change after a release was built or approved: that release can no longer be deployed."""
    voided = run.releases.filter(status__in=[SiteRelease.Status.BUILT, SiteRelease.Status.APPROVED])
    if voided.exists():
        voided.update(status=SiteRelease.Status.SUPERSEDED)
        AuditLog.record(AuditLog.Kind.APPROVAL, run, actor=user, action="aigen_release_voided", reason=reason)
    run.refresh_from_db()
    if run.status in (R.AWAITING_APPROVAL, R.READY_TO_DEPLOY, R.DEPLOYED):
        run.transition(R.DRAFT_READY)


def _editable(run: GenerationRun) -> None:
    if run.status in (R.CANCELLED, R.FAILED) or run.status in GenerationRun.ACTIVE:
        raise ValidationError(f"The run is {run.get_status_display().lower()}: pages cannot change now")


def edit_page(page: GeneratedPage, data: dict, user, *, base_revision: int | None) -> PageRevision:
    """An operator's edit = a new revision. `base_revision` must be the current one (optimistic lock)."""
    run = page.run
    _editable(run)
    if base_revision != page.current_revision_id:
        raise ValidationError("The page changed since you opened it: reload and edit the latest revision")
    problems = check_content(data)
    if problems:
        raise ValidationError(problems)
    rev = new_revision(page, data, author_kind=PageRevision.Author.OPERATOR, author=user, note="edited")
    AuditLog.record(AuditLog.Kind.CONFIG, page, actor=user, action="aigen_page_edited", revision=rev.pk)
    _void_release(run, f"page {page} edited", user)
    page.refresh_from_db()
    qa_page(page, qa_context(run))
    return rev


def regenerate(page: GeneratedPage, user, notes: str = ""):
    """Write the page again (a job, one at a time per page); the result is a new revision for review."""
    run = page.run
    _editable(run)
    with transaction.atomic():
        locked = GeneratedPage.objects.select_for_update().get(pk=page.pk)
        if locked.status == P.GENERATING:
            raise ValidationError("This page is being written already")
        locked.status = P.GENERATING
        locked.save(update_fields=["status", "updated_at"])
    job = create_job("aigen_regenerate", page, user=user, params={"notes": notes[:2000]})
    AuditLog.record(AuditLog.Kind.CONFIG, page, actor=user, action="aigen_page_regenerate", notes=notes[:500])
    enqueue_job(job, queue="generation")
    job.refresh_from_db()
    return job


def regenerate_step(ctx: StepContext):
    page = GeneratedPage.objects.select_related("run__site__domain").get(pk=ctx.job.object_id)
    run = page.run
    try:
        guard(run, next_cost=cost(run.snapshot["model"], 4000, OUTPUT_TOKENS[run.snapshot["spec"]["length"]]))
    except (StepRetry, Halt) as exc:
        GeneratedPage.objects.filter(pk=page.pk).update(status=P.DRAFT if page.current_revision_id else P.PLANNED)
        raise ValueError(f"Not regenerated: {exc}") from exc
    req = page_request(
        run,
        page,
        notes=f"Editor's notes for this version: {ctx.job.params.get('notes')}" if ctx.job.params.get("notes") else "",
    )
    if req is None:
        raise ValueError("The source page has no content to translate")
    try:
        data = call(run, req, key=f"{page_key(run, page)}:regen{ctx.job.pk}", step="regenerate", page=page)
    except ProviderError as exc:
        GeneratedPage.objects.filter(pk=page.pk).update(status=P.DRAFT if page.current_revision_id else P.PLANNED)
        if exc.transient:
            raise StepRetry(str(exc), countdown=max(exc.retry_after, 30)) from exc
        raise
    ok = accept(run, page, data, model=run.snapshot["model"], author=ctx.job.started_by, note="regenerated")
    if not ok:
        GeneratedPage.objects.filter(pk=page.pk).update(status=P.DRAFT if page.current_revision_id else P.PLANNED)
        raise ValueError("Claude's answer failed validation; the page keeps its previous revision")
    _void_release(run, f"page {page} regenerated", ctx.job.started_by)
    page.refresh_from_db()
    qa_page(page, qa_context(run))
    return {"revision": page.current_revision_id}


@register_pipeline("aigen_regenerate")
def aigen_regenerate_steps():
    return [("regenerate", regenerate_step)]


def approve_pages(pages_revisions: list[tuple[GeneratedPage, int]], user, notes: str = "") -> int:
    """Approve exactly these revisions. Each must still be the page's current one and have no blockers."""
    if not can_approve(user):
        raise PermissionDenied("You may not approve content")
    with transaction.atomic():
        for page, revision_id in pages_revisions:
            page = GeneratedPage.objects.select_for_update().select_related("run").get(pk=page.pk)
            _editable(page.run)
            if page.current_revision_id != revision_id:
                raise ValidationError(f"{page}: revision {revision_id} is not the current one")
            if page.qa.get("revision") != revision_id:
                raise ValidationError(f"{page}: QA has not checked this revision yet")
            if any(i["severity"] == "blocker" for i in page.qa.get("issues", [])):
                raise ValidationError(f"{page}: fix the blockers first")
            page.approved_revision_id = revision_id
            page.status = P.APPROVED
            page.save(update_fields=["approved_revision", "status", "updated_at"])
            EditorialApproval.objects.create(
                page=page,
                revision_id=revision_id,
                decision="approve",
                approver=user,
                notes=notes,
                content_hash=page.current_revision.content_hash,
            )
            AuditLog.record(
                AuditLog.Kind.APPROVAL, page, actor=user, action="aigen_page_approved", revision=revision_id
            )
    return len(pages_revisions)


def reject_page(page: GeneratedPage, user, notes: str = "") -> None:
    if not can_approve(user):
        raise PermissionDenied("You may not approve content")
    _editable(page.run)
    EditorialApproval.objects.create(
        page=page,
        revision=page.current_revision,
        decision="reject",
        approver=user,
        notes=notes,
        content_hash=page.current_revision.content_hash if page.current_revision else "",
    )
    page.approved_revision = None
    page.status = P.NEEDS_REVIEW
    page.save(update_fields=["approved_revision", "status", "updated_at"])
    AuditLog.record(AuditLog.Kind.APPROVAL, page, actor=user, action="aigen_page_rejected", notes=notes[:500])
    _void_release(page.run, f"page {page} rejected", user)


def save_blueprint(run: GenerationRun, data: dict, user) -> SiteBlueprint:
    """The operator's edit of the plan, while the run waits for the blueprint review."""
    if run.status != R.AWAITING_BLUEPRINT:
        raise ValidationError("The plan can be edited only while the run waits for its review")
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    try:
        data = check_blueprint(
            data,
            pages=run.snapshot["spec"]["page_target"],
            mix=run.snapshot["spec"]["page_mix"],
            keywords=run.snapshot["spec"].get("keywords"),
        )
    except BlueprintInvalid as exc:
        raise ValidationError(exc.problems) from exc
    reserve_locales(data, run.locales)
    bp = SiteBlueprint.objects.create(
        run=run, version=_next_blueprint(run), data=data, author_kind="operator", author=user
    )
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_blueprint_edited", version=bp.version)
    return bp


def continue_run(run: GenerationRun, user) -> GenerationRun:
    """After the blueprint review: research and write the pages. After the structure review: the structures are
    approved as they stand and the pages are written."""
    if run.status == R.AWAITING_STRUCTURE:
        from apps.seo.services import approve_structures

        n = approve_structures(run, user)
        run.transition(R.GENERATING)
        AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_structures_approved", pages=n)
        _launch(run, user)
        return run
    if run.status != R.AWAITING_BLUEPRINT:
        raise ValidationError("The run is not waiting for a review")
    if run.blueprint() is None or run.blueprint().data.get("_problems"):
        raise ValidationError("Save a valid plan first")
    materialize_pages(run)
    run.transition(R.GENERATING)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_blueprint_approved")
    _launch(run, user)
    return run


def pause(run: GenerationRun, user) -> None:
    if run.status not in GenerationRun.ACTIVE:
        raise ValidationError("Only a running generation can be paused")
    GenerationRun.objects.filter(pk=run.pk).update(pause_requested=True)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_run_paused")


def resume(run: GenerationRun, user, *, budget_cap: Decimal | None = None) -> None:
    run.refresh_from_db()
    if run.status not in (R.PAUSED, R.PAUSED_BUDGET, R.FAILED) and not run.pause_requested:
        raise ValidationError("The run is not paused")
    if budget_cap is not None:
        if budget_cap <= run.cost_usd:
            raise ValidationError(f"The new cap must be above what is spent (${run.cost_usd:.2f})")
        snap = run.snapshot
        snap["spec"]["budget_cap_usd"] = str(budget_cap)
        GenerationRun.objects.filter(pk=run.pk).update(snapshot=snap)
    GenerationRun.objects.filter(pk=run.pk).update(pause_requested=False, retry_count=0)
    if run.status in (R.PAUSED, R.PAUSED_BUDGET, R.FAILED):
        run.transition(R.QUEUED)
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        run,
        actor=user,
        action="aigen_run_resumed",
        budget_cap=str(budget_cap) if budget_cap else None,
    )
    from apps.core.jobs import reset_step
    from apps.core.models import Job

    job = run.job
    if job is None or job.status in (Job.Status.SUCCEEDED, Job.Status.CANCELLED):
        _launch(run, user)
    elif job.status == Job.Status.FAILED:
        reset_step(job)
        enqueue_job(job, queue="generation")
    elif settings.CELERY_TASK_ALWAYS_EAGER:  # WAITING: under Celery the scheduled retry picks it up
        enqueue_job(job, queue="generation")


def cancel(run: GenerationRun, user) -> None:
    if run.status in GenerationRun.FINAL:
        raise ValidationError("The run has finished already")
    GenerationRun.objects.filter(pk=run.pk).update(cancel_requested=True)
    run.refresh_from_db()
    if run.status not in GenerationRun.ACTIVE:  # nothing in flight will see the flag: cancel now
        cancel_now(run)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_run_cancelled")


# --- release: preview → approval → existing deploy -----------------------------------------------------


def _page_row(page: GeneratedPage, revision: PageRevision | None = None) -> dict:
    rev = revision or page.current_revision
    return {
        "logical_id": page.logical_id,
        "locale": page.locale,
        "page_type": page.page_type,
        "category_id": page.category_id,
        "slug": page.slug,
        "content": rev.content,
        "revision": rev.pk,
        "hash": rev.content_hash,
    }


def release_manifest(run: GenerationRun) -> dict:
    """What a release would contain now: every page with a current revision and no blockers. A locale without
    its home page is left out whole, so no published page links to a missing translation."""
    primary = run.snapshot["spec"]["primary_locale"]
    rows, excluded = [], []
    for page in run.pages.select_related("current_revision").order_by("position", "locale"):
        blockers = [i for i in page.qa.get("issues", []) if i["severity"] == "blocker"]
        if page.current_revision is None or blockers or page.qa.get("revision") != page.current_revision_id:
            excluded.append(
                {
                    "page": page.pk,
                    "logical_id": page.logical_id,
                    "locale": page.locale,
                    "why": "blockers" if blockers else "no checked content",
                }
            )
            continue
        rows.append(_page_row(page))
    homes = {r["locale"] for r in rows if r["page_type"] == "home"}
    for r in [r for r in rows if r["locale"] not in homes]:
        excluded.append({"logical_id": r["logical_id"], "locale": r["locale"], "why": "the locale has no home page"})
    rows = [r for r in rows if r["locale"] in homes]
    adaptation = run.look_adaptations.first()
    tokens = adaptation.tokens if adaptation else (run.snapshot["spec"].get("design_tokens") or {})
    blueprint = run.blueprint().data
    return {
        "builder": run.snapshot["spec"]["builder"],
        "primary_locale": primary,
        "locales": sorted(homes, key=lambda x: (x != primary, x)),
        "look_seed": run.snapshot["look_seed"],
        "tokens": tokens,
        "pages": [{k: r[k] for k in ("logical_id", "locale", "revision", "hash")} for r in rows],
        "navigation": blueprint.get("navigation") or [],
        "tagline": blueprint.get("tagline", ""),
        "excluded": excluded,
    }


def media_files(pages: list[dict]) -> dict[int, dict]:
    """Asset id → what the builder needs to copy and show it (attribution when the licence asks for it)."""
    from .models import MediaAsset

    ids = {m.get("asset") for p in pages for m in p["content"].get("media") or [] if isinstance(m, dict)}
    out = {}
    for a in MediaAsset.objects.filter(pk__in=ids):
        credit = a.attribution if a.license in (*a.NEEDS_ATTRIBUTION, a.License.STOCK) else ""
        out[a.pk] = {
            "path": a.path,
            "src": f"/media/{a.sha256[:16]}.{a.path.rsplit('.', 1)[-1]}",
            "width": a.width,
            "height": a.height,
            "attribution": credit,
        }
    return out


def release_media_problems(manifest: dict, site) -> list[str]:
    """Rights are checked again when a release is approved and when it is deployed: they can expire."""
    from .media import check_media

    revisions = PageRevision.objects.filter(pk__in=[p["revision"] for p in manifest["pages"]]).select_related("page")
    return [
        f"{r.page.logical_id} [{r.page.locale}]: {msg}"
        for r in revisions
        for sev, msg in check_media(r.content, site, r.page.locale)
        if sev == "blocker"
    ]


def build_input(run: GenerationRun, manifest: dict, built_on: str) -> dict:
    revisions = {
        r.pk: r
        for r in PageRevision.objects.filter(pk__in=[p["revision"] for p in manifest["pages"]]).select_related("page")
    }
    pages = [_page_row(revisions[p["revision"]].page, revisions[p["revision"]]) for p in manifest["pages"]]
    for row, entry in zip(pages, manifest["pages"], strict=True):
        if row["hash"] != entry["hash"]:
            raise ValidationError(f"Revision {entry['revision']} does not match the release")
        row["slug"] = entry.get("slug", row["slug"])
    s = run.snapshot["spec"]
    return {
        "brand": {
            "brand_name": s["brand_name"],
            "tagline": manifest["tagline"],
            "legal_disclosures": run.snapshot["brand"]["legal_disclosures"],
        },
        "look_seed": manifest["look_seed"],
        "tokens": manifest["tokens"],
        "primary_locale": manifest["primary_locale"],
        "base_url": run.snapshot["base_url"],
        "built_on": built_on,
        "since": run.snapshot["since"],
        "x_default": s["x_default"],
        "navigation": manifest["navigation"],
        "pages": pages,
        "media": media_files(pages),
        "schema": manifest.get("schema", False),
        "css_hash": manifest.get("css_hash", False),
    }


def _freeze_slugs(run: GenerationRun, manifest: dict) -> None:
    slugs = dict(run.pages.values_list("current_revision_id", "slug"))
    for entry in manifest["pages"]:
        entry["slug"] = slugs.get(entry["revision"], "")


def build_preview(run: GenerationRun, user) -> SiteRelease:
    if run.status not in (R.DRAFT_READY, R.AWAITING_APPROVAL, R.READY_TO_DEPLOY, R.DEPLOYED):
        raise ValidationError("Build a preview once the draft is ready")
    manifest = release_manifest(run)
    if not manifest["pages"] or manifest["primary_locale"] not in manifest["locales"]:
        raise ValidationError("Nothing to build: the primary locale's home page has no checked content")
    _freeze_slugs(run, manifest)
    manifest["built_on"] = date.today().isoformat()
    manifest["schema"] = True  # JSON-LD from the pages' own data; releases built before it stay byte-identical
    manifest["css_hash"] = True  # the stylesheet's URL changes with its content: no cache keeps an old design
    with transaction.atomic():
        number = (run.releases.aggregate(n=Max("number"))["n"] or 0) + 1
        out = Path(settings.AIGEN_PREVIEW_ROOT) / f"run{run.pk}" / f"r{number}"
        try:
            artifact = get_builder(manifest["builder"]).build(build_input(run, manifest, manifest["built_on"]), out)
        except BuilderUnavailable as exc:
            raise ValidationError(str(exc)) from exc
        audit = technical.audit(out, run.snapshot["base_url"])
        run.releases.filter(status__in=[SiteRelease.Status.BUILT, SiteRelease.Status.APPROVED]).update(
            status=SiteRelease.Status.SUPERSEDED
        )
        release = SiteRelease.objects.create(
            run=run,
            number=number,
            manifest=manifest,
            content_hash=content_hash(manifest["pages"]),
            build_path=str(out),
            build_files=artifact.files,
            problems=artifact.problems + [f"SEO: {e}" for e in audit["errors"]],
            seo_audit=audit,
        )
    if run.status in (R.READY_TO_DEPLOY, R.DEPLOYED):
        run.transition(R.DRAFT_READY)
    if run.status == R.DRAFT_READY:
        run.transition(R.AWAITING_APPROVAL)
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        run,
        actor=user,
        action="aigen_preview_built",
        release=number,
        pages=len(manifest["pages"]),
        problems=len(artifact.problems),
    )
    return release


def approve_release(release: SiteRelease, user, content_hash_seen: str, notes: str = "") -> SiteRelease:
    """Approve this exact release: the hash the approver saw, every page approved at the very same revision."""
    if not can_approve(user):
        raise PermissionDenied("You may not approve releases")
    run = release.run
    with transaction.atomic():
        release = SiteRelease.objects.select_for_update().get(pk=release.pk)
        if release.status != SiteRelease.Status.BUILT:
            raise ValidationError(f"Release {release.number} is {release.get_status_display().lower()}")
        if content_hash_seen != release.content_hash:
            raise ValidationError("The release changed since you looked at it: open the preview again")
        if release.problems:
            raise ValidationError(["The build has problems:", *release.problems[:10]])
        media = release_media_problems(release.manifest, run.site)
        if media:
            raise ValidationError(["Image rights:", *media[:10]])
        pages = {p.current_revision_id: p for p in run.pages.all()}
        for entry in release.manifest["pages"]:
            page = pages.get(entry["revision"])
            if page is None or page.approved_revision_id != entry["revision"]:
                raise ValidationError(f"{entry['logical_id']} [{entry['locale']}] is not approved at this revision")
        release.status = SiteRelease.Status.APPROVED
        release.approved_by, release.approved_at = user, timezone.now()
        release.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
        EditorialApproval.objects.create(
            release=release, decision="approve", approver=user, notes=notes, content_hash=release.content_hash
        )
    run.refresh_from_db()
    if run.status != R.READY_TO_DEPLOY:
        run.transition(R.READY_TO_DEPLOY)
    AuditLog.record(
        AuditLog.Kind.APPROVAL,
        run,
        actor=user,
        action="aigen_release_approved",
        release=release.number,
        content_hash=release.content_hash,
    )
    return release


def approved_release(site) -> SiteRelease | None:
    return (
        SiteRelease.objects.filter(
            run__site=site, status__in=[SiteRelease.Status.APPROVED, SiteRelease.Status.DEPLOYED]
        )
        .select_related("run")
        .order_by("-approved_at")
        .first()
    )


def deploy(run: GenerationRun, user):
    """Hand the approved release to the platform's own launch (first time) or redeploy job."""
    release = run.releases.filter(status=SiteRelease.Status.APPROVED).order_by("-number").first()
    if release is None:
        raise ValidationError("No approved release to deploy")
    site = run.site
    job_type = "redeploy_site" if site.server_id and site.current_release else "launch_site"
    job = create_job(job_type, site, user=user)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_deploy", release=release.number, job=job.pk)
    enqueue_job(job, queue="deploy" if job_type == "redeploy_site" else "provisioning")
    job.refresh_from_db()
    return job


def build_for_deploy(site, release_name: str):
    """Called by the deploy's build step for an AI site: rebuild the approved release, check it file by file."""
    from apps.builder.static_builder import BuildResult
    from apps.domains.models import domain_dir

    release = approved_release(site)
    if release is None:
        raise ValidationError("The AI site has no approved release: approve one in the AI Generator first")
    out = domain_dir(settings.BUILD_ROOT, site.domain.name) / release_name
    artifact = get_builder(release.manifest["builder"]).build(
        build_input(release.run, release.manifest, release.manifest["built_on"]), out
    )
    problems = list(artifact.problems) + release_media_problems(release.manifest, site)
    if artifact.files != release.build_files:
        changed = sorted(
            k
            for k in set(artifact.files) | set(release.build_files)
            if artifact.files.get(k) != release.build_files.get(k)
        )
        problems.append(f"The build differs from the approved preview: {', '.join(changed[:10])}")
    return BuildResult(release=release_name, path=out, files=sorted(artifact.files), problems=problems)


def on_activated(site, release_name: str) -> None:
    """The deploy switched the site to a release: mark the AI release and its pages published."""
    release = approved_release(site)
    if release is None or release.status == SiteRelease.Status.DEPLOYED and release.deployed_release == release_name:
        return
    SiteRelease.objects.filter(run__site=site, status=SiteRelease.Status.DEPLOYED).exclude(pk=release.pk).update(
        status=SiteRelease.Status.SUPERSEDED
    )
    release.status, release.deployed_release = SiteRelease.Status.DEPLOYED, release_name
    release.save(update_fields=["status", "deployed_release", "updated_at"])
    revisions = [p["revision"] for p in release.manifest["pages"]]
    GeneratedPage.objects.filter(
        run=release.run, current_revision_id__in=revisions, approved_revision_id__in=revisions
    ).update(status=P.PUBLISHED)
    run = release.run
    run.refresh_from_db()
    if run.status == R.READY_TO_DEPLOY:
        run.transition(R.DEPLOYED)


def has_generator(site) -> bool:
    return GenerationSpec.objects.filter(site=site).exists()


def site_queryset_with_ai(qs):
    return qs.annotate(has_ai=models.Exists(GenerationSpec.objects.filter(site=models.OuterRef("pk"))))
