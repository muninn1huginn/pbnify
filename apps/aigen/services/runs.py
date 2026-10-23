"""From the site's settings to a run: the snapshot a run keeps (settings, prompts, model), the cost estimate
before it starts, and starting it once per idempotency key.
"""

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.core.tasks import enqueue_job
from apps.projects.access import is_admin
from apps.seo.models import DataForSeoAccount
from apps.seo.services import site_words

from .. import prompts
from ..models import (
    GenerationRun,
    GenerationSpec,
    PromptPreset,
    PromptVersion,
)
from ..providers import ProviderError, Request, get_provider
from ..runtime import R, claude_month_spend, claude_quota, cost
from ..validation import (
    CONTENT_SCHEMA,
    default_mix,
    validate_spec,
)
from .prompting import blueprint_request, output_tokens, page_values


def can_approve(user) -> bool:
    return is_admin(user) or bool(user and user.is_authenticated and user.has_perm("aigen.approve_content"))


def published_prompts() -> dict[str, PromptVersion]:
    out = {}
    for preset in PromptPreset.objects.filter(is_active=True).exclude(purpose__startswith="link_"):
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
    page_out = output_tokens(site_words(spec.site))
    batch = batch_mode(snap, pages * len(locales))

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
    launch(run, user)
    return run


def launch(run: GenerationRun, user=None, *, job_type: str = "aigen_run") -> None:
    job = create_job(job_type, run, user=user)
    GenerationRun.objects.filter(pk=run.pk).update(job=job)
    run.job = job
    enqueue_job(job, queue="generation")
