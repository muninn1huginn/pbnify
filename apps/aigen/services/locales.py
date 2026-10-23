"""A language added to a site that is already written: every logical page once more in the new locale, translated
from the primary one by the run's own content step, then checked, approved, released and deployed like any page.
The primary locale's pages stay as they are; the build adds /<lang>/, the switcher, hreflang and the sitemap.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.core.models import AuditLog
from apps.seo.services import site_words

from ..models import GeneratedPage, GenerationRun, GenerationSpec
from ..runtime import R, claude_month_spend, claude_quota, cost, void_release
from ..validation import BCP47, RESERVED_SLUGS
from .prompting import output_tokens
from .runs import batch_mode, launch, published_prompts

MAX_LOCALES = 10
# A run in one of these has a draft to add to; the others are writing, waiting for a review or stopped.
OPEN = (R.DRAFT_READY, R.AWAITING_APPROVAL, R.READY_TO_DEPLOY, R.DEPLOYED)


def locale_estimate(run: GenerationRun, locale: str) -> dict:
    """What adding `locale` would cost, and why it cannot be added (problems), before anything is spent."""
    locale = (locale or "").strip()
    primary = run.snapshot["spec"]["primary_locale"]
    problems = []
    if not BCP47.match(locale):
        problems.append(f"Not a BCP 47 tag like pl-PL or de: {locale or '—'}")
    if locale.lower() in {loc.lower() for loc in run.locales}:
        problems.append(f"The site has {locale} already")
    if len(run.locales) >= MAX_LOCALES:
        problems.append(f"At most {MAX_LOCALES} languages per site")
    if run.status not in OPEN:
        problems.append(f"The draft is {run.get_status_display().lower()}: add a language once it is ready")
    if run.site.ai_runs.order_by("-created_at").first() != run:
        problems.append("A newer draft of this site exists: add the language there")
    prefix = locale.lower()
    if prefix in RESERVED_SLUGS or run.pages.filter(locale=primary, slug__iexact=prefix).exists():
        problems.append(f"/{prefix}/ is taken by a page of the site: rename that page first")
    pages = run.pages.filter(locale=primary).count()
    out = output_tokens(site_words(run.site))
    batch = batch_mode(run.snapshot, pages)
    usd = cost(run.snapshot["model"], (4000 + out) * pages, out * pages, batch=batch)
    cap = Decimal(run.snapshot["spec"]["budget_cap_usd"])
    quota = claude_quota()
    spent = claude_month_spend()
    if quota is not None and spent + usd > quota:
        problems.append(f"The monthly Claude budget (${quota}) would be exceeded: ${spent:.2f} spent, ${usd} estimated")
    return {
        "is_estimate": True,
        "locale": locale,
        "pages": pages,
        "mode": "batch" if batch else "sync",
        "usd": str(usd.quantize(Decimal("0.01"))),
        "spent_usd": str(run.cost_usd),
        "budget_cap_usd": str(max(cap, run.cost_usd + usd).quantize(Decimal("0.01"))),
        "problems": problems,
    }


def add_locale(run: GenerationRun, locale: str, user) -> GenerationRun:
    """Add `locale` to the run (and to the site's spec, for the drafts after it) and translate every page into it.
    The run's budget cap grows by the estimate when it would not cover it; the release in hand is voided."""
    locale = (locale or "").strip()
    est = locale_estimate(run, locale)
    if est["problems"]:
        raise ValidationError(est["problems"])
    primary = run.snapshot["spec"]["primary_locale"]
    with transaction.atomic():
        run = GenerationRun.objects.select_for_update().get(pk=run.pk)
        if run.status not in OPEN or run.pages.filter(locale__iexact=locale).exists():
            raise ValidationError(f"The site has {locale} already or the draft changed: reload it")
        snap = run.snapshot
        snap["spec"]["extra_locales"] = [*snap["spec"]["extra_locales"], locale]
        snap["spec"]["budget_cap_usd"] = est["budget_cap_usd"]
        snap["prompts"]["translation"] = published_prompts()["translation"].pk  # the new work, the current prompt
        GenerationRun.objects.filter(pk=run.pk).update(snapshot=snap)
        run.snapshot = snap
        GeneratedPage.objects.bulk_create(
            GeneratedPage(
                run=run,
                site=run.site,
                logical_id=p.logical_id,
                locale=locale,
                page_type=p.page_type,
                category_id=p.category_id,
                slug=p.slug,  # the translation names its own
                title=p.title,
                brief=p.brief,
                position=p.position,
            )
            for p in run.pages.filter(locale=primary).order_by("position")
        )
        spec = GenerationSpec.objects.select_for_update().get(pk=run.spec_id)
        if locale not in spec.extra_locales and locale != spec.primary_locale:
            spec.extra_locales = [*spec.extra_locales, locale]
            spec.save(update_fields=["extra_locales", "updated_at"])
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        run,
        actor=user,
        action="aigen_locale_added",
        locale=locale,
        pages=est["pages"],
        estimate_usd=est["usd"],
        budget_cap_usd=est["budget_cap_usd"],
    )
    void_release(run, f"language {locale} added", user)
    run.transition(R.GENERATING)
    launch(run, user, job_type="aigen_translate")
    run.refresh_from_db()
    return run
