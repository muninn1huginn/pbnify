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
from ..runtime import P, R, claude_month_spend, claude_quota, cost, void_release
from ..validation import BCP47, RESERVED_SLUGS
from . import layout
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


# --- one page into the site's other languages -----------------------------------------------------------------------
def _page_locales(page: GeneratedPage) -> tuple[list[str], list[str]]:
    """(the site's languages the page is not in yet or has no text in, those it has a text in)."""
    run = page.run
    rows = {p.locale: p for p in run.pages.filter(logical_id=page.logical_id)}
    others = [loc for loc in run.locales if loc != page.locale]
    have = [loc for loc in others if loc in rows and rows[loc].current_revision_id]
    return [loc for loc in others if loc not in have], have


def translation_estimate(run: GenerationRun, locales: list[str], missing: list[str], content: dict) -> dict:
    """What translating a page (its `content`, of the main language) into `locales` would cost, and what in the run
    or the languages stops it; `missing`: the languages the page lacks."""
    locales = [loc for loc in dict.fromkeys(locales or []) if isinstance(loc, str)]
    problems = []
    if not locales:
        problems.append("Choose a language")
    if wrong := [loc for loc in locales if loc not in missing]:
        problems.append(f"Not a language this page lacks: {', '.join(wrong)} (the site's: {', '.join(missing) or '—'})")
    if run.status not in OPEN:
        problems.append(f"The draft is {run.get_status_display().lower()}: translate once it is ready")
    if run.site.ai_runs.order_by("-created_at").first() != run:
        problems.append("A newer draft of this site exists: translate there")
    out = output_tokens(layout.words(content))
    usd = cost(run.snapshot["model"], (4000 + out) * len(locales), out * len(locales))
    quota, spent = claude_quota(), claude_month_spend()
    if quota is not None and spent + usd > quota:
        problems.append(f"The monthly Claude budget (${quota}) would be exceeded: ${spent:.2f} spent, ${usd} estimated")
    cap = Decimal(run.snapshot["spec"]["budget_cap_usd"])
    return {"is_estimate": True, "locales": locales, "missing": missing,
            "usd": str(usd.quantize(Decimal("0.01"))), "spent_usd": str(run.cost_usd),
            "budget_cap_usd": str(max(cap, run.cost_usd + usd).quantize(Decimal("0.01"))),
            "problems": problems}  # fmt: skip


def page_translation_estimate(page: GeneratedPage, locales: list[str]) -> dict:
    """translation_estimate() of a page, and what in the page stops it."""
    run = page.run
    missing, have = _page_locales(page)
    problems = []
    if page.locale != run.snapshot["spec"]["primary_locale"]:
        problems.append("A page is translated from the site's main language")
    if page.current_revision_id is None:
        problems.append("The page has no text yet")
    if page.archived_at:
        problems.append("The page is archived")
    content = page.current_revision.content if page.current_revision_id else {}
    est = translation_estimate(run, locales, missing, content)
    return {**est, "translated": have, "problems": problems + est["problems"]}


def translate_page(page: GeneratedPage, locales: list[str], user) -> GenerationRun:
    """The page (of the main language) translated into `locales`, the site's languages it lacks: its rows there,
    written by the run's translation step (services.layout keeps a designed page's layout), then checked, approved
    and released as any page. The run's budget cap grows by the estimate when it would not cover it."""
    est = page_translation_estimate(page, locales)
    if est["problems"]:
        raise ValidationError(est["problems"])
    with transaction.atomic():
        run = GenerationRun.objects.select_for_update().get(pk=page.run_id)
        if run.status not in OPEN:
            raise ValidationError("The draft changed: reload it")
        snap = run.snapshot
        snap["spec"]["budget_cap_usd"] = est["budget_cap_usd"]
        GenerationRun.objects.filter(pk=run.pk).update(snapshot=snap)
        run.snapshot = snap
        rows = {p.locale: p for p in run.pages.filter(logical_id=page.logical_id, locale__in=est["locales"])}
        for locale in est["locales"]:
            if locale in rows:  # there, never written (or given up on): written again
                GeneratedPage.objects.filter(pk=rows[locale].pk).update(attempts=0, error="", status=P.PLANNED)
            else:
                GeneratedPage.objects.create(run=run, site=run.site, logical_id=page.logical_id, locale=locale,
                                             page_type=page.page_type, category_id=page.category_id, slug=page.slug,
                                             title=page.title, brief=page.brief, position=page.position)  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="aigen_page_translated", page=page.pk,
                    locales=est["locales"], estimate_usd=est["usd"])  # fmt: skip
    void_release(run, f"page {page.logical_id} translated into {', '.join(est['locales'])}", user)
    run.transition(R.GENERATING)
    launch(run, user, job_type="aigen_translate")
    run.refresh_from_db()
    return run
