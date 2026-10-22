"""A page's new revision (written by Claude or an operator) and its QA: editorial checks and, for a page with
keywords, the SEO checks.
"""

from types import SimpleNamespace

from django.db import transaction
from django.db.models import Max

from apps.seo import qa as seo_qa
from apps.seo.models import PageSeo
from apps.seo.services import site_terms, site_words, target_words

from .. import qa
from ..builder import page_paths
from ..models import (
    GeneratedPage,
    GenerationRun,
    PageRevision,
)
from ..runtime import P
from ..validation import (
    RESERVED_SLUGS,
    unique_slugs,
)
from .prompting import page_words
from .release import page_row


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
    rows = [page_row(p) for p in pages]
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

    others = {k: v for k, v in ctx["others"].items() if ctx["by_locale"].get(k) == page.locale}
    issues = qa.check_page(page, page.current_revision.content, {**ctx, "others": others, "words": page_words(page)})
    result = {"score": qa.score(issues), "issues": [i.as_dict() for i in issues], "revision": page.current_revision_id}
    seo = PageSeo.objects.filter(page=page).first()
    if seo is not None and seo.keywords:
        result["seo"] = seo_qa.check(
            page.current_revision.content, seo, locale=page.locale, slug=page.slug, target_words=target_words(seo)
        )
    elif research := site_terms(page):  # written to the site's terms: checked against them, without keywords
        terms_only = SimpleNamespace(
            keywords=[],
            terms=research.terms,
            term_plan=research.term_plan,
            excluded_terms=research.excluded_terms,
            structure=[],
            structure_approved=False,
            selected_questions=[],
        )
        result["seo"] = seo_qa.check(
            page.current_revision.content,
            terms_only,
            locale=page.locale,
            slug=page.slug,
            target_words=site_words(page.site),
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
