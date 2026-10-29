"""SEO of AI Generator pages: the DataForSEO account (admins) and each page's keywords → competitors → structure →
FAQ work. Pages are reached through the sites the user may see, like the rest of the AI Generator API."""

from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response

from apps.aigen.models import GeneratedPage, GenerationSpec
from apps.core.models import AuditLog
from apps.projects.access import sites_for
from apps.seo import dataforseo, headings, services, tfidf
from apps.seo import keywords as kw
from apps.seo.models import DataForSeoAccount, PageSeo, SiteResearch
from apps.seo.text import lang_of

from .aigen import _guarded
from .common import bad, visible_site
from .permissions import Heavy, IsAdmin

# --- Settings → DataForSEO -----------------------------------------------------------------------------


def _account(account: DataForSeoAccount) -> dict:
    return {
        "has_key": account.has_key,
        "login": account.login_hint(),
        "is_active": account.is_active,
        "last_check": account.last_check,
        "updated_at": account.updated_at,
    }


@api_view(["GET", "PUT"])
@permission_classes([IsAdmin])
def dataforseo_settings(request):
    """The API password is write-only; the login is shown so admins know which account it is."""
    account = DataForSeoAccount.current()
    if request.method == "PUT":
        changed = []
        login = str(request.data.get("login") or "").strip()
        password = str(request.data.get("password") or "").strip()
        if login or password:
            if not (login and password):
                return bad({"password": ["Both the API login and the API password"]})
            account.credentials, account.last_check = {"login": login, "password": password}, {}
            changed.append("credentials")
        if request.data.get("remove_key"):
            account.credentials, account.last_check = {}, {}
            changed.append("credentials_removed")
        if "is_active" in request.data:
            account.is_active = bool(request.data["is_active"])
            changed.append("is_active")
        account.save()
        AuditLog.record(AuditLog.Kind.CONFIG, account, actor=request.user, action="dataforseo_updated", fields=changed)
    return Response(_account(account))


@api_view(["POST"])
@permission_classes([IsAdmin])
@throttle_classes([Heavy])
def dataforseo_check(request):
    """A free call (the account's balance) that proves the login and password work."""
    account = DataForSeoAccount.current()
    result = {"checked_at": timezone.now().isoformat()}
    try:
        info = dataforseo.balance()
        result.update(ok=True, balance=info["balance"], login=info["login"])
    except dataforseo.SeoProviderError as exc:
        result.update(ok=False, error=str(exc)[:300])
    account.last_check = result
    account.save(update_fields=["last_check", "updated_at"])
    return Response(_account(account))


# --- a page's SEO ---------------------------------------------------------------------------------------


def _page(request, pk) -> GeneratedPage:
    return get_object_or_404(
        GeneratedPage.objects.filter(site__in=sites_for(request.user)).select_related(
            "run__site__domain", "current_revision"
        ),
        pk=pk,
    )


def engine_json(r) -> dict:
    """The search engine, the analysis' extras and what both a site's and a page's research return."""
    terms = r.terms or {}
    return {
        "location_code": r.location_code,
        "location_name": r.location_name,
        "language_code": r.language_code,
        "device": r.device,
        "se_domain": r.se_domain,
        "languages": dataforseo.LANGUAGES,
        "term_plan": r.term_plan,
        "excluded_terms": r.excluded_terms,
        "targets": terms.get("targets") or {},
        "groups": terms.get("groups") or [],
        "docs": terms.get("docs") or [],
        "progress": {
            "total": len(r.selected_urls),
            "done": len(r.competitors),
            "failed": sum(1 for c in r.competitors if c.get("error")),
        },
        "depth": settings.SEO_SERP_DEPTH,
    }


INFO = ("competitors", "median_words", "background")


def seo_json(seo: PageSeo) -> dict:
    page = seo.page
    target = services.target_words(seo)
    terms = (seo.terms or {}).get("terms", [])
    text = ""
    if page.current_revision_id:
        from apps.seo.qa import text_parts

        body, _, faq = text_parts(page.current_revision.content)
        text = f"{body}\n{faq}"
    lang = seo.language_code or lang_of(page.locale)
    rows = tfidf.mentions(terms, text, lang, target, seo.term_plan)
    readable = sum(1 for c in seo.competitors if not c.get("error"))
    return {
        **engine_json(seo),
        "missing_sections": headings.missing((seo.terms or {}).get("groups") or [], seo.structure, lang, readable),
        "page": page.pk,
        "state": seo.state,
        "error": seo.error,
        "job": seo.job_id,
        "keywords": seo.keywords,
        "primary": seo.primary,
        "location_code": seo.location_code,
        "language_code": seo.language_code,
        "serp": seo.serp,
        "selected_urls": seo.selected_urls,
        "competitors": seo.competitors,
        "terms": rows,
        "terms_info": {k: v for k, v in (seo.terms or {}).items() if k in INFO},
        "term_score": tfidf.coverage_score(rows) if rows and text else None,
        "structure": seo.structure,
        "structure_approved": seo.structure_approved,
        "structure_approved_at": seo.structure_approved_at,
        "structure_approved_by": getattr(seo.structure_approved_by, "username", None),
        "questions": seo.questions,
        "selected_questions": seo.selected_questions,
        "target_words": seo.target_words,
        "target_words_effective": target,
        "cost_usd": str(seo.cost_usd),
        "qa": page.qa.get("seo") if page.qa.get("revision") == page.current_revision_id else None,
        "max_competitors": settings.SEO_MAX_COMPETITORS,
        "dataforseo": DataForSeoAccount.current().has_key,
    }


@api_view(["GET", "PUT"])
def page_seo(request, pk):
    page = _page(request, pk)
    seo = services.of(page)
    if request.method == "GET":
        return Response(seo_json(seo))
    data = request.data if isinstance(request.data, dict) else {}
    return _guarded(lambda: Response(seo_json(services.update(seo, data, request.user))))


@api_view(["POST"])
def page_seo_start(request, pk, stage):
    page = _page(request, pk)
    seo = services.of(page)

    def do():
        services.start(seo, stage, request.user)
        seo.refresh_from_db()
        return Response(seo_json(seo))

    return _guarded(do)


@api_view(["POST"])
def parse_keywords(request):
    """{text} (pasted lines, a CSV's content) or a CSV upload → [{keyword, volume}]; nothing is stored.
    The wizard (the site's list) and a page's SEO tab both use it."""
    upload = request.FILES.get("file")
    if upload is not None and upload.size > 1_000_000:
        return bad("The file is over 1 MB")
    try:
        text = upload.read().decode("utf-8-sig") if upload else str(request.data.get("text") or "")
    except UnicodeDecodeError:
        return bad("The file must be UTF-8 CSV")
    return Response(kw.parse(text)[: kw.MAX_SITE_KEYWORDS])


# --- a site's research, before generation ---------------------------------------------------------------


def research_json(research: SiteResearch) -> dict:
    terms = (research.terms or {}).get("terms", [])
    target = (research.terms or {}).get("median_words") or 800
    return {
        **engine_json(research),
        "state": research.state,
        "error": research.error,
        "job": research.job_id,
        "keywords": research.keywords,
        "countries": research.countries,
        "locale": research.locale,
        "serp": research.serp,
        "selected_urls": research.selected_urls,
        "competitors": research.competitors,
        "terms": tfidf.mentions(
            terms, "", research.language_code or lang_of(research.locale), target, research.term_plan
        ),
        "terms_info": {k: v for k, v in (research.terms or {}).items() if k in INFO},
        "questions": research.questions,
        "selected_questions": research.selected_questions,
        "cost_usd": str(research.cost_usd),
        "max_competitors": settings.SEO_MAX_COMPETITORS,
        "dataforseo": DataForSeoAccount.current().has_key,
    }


def _research(request, site_id) -> SiteResearch:
    spec = get_object_or_404(GenerationSpec, site=visible_site(request, site_id))
    return services.research_of(spec)


@api_view(["GET", "PUT"])
def site_research(request, site_id):
    research = _research(request, site_id)
    if request.method == "GET":
        return Response(research_json(research))
    data = request.data if isinstance(request.data, dict) else {}
    return _guarded(lambda: Response(research_json(services.update(research, data, request.user))))


@api_view(["POST"])
def site_research_start(request, site_id, stage):
    research = _research(request, site_id)

    def do():
        services.start(research, stage, request.user)
        research.refresh_from_db()
        return Response(research_json(research))

    return _guarded(do)


@api_view(["GET"])
def locations(request):
    """?q= → Google's countries, regions and cities whose name contains it (loaded from DataForSEO once)."""
    q = str(request.query_params.get("q") or "").strip()
    if len(q) < 2:
        return Response([])
    try:
        return Response(dataforseo.search_locations(q[:100]))
    except dataforseo.SeoProviderError as exc:
        return bad(str(exc), 503)
