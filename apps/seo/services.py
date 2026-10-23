"""SEO work for AI Generator sites and pages, step by step, each step started by the operator: the site's
research in the wizard before anything is generated, then each page's on its SEO tab.

1. keywords (typed, pasted, CSV) with their volumes; a page's have one primary;
2. "Analyze competitors": Google's top 10 of every keyword (DataForSEO), merged into one list without repeated
   URLs, each with the keywords it was found for; People also ask, without repeats;
3. the operator picks up to 10 competitors; only those are read: H1–H4, main text, words, then TF-IDF;
4. "Generate structure": Claude plans the page's H1–H4 from all the keywords and the competitors' headings;
   the operator edits and approves it;
5. the operator picks FAQ questions; "Generate text" is the page's regenerate, with the SEO brief in the prompt.

Steps 2–4 run as a job ("seo_site" before generation, "seo_page" for a page; queue "generation") with the
stage in its params; the run's own SEO step does the same for every page. Nothing here
publishes or changes a page revision.
"""

import logging
import re
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import F
from django.utils import timezone

from apps.aigen import prompts
from apps.aigen import runtime as aigen
from apps.aigen.models import GenerationRun, PromptPreset, PromptVersion
from apps.aigen.providers import ProviderError, Request
from apps.aigen.runtime import Halt, ensure_editable
from apps.core.jobs import StepContext, StepRetry, create_job, register_pipeline
from apps.core.models import AuditLog
from apps.core.paid import PaidOperationBlocked
from apps.core.ratelimit import RateLimited
from apps.core.tasks import enqueue_job
from apps.costs import charges

from . import dataforseo, fetch, headings, readability, tfidf
from . import keywords as kw
from .models import CompetitorPage, DataForSeoAccount, PageSeo, Research, SeoLocation, SerpResult, SiteResearch
from .text import Tokens, lang_of, phrase_key, words

log = logging.getLogger(__name__)
S = PageSeo.State
MAX_HEADINGS = 80
STRUCTURE_SCHEMA = {
    "type": "object",
    "properties": {
        "headings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "level": {"type": "integer", "description": "1 for the H1, else 2, 3 or 4"},
                    "text": {"type": "string"},
                },
                "required": ["level", "text"],
                "additionalProperties": False,
            },
        },
        "notes": {"type": "string"},
    },
    "required": ["headings", "notes"],
    "additionalProperties": False,
}


def _save(seo: Research, **fields) -> None:
    type(seo).objects.filter(pk=seo.pk).update(**fields)


def settle(seo: Research) -> Research:
    """A stage whose job ended without saying so (a lost worker, a cancelled job) frees the research again
    instead of leaving it busy for ever."""
    from apps.core.models import Job

    ended = (Job.Status.SUCCEEDED, Job.Status.FAILED, Job.Status.CANCELLED)
    if seo.state != S.IDLE and (seo.job is None or seo.job.status in ended):
        error = seo.error or (f"Interrupted: {seo.job.error}" if seo.job and seo.job.error else "Interrupted")
        _save(seo, state=S.IDLE, error=error[:2000])
        seo.state, seo.error = S.IDLE, error
    return seo


def of(page) -> PageSeo:
    """The page's SEO state."""
    return settle(PageSeo.objects.select_related("job").get_or_create(page=page)[0])


def research_of(spec) -> SiteResearch:
    """The site's research, before generation."""
    return settle(SiteResearch.objects.select_related("job", "spec__site__domain").get_or_create(spec=spec)[0])


def _target(seo: Research):
    """What the audit log names: the page, or the site's spec."""
    return seo.page if isinstance(seo, PageSeo) else seo.spec


# --- what the operator changes --------------------------------------------------------------------------


def clean_structure(items) -> list[dict]:
    """[{level, text}]: levels 1–4, exactly one H1 and it comes first, no level skipped."""
    if not isinstance(items, list) or len(items) > MAX_HEADINGS:
        raise ValidationError(f"structure: a list of up to {MAX_HEADINGS} headings {{level, text}}")
    out = []
    for item in items:
        if not isinstance(item, dict) or item.get("level") not in (1, 2, 3, 4):
            raise ValidationError("structure: every heading has a level 1–4 and a text")
        text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()[:300]
        if text:
            out.append({"level": item["level"], "text": text})
    if out and (out[0]["level"] != 1 or sum(h["level"] == 1 for h in out) != 1):
        raise ValidationError("structure: exactly one H1, and it comes first")
    for a, b in zip(out, out[1:], strict=False):
        if b["level"] - a["level"] > 1:
            raise ValidationError(f"structure: “{b['text']}” skips a level after “{a['text']}”")
    return out


def repair_structure(items: list[dict], title: str) -> list[dict]:
    """Claude's structure made valid instead of refused: one H1 first, extra H1s become H2, no skipped level."""
    out = []
    for h in items:
        level = h.get("level") if h.get("level") in (1, 2, 3, 4) else 2
        text = re.sub(r"\s+", " ", str(h.get("text") or "")).strip()[:300]
        if not text:
            continue
        if level == 1 and out:
            level = 2
        if out and level - out[-1]["level"] > 1:
            level = out[-1]["level"] + 1
        if not out and level != 1:
            out.append({"level": 1, "text": title})
            level = 2
        out.append({"level": level, "text": text})
    return out[:MAX_HEADINGS]


PAGE_ONLY = ("keywords", "structure", "approve_structure", "target_words")
LANGUAGE = re.compile(r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")
GOOGLE_DOMAIN = re.compile(r"^google(\.[a-z]{2,3}){1,2}$")
MANUAL_URLS = 20


def update(seo: Research, data: dict, user) -> Research:
    """Chosen competitors and questions; for a page also its keywords, structure (and its approval) and length.
    A site's keywords are the spec's."""
    if seo.state != S.IDLE:
        raise ValidationError(f"Wait: {seo.get_state_display().lower()}")
    if isinstance(seo, SiteResearch) and any(k in data for k in PAGE_ONLY):
        raise ValidationError("A site's research has only competitors and questions to choose")
    changed = []
    if "keywords" in data:
        try:
            seo.keywords = kw.normalize(data["keywords"])
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        changed.append("keywords")
    if "location_code" in data:
        code = data["location_code"]
        if code in (None, ""):
            seo.location_code, seo.location_name = None, ""
        else:
            found = SeoLocation.objects.filter(code=code).first()
            if found is None:
                raise ValidationError("location: pick one from the search")
            seo.location_code, seo.location_name = found.code, found.name
        changed.append("location")
    if "language_code" in data:
        lang = str(data["language_code"] or "")
        if lang and not LANGUAGE.match(lang):
            raise ValidationError("language: a code like uk, en or pt-BR")
        seo.language_code = lang
        changed.append("language")
    if "device" in data:
        if data["device"] not in ("desktop", "mobile"):
            raise ValidationError("device: desktop or mobile")
        seo.device = data["device"]
        changed.append("device")
    if "se_domain" in data:
        domain = str(data["se_domain"] or "").strip().lower()
        if domain and not GOOGLE_DOMAIN.match(domain):
            raise ValidationError("Google domain: like google.com.ua, or empty")
        seo.se_domain = domain
        changed.append("se_domain")
    if data.get("add_urls"):
        added = []
        for raw in data["add_urls"] if isinstance(data["add_urls"], list) else []:
            url = canonical_url(str(raw))
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or len(url) > 2000:
                raise ValidationError(f"Not a page address: {raw}")
            if url not in {c["url"] for c in seo.serp} and url not in added:
                added.append(url)
        if len([c for c in seo.serp if c.get("manual")]) + len(added) > MANUAL_URLS:
            raise ValidationError(f"At most {MANUAL_URLS} URLs of your own")
        seo.serp = seo.serp + [
            {"url": u, "domain": urlsplit(u).hostname, "title": "", "description": "", "position": None,
             "keywords": [], "manual": True}
            for u in added
        ]  # fmt: skip
        changed.append("add_urls")
    if "term_plan" in data:
        plan = data["term_plan"]
        keys = {t["key"] for t in (seo.terms or {}).get("terms", [])}
        if not isinstance(plan, dict) or not all(
            k in keys and isinstance(v, int) and 0 <= v <= 500 for k, v in plan.items()
        ):
            raise ValidationError("term_plan: {term: how many times, 0–500} for the analysed terms")
        seo.term_plan = plan
        changed.append("term_plan")
    if "excluded_terms" in data:
        excluded = data["excluded_terms"]
        if not isinstance(excluded, list) or not all(isinstance(k, str) and len(k) < 200 for k in excluded):
            raise ValidationError("excluded_terms: a list of terms")
        seo.excluded_terms = list(dict.fromkeys(excluded))[:500]
        changed.append("excluded_terms")
    if "selected_urls" in data:
        urls = data["selected_urls"]
        known = {c["url"] for c in seo.serp}
        if not isinstance(urls, list) or not all(isinstance(u, str) and u in known for u in urls):
            raise ValidationError("selected_urls: URLs from the competitors' list")
        if len(urls) > settings.SEO_MAX_COMPETITORS:
            raise ValidationError(f"selected_urls: at most {settings.SEO_MAX_COMPETITORS} competitors")
        seo.selected_urls = list(dict.fromkeys(urls))
        changed.append("selected_urls")
    if "structure" in data:
        structure = clean_structure(data["structure"])
        if structure != seo.structure:
            seo.structure, seo.structure_approved_at, seo.structure_approved_by = structure, None, None
            changed.append("structure")
    if data.get("approve_structure") is not None:
        if data["approve_structure"]:
            if not seo.structure:
                raise ValidationError("There is no structure to approve")
            seo.structure_approved_at, seo.structure_approved_by = timezone.now(), user
        else:
            seo.structure_approved_at = seo.structure_approved_by = None
        changed.append("structure_approval")
    if "selected_questions" in data:
        questions = data["selected_questions"]
        known = {q["question"] for q in seo.questions}
        if not isinstance(questions, list) or not all(isinstance(q, str) and q in known for q in questions):
            raise ValidationError("selected_questions: questions from the People also ask list")
        seo.selected_questions = list(dict.fromkeys(questions))[:20]
        changed.append("selected_questions")
    if "target_words" in data:
        try:
            target = int(data["target_words"] or 0)
        except (TypeError, ValueError) as exc:
            raise ValidationError("target_words: a number of words") from exc
        if target and not 100 <= target <= 10000:
            raise ValidationError("target_words: 100–10000, or 0 for the competitors' median")
        seo.target_words = target
        changed.append("target_words")
    seo.error = ""
    seo.save()
    AuditLog.record(AuditLog.Kind.CONFIG, _target(seo), actor=user, action="seo_research_updated", fields=changed)
    return seo


# --- jobs -----------------------------------------------------------------------------------------------

STAGES = {"serp": S.SERP, "pages": S.PAGES, "structure": S.STRUCTURE}


def start(seo: Research, stage: str, user):
    """Start one stage as a job. A stage needs what the one before it produced."""
    if stage not in STAGES or stage == "structure" and isinstance(seo, SiteResearch):
        raise ValidationError("Unknown stage")
    if seo.state != S.IDLE:
        raise ValidationError(f"Wait: {seo.get_state_display().lower()}")
    if not seo.keywords:
        raise ValidationError("Add the keywords first")
    if stage == "pages" and not seo.selected_urls:
        raise ValidationError("Select the competitors to analyze (up to 10)")
    if stage == "structure" and not seo.competitors:
        raise ValidationError("Analyze the selected competitors first")
    if stage == "structure":
        ensure_editable(seo.page.run)
    _save(seo, state=STAGES[stage], error="")
    job = create_job("seo_page" if isinstance(seo, PageSeo) else "seo_site", seo, user=user, params={"stage": stage})
    _save(seo, job=job)
    AuditLog.record(AuditLog.Kind.CONFIG, _target(seo), actor=user, action=f"seo_{stage}_started", job=job.pk)
    enqueue_job(job, queue="generation")
    seo.refresh_from_db()
    return job


def work(ctx: StepContext):
    seo = ctx.job.content_type.model_class().objects.get(pk=ctx.job.object_id)
    stage = ctx.job.params.get("stage")
    try:
        result = {"serp": analyze, "pages": read_competitors, "structure": write_structure}[stage](seo, ctx)
    except (dataforseo.SeoProviderError, ValidationError, ValueError) as exc:
        message = "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
        _save(seo, state=S.IDLE, error=message[:2000])
        raise ValueError(message) from exc
    except Exception as exc:
        if isinstance(exc, RateLimited) or isinstance(exc, ProviderError) and exc.transient:
            raise  # the job waits and tries again; the page stays busy
        _save(seo, state=S.IDLE, error=f"{stage}: {exc}"[:2000])
        raise
    _save(seo, state=S.IDLE, error="")
    return result


@register_pipeline("seo_page")
def seo_page_steps():
    return [("work", work)]


@register_pipeline("seo_site")
def seo_site_steps():
    return [("work", work)]


# --- 2. SERP -------------------------------------------------------------------------------------------


def canonical_url(url: str) -> str:
    parts = urlsplit(url.strip())
    path = parts.path or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def question_key(q: str) -> str:
    return " ".join(words(q))


def location(seo: Research) -> tuple[int, str]:
    """The search engine's location and language: the operator's choice, else the site's first country and the
    page's language."""
    if seo.location_code:
        return seo.location_code, seo.language_code or lang_of(seo.locale)
    codes = dataforseo.countries()
    country = next((c.upper() for c in seo.countries if c.upper() in codes), None)
    if country is None:
        locale = seo.locale.split("-")
        country = locale[-1].upper() if len(locale) > 1 and locale[-1].upper() in codes else None
    if country is None:
        raise ValidationError("Set the site's country (Market → Countries) to read Google's results")
    return codes[country], seo.language_code or lang_of(seo.locale)


CALL_ESTIMATE = Decimal("0.005")  # one DataForSEO call, at most: what the monthly budget must still have room for


def within_budget() -> None:
    """Before a paid DataForSEO call: refused once the month's "dataforseo" budget is used up."""
    try:
        charges.ensure_budget("dataforseo", CALL_ESTIMATE)
    except PaidOperationBlocked as exc:
        raise dataforseo.SeoProviderError(f"{exc}; raise it in Costs or wait for the next month") from None


def serp_of(
    keyword: str, location_code: int, language: str, device="desktop", se_domain="", *, site=None
) -> tuple[SerpResult, Decimal]:
    depth = settings.SEO_SERP_DEPTH
    since = timezone.now() - timedelta(days=settings.SEO_SERP_CACHE_DAYS)
    cached = (
        SerpResult.objects.filter(
            keyword__iexact=keyword,
            location_code=location_code,
            language_code=language,
            device=device,
            se_domain=se_domain,
            depth__gte=depth,
            fetched_at__gte=since,
        )
        .order_by("-fetched_at")
        .first()
    )
    if cached:
        return cached, Decimal(0)
    within_budget()
    found = dataforseo.serp(keyword, location_code, language, depth=depth, device=device, se_domain=se_domain)
    row = SerpResult.objects.create(
        keyword=keyword.lower(),
        location_code=location_code,
        language_code=language,
        device=device,
        se_domain=se_domain,
        depth=depth,
        organic=found["organic"],
        questions=found["questions"],
        related=found["related"],
        cost_usd=found["cost"],
    )
    charges.charge("dataforseo", "serp", found["cost"], ref=f"dataforseo:serp:{row.pk}", site=site,
                   keyword=keyword, location=location_code, language=language)  # fmt: skip
    return row, found["cost"]


def collect_serp(seo: Research, ctx: StepContext, *, words: bool = True) -> dict:
    """Google's results of the keywords, merged; then (words) every result read for its word count, so the
    operator picks competitors knowing their length. The run's own SEO step skips the reading."""
    location_code, language = location(seo)
    own = seo.domain.lower()
    keywords = [dict(k) for k in seo.keywords]
    chosen = sorted(keywords, key=lambda k: (not k.get("primary"), -(k.get("volume") or 0)))[
        : settings.SEO_MAX_KEYWORDS
    ]
    spent = Decimal(0)
    merged: dict[str, dict] = {}
    questions: dict[str, dict] = {}
    for item in chosen:
        row, cost = serp_of(item["keyword"], location_code, language, seo.device, seo.se_domain, site=seo.site)
        spent += cost
        for r in row.organic[: settings.SEO_SERP_DEPTH]:
            url = canonical_url(r["url"])
            host = urlsplit(url).hostname or ""
            if host == own or host.endswith(f".{own}"):
                continue
            entry = merged.setdefault(
                url,
                {
                    "url": url,
                    "domain": r["domain"],
                    "title": r["title"],
                    "description": r.get("description", ""),
                    "position": r["position"],
                    "keywords": [],
                },
            )
            entry["position"] = min(entry["position"] or 99, r["position"] or 99)
            entry["keywords"].append({"keyword": item["keyword"], "position": r["position"]})
        for q in row.questions:
            entry = questions.setdefault(question_key(q), {"question": q, "keywords": []})
            if item["keyword"] not in entry["keywords"]:
                entry["keywords"].append(item["keyword"])
        ctx.heartbeat()
    missing = [k["keyword"] for k in keywords if k.get("volume") is None]
    if missing:
        within_budget()
        volumes, cost = dataforseo.search_volume(missing, location_code, language)
        spent += cost
        charges.charge("dataforseo", "search_volume", cost, ref=charges.new_ref("dataforseo:volume"), site=seo.site,
                       keywords=len(missing), location=location_code, language=language)  # fmt: skip
        lowered = {k.lower(): v for k, v in volumes.items()}
        for k in keywords:
            if k.get("volume") is None and lowered.get(k["keyword"].lower()) is not None:
                k["volume"] = lowered[k["keyword"].lower()]
        if isinstance(seo, SiteResearch):
            seo.keywords = keywords  # the spec's list gets the volumes
    # most keywords first, then the best position: a page ranking for many of our keywords is the best model
    serp = sorted(merged.values(), key=lambda c: (-len(c["keywords"]), c["position"], c["url"]))
    serp += [c for c in seo.serp if c.get("manual") and c["url"] not in merged]  # the operator's own URLs stay
    known = {c["url"] for c in serp}
    selected = [u for u in seo.selected_urls if u in known] or [c["url"] for c in serp[: settings.SEO_MAX_COMPETITORS]]
    name = seo.location_name or SeoLocation.objects.filter(code=location_code).values_list("name", flat=True).first()
    _save(
        seo,
        **({"keywords": keywords} if isinstance(seo, PageSeo) else {}),
        location_code=location_code,
        location_name=name or "",
        language_code=language,
        serp=serp,
        questions=list(questions.values()),
        selected_urls=selected,
        selected_questions=[q for q in seo.selected_questions if question_key(q) in questions],
        cost_usd=F("cost_usd") + spent,
    )
    if words:
        seo.refresh_from_db()
        count_words(seo, ctx)
    return {"keywords": len(chosen), "competitors": len(serp), "questions": len(questions), "cost": str(spent)}


def count_words(seo: Research, ctx: StepContext) -> None:
    """Each result's word count (or why it could not be read), saved as it goes so the list fills in."""
    language = seo.language_code or lang_of(seo.locale)
    serp = [dict(c) for c in seo.serp]
    _save(seo, state=S.PAGES)
    for i, c in enumerate(serp):
        page = page_of(c["url"], language)
        c["words"], c["error"] = page.words, page.error
        if i % 3 == 2 or i == len(serp) - 1:
            _save(seo, serp=serp)
        ctx.heartbeat()


def analyze(seo: Research, ctx: StepContext) -> dict:
    """The one "Analyze": Google's results with their word counts, the competitors picked (the operator's
    earlier choice, else the first 10 that could be read and are real texts), their TF-IDF and the questions most
    keywords share. The operator only changes what they disagree with."""
    chosen_before = list(seo.selected_urls) if seo.competitors else []  # a real choice, from an earlier analysis
    found = collect_serp(seo, ctx)
    seo.refresh_from_db()
    readable = [c["url"] for c in seo.serp if not c.get("error") and c.get("words", 0) >= tfidf.MIN_WORDS]
    kept = [u for u in chosen_before if u in readable]
    selected = kept or readable[: settings.SEO_MAX_COMPETITORS]
    questions = seo.selected_questions or [
        q["question"] for q in sorted(seo.questions, key=lambda q: -len(q["keywords"]))[:AUTO_QUESTIONS]
    ]
    _save(seo, selected_urls=selected, selected_questions=questions)
    seo.refresh_from_db()
    if selected:
        found.update(read_competitors(seo, ctx))
    return found


# --- 3. competitors and TF-IDF -------------------------------------------------------------------------


def page_of(url: str, language: str) -> CompetitorPage:
    since = timezone.now() - timedelta(days=settings.SEO_PAGE_CACHE_DAYS)
    cached = CompetitorPage.objects.filter(url_hash=CompetitorPage.hash_of(url)).first()
    if cached and cached.fetched_at >= since and (cached.stats or cached.error):
        return cached  # (a page read before the stats existed is read again)
    row = cached or CompetitorPage(url_hash=CompetitorPage.hash_of(url), url=url)
    row.fetched_at, row.language = timezone.now(), language
    try:
        status, html = fetch.download(url)
        row.status_code = status
        if status >= 400:
            raise fetch.FetchFailed(f"HTTP {status}")
        found = fetch.extract(html)
        row.error = ""
        row.title, row.h1, row.headings = found["title"], found["h1"], found["headings"]
        row.text, row.words = found["text"], found["words"]
        row.stats = {**found["stats"], **readability.measure(found["text"], language)}
    except (fetch.FetchFailed, fetch.httpx.HTTPError) as exc:
        row.error = str(exc)[:300] or exc.__class__.__name__
        row.title = row.h1 = row.text = ""
        row.headings, row.words, row.stats = [], 0, {}
    row.save()
    return row


def background(language: str, exclude: list[str]) -> list[str]:
    """Other pages read before, in the same language: what is merely common in the language, not the topic."""
    rows = (
        CompetitorPage.objects.filter(language=language, words__gte=tfidf.MIN_WORDS, error="")
        .exclude(url_hash__in=[CompetitorPage.hash_of(u) for u in exclude])
        .order_by("-fetched_at")
        .values_list("text", flat=True)[: settings.SEO_BACKGROUND_PAGES]
    )
    return [t[:40_000] for t in rows]


def keyword_coverage(page: CompetitorPage, keywords: list[dict], lang: str) -> int:
    """0–100: how fully the page targets our keywords — in the title (30), the H1 (20), a heading (20), the text
    (30) — averaged over the keywords."""
    if not keywords or page.error:
        return 0
    title, h1 = Tokens(page.title, lang), Tokens(page.h1, lang)
    heads, body = Tokens("\n".join(h["text"] for h in page.headings), lang), Tokens(page.text, lang)
    total = 0
    for k in keywords:
        key = phrase_key(k["keyword"], lang)
        total += 30 * bool(title.count(key)) + 20 * bool(h1.count(key)) + 20 * bool(heads.count(key))
        total += 30 * bool(body.count(key))
    return round(total / len(keywords))


def competitor_row(page: CompetitorPage, keywords: list[dict], lang: str) -> dict:
    return {
        "url": page.url,
        "domain": urlsplit(page.url).hostname or "",
        "title": page.title,
        "h1": page.h1,
        "headings": page.headings,
        "words": page.words,
        "error": page.error,
        "stats": page.stats,
        "seo_score": keyword_coverage(page, keywords, lang),
    }


def read_competitors(seo: Research, ctx: StepContext) -> dict:
    """Each selected page in turn (the list grows as they are read, so the progress shows), then TF-IDF, the
    structure targets and the groups of headings."""
    language = seo.language_code or lang_of(seo.locale)
    pages, rows = [], []
    _save(seo, competitors=[], terms={})
    for url in seo.selected_urls:
        page = page_of(url, language)
        pages.append(page)
        rows.append(competitor_row(page, seo.keywords, language))
        _save(seo, competitors=rows)
        ctx.heartbeat()
    ok = [p for p in pages if not p.error and p.words]
    terms = tfidf.analyze(
        [{"url": p.url, "text": p.text} for p in ok],
        language,
        keywords=[k["keyword"] for k in seo.keywords],
        background=background(language, seo.selected_urls),
    )
    terms["targets"] = tfidf.structure_targets([p.stats for p in ok], [p.words for p in ok])
    terms["groups"] = headings.groups(rows, language)
    keys = {t["key"] for t in terms["terms"]}
    _save(
        seo,
        competitors=rows,
        terms=terms,
        term_plan={k: v for k, v in (seo.term_plan or {}).items() if k in keys},
    )
    return {"read": len(ok), "failed": len(pages) - len(ok), "terms": len(terms["terms"])}


# --- 4. structure by Claude ----------------------------------------------------------------------------


def keywords_text(seo: PageSeo) -> str:
    return "\n".join(
        f"- {k['keyword']} ({k['volume'] if k['volume'] is not None else '?'})" + (" — PRIMARY" if k["primary"] else "")
        for k in seo.keywords
    )


def competitors_text(seo: PageSeo) -> str:
    """Each competitor's headings, then the sections several of them share: what a page on the query covers."""
    out = []
    readable = [c for c in seo.competitors if not c["error"]]
    for c in readable:
        out.append(f"{c['url']} ({c['words']} words)")
        out += [f"{'  ' * (h['level'] - 1)}H{h['level']} {h['text']}" for h in c["headings"][:60]]
    lang = seo.language_code or lang_of(seo.page.locale)
    shared = [g for g in headings.groups(readable, lang) if g["competitors"] > 1]
    if shared:
        out.append(f"\nSections several of them share (how many of the {len(readable)} have it, other wordings):")
        out += [
            f"- {g['text']} ({g['competitors']})" + (f" — also: {'; '.join(g['also'])}" if g["also"] else "")
            for g in shared
        ]
    return "\n".join(out) or "none could be read"


DEFAULT_WORDS = 800  # a page's length before any competitor's page was read


def site_words(site) -> int:
    """How long the pages that rank for the site's keywords are (their median), else DEFAULT_WORDS."""
    research = SiteResearch.objects.filter(spec__site=site).first()
    return ((research.terms or {}).get("median_words") if research else None) or DEFAULT_WORDS


def target_words(seo: PageSeo) -> int:
    """The operator's number, else this page's competitors' median, else the site's."""
    return seo.words_target(site_words(seo.page.site))


def structure_version(run):

    pk = run.snapshot.get("prompts", {}).get("structure")
    if pk:
        return PromptVersion.objects.get(pk=pk)
    preset = PromptPreset.objects.filter(purpose="structure", is_active=True).first()
    version = preset.published() if preset else None
    if version is None:
        raise ValidationError("No published prompt for the page structure")
    return version


def write_structure(seo: PageSeo, ctx: StepContext, *, in_run: bool = False) -> dict:
    """Claude's H1–H4 for the page. Inside the run's own job (in_run) the budget guard pauses the run as for any
    paid step; started from the SEO tab, a budget stop is the operator's message instead."""

    page, run = seo.page, seo.page.run
    try:
        aigen.guard(run, next_cost=aigen.cost(run.snapshot["model"], 6000, 1500))
    except (StepRetry, aigen.Halt) as exc:
        if in_run:
            raise
        raise ValidationError(f"Not written: {exc}") from exc
    version = structure_version(run)
    plan = next((p for p in run.blueprint().data["pages"] if p["id"] == page.logical_id), {})
    values = {
        **aigen.common_values(run.snapshot),
        "locale": page.locale,
        "page_type": page.page_type,
        "title": page.title,
        "brief": plan.get("brief", page.brief),
        "target_words": target_words(seo),
        "keywords": keywords_text(seo),
        "competitors": competitors_text(seo),
    }
    req = Request(
        kind="structure",
        model=run.snapshot["model"],
        system=version.system,
        prompt=prompts.fill(version.template, values),
        schema=STRUCTURE_SCHEMA,
        max_tokens=4000,
        context={"title": page.title, "primary": seo.primary, "competitors": seo.competitors, "locale": page.locale},
    )
    data = aigen.call(run, req, key=f"seo{seo.pk}:structure:job{ctx.job.pk}", step="seo_structure", page=page)
    if not data or not data.get("headings"):
        raise ValidationError("Claude's answer had no headings")
    structure = repair_structure(data["headings"], page.title)
    PageSeo.objects.filter(pk=seo.pk).update(
        structure=structure, structure_approved_at=None, structure_approved_by=None
    )
    return {"headings": len(structure), "notes": str(data.get("notes") or "")[:1000]}


# --- the run's own SEO step ------------------------------------------------------------------------------

AUTO_QUESTIONS = 5


def inherit_engine(seo: PageSeo, research: SiteResearch | None) -> None:
    """A page searches Google the way the site's research did, and leaves out the terms the operator left out."""
    if research is None:
        return
    for field in ("location_code", "location_name", "language_code", "device", "se_domain"):
        setattr(seo, field, getattr(research, field))
    seo.excluded_terms = list(research.excluded_terms or [])
    _save(seo, **{f: getattr(seo, f) for f in ("location_code", "location_name", "language_code", "device",
                                                "se_domain", "excluded_terms")})  # fmt: skip


def from_research(seo: PageSeo, research: SiteResearch | None) -> str:
    """The site's research decides the page's competitors and questions: the chosen competitors that rank for
    this page's keywords, the chosen questions that came from them. → a note when it could not."""
    if research is None or not research.selected_urls:
        return ""
    chosen = set(research.selected_urls)
    manual = [c for c in research.serp if c.get("manual") and c["url"] in chosen]  # the operator's own: every page
    in_serp = [c["url"] for c in seo.serp if c["url"] in chosen]
    urls = (in_serp + [c["url"] for c in manual if c["url"] not in in_serp])[: settings.SEO_MAX_COMPETITORS]
    own = {k["keyword"].lower() for k in seo.keywords}
    questions = [
        q
        for q in research.questions
        if q["question"] in research.selected_questions and own & {k.lower() for k in q["keywords"]}
    ]
    known = {question_key(q["question"]) for q in seo.questions}
    _save(
        seo,
        serp=seo.serp + [c for c in manual if c["url"] not in in_serp],
        **({"selected_urls": urls} if urls else {}),
        questions=seo.questions + [q for q in questions if question_key(q["question"]) not in known],
        selected_questions=[q["question"] for q in questions],
    )
    seo.refresh_from_db()
    return "" if urls else "None of the chosen competitors rank for this page's keywords: Google's top results are used"


def prepare_run(run, ctx: StepContext) -> dict:
    """Steps 2–4 for every primary-locale page the plan gave keywords, before any text is written: the SERP of
    its keywords, the competitors and questions the operator chose in the site's research (or Google's top
    results without one), their terms and Claude's structure. Then the run waits for the operator to review the
    structures; the pages are written after that.

    Idempotent (a page with a structure is done) and per page: one page failing is noted on it, the others go on.
    Without a DataForSEO account nothing is done: the pages are written from their keywords alone."""

    account = DataForSeoAccount.current()
    primary = run.snapshot["spec"]["primary_locale"]
    pages = list(
        PageSeo.objects.filter(page__run=run, page__locale=primary)
        .exclude(keywords=[])
        .select_related("page__run__site__domain")
        .order_by("page__position")
    )
    if not pages:
        return {"skipped": "no page has keywords"}
    if not (account.has_key and account.is_active):
        return {"skipped": "DataForSEO is not set up"}
    research = SiteResearch.objects.filter(spec_id=run.spec_id).first()
    done, failed = 0, 0
    for seo in pages:
        if seo.structure:
            continue
        try:
            if not seo.serp:
                inherit_engine(seo, research)
                collect_serp(seo, ctx, words=False)
                seo.refresh_from_db()
                note = from_research(seo, research)
                if not research and not seo.selected_questions and seo.questions:
                    shared = sorted(seo.questions, key=lambda q: -len(q["keywords"]))[:AUTO_QUESTIONS]
                    _save(seo, selected_questions=[q["question"] for q in shared])
                if note:
                    _save(seo, error=note)
            if not seo.competitors and seo.selected_urls:
                read_competitors(seo, ctx)
                seo.refresh_from_db()
            if any(not c["error"] for c in seo.competitors):
                write_structure(seo, ctx, in_run=True)
                done += 1
        except (dataforseo.SeoProviderError, ValidationError, ValueError) as exc:
            message = "; ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            _save(seo, error=f"Automatic SEO: {message}"[:2000])
            ctx.log(f"SEO of {seo.page}: {message}")
            failed += 1
        ctx.heartbeat()
    waiting = PageSeo.objects.filter(page__run=run).exclude(structure=[]).filter(structure_approved_at__isnull=True)
    if waiting.exists():
        run.transition(GenerationRun.Status.AWAITING_STRUCTURE)
        raise Halt("waiting for the structures to be reviewed")
    return {"structures": done, "failed": failed}


def approve_structures(run, user) -> int:
    """The operator's "write the pages": every structure still waiting is approved as it stands now."""
    return (
        PageSeo.objects.filter(page__run=run)
        .exclude(structure=[])
        .filter(structure_approved_at__isnull=True)
        .update(structure_approved_at=timezone.now(), structure_approved_by=user)
    )


# --- 5. the brief in the content prompt ----------------------------------------------------------------


NO_TERMS_PAGES = {"about", "contact", "legal"}  # pages about the site itself: the topic's terms do not belong there


def site_terms(page):
    """The site's research, for a page with no keywords of its own that still writes about the topic (an
    article, a category): its terms are what the pages that rank for the site's keywords use. None otherwise."""
    if page.page_type in NO_TERMS_PAGES:
        return None
    research = SiteResearch.objects.filter(spec__site=page.site).first()
    return research if research is not None and (research.terms or {}).get("terms") else None


def terms_values(source, target: int) -> dict:
    """{must_terms, more_terms} for the brief: each term with how often (the MUST ones "at least N, about M", N
    the competitors' lower count). `source` is a page's SEO or the site's research."""
    plan = source.term_plan or {}
    rows = tfidf.brief_terms((source.terms or {}).get("terms", []), source.excluded_terms, plan)

    def wanted(t) -> str:
        if t["key"] in plan:
            return f"about {plan[t['key']]}" if plan[t["key"]] else "avoid"
        typical = tfidf.typical(t, target)
        if t["importance"] == "must":
            return f"at least {tfidf.target_range(t, target)[0]}, about {typical}"
        return f"about {typical}"

    must = [t for t in rows if t["importance"] == "must" and plan.get(t["key"], 1)]
    rest = [t for t in rows if t not in must]
    return {
        "must_terms": "; ".join(f"{t['term']} ({wanted(t)})" for t in must),
        "more_terms": "; ".join(f"{t['term']} ({wanted(t)})" for t in rest),
    }


def brief_texts(run) -> tuple[str, str]:
    """(brief of a page with keywords, brief of a page written to the site's terms): the run's version of the
    "SEO brief" prompt, else the published one, else the built-in text."""
    pk = (run.snapshot.get("prompts") or {}).get("seo_brief") if run else None
    version = PromptVersion.objects.filter(pk=pk).first() if pk else None
    if version is None:
        preset = PromptPreset.objects.filter(purpose="seo_brief", is_active=True).first()
        version = preset.published() if preset else None
    if version is None:
        _, _, with_keywords, site_terms_text = prompts.DEFAULTS["seo_brief"]
        return with_keywords, site_terms_text
    return version.system, version.template


def brief(page) -> str:
    """The SEO part of the page's prompt: what was decided, as instructions (the "SEO brief" prompt). A page
    without keywords of its own gets the site's terms (unless it is about the site itself); empty when there is
    nothing to follow."""
    with_keywords, site_terms_text = brief_texts(page.run)
    seo = PageSeo.objects.filter(page=page).first()
    if seo is None or not seo.keywords:
        research = site_terms(page)
        if research is None:
            return ""
        return prompts.fill_blocks(site_terms_text, terms_values(research, site_words(page.site)))
    target = target_words(seo)
    structure = (
        "\n".join(f"{'  ' * (h['level'] - 1)}H{h['level']}: {h['text']}" for h in seo.structure)
        if seo.structure_approved
        else ""
    )
    values = {
        "primary": seo.primary,
        "keywords": "; ".join(k["keyword"] for k in seo.keywords if not k["primary"]),
        "structure": structure,
        "words": target,
        **terms_values(seo, target),
        "questions": " | ".join(seo.selected_questions or []),
    }
    return prompts.fill_blocks(with_keywords, values)


def fake_context(page) -> dict:
    """What the fake provider needs to write a page that follows the brief (tests and the test stand)."""
    seo = PageSeo.objects.filter(page=page).first()
    if seo is None or not seo.keywords:
        return {}
    return {
        "seo_primary": seo.primary,
        "seo_structure": seo.structure if seo.structure_approved else [],
        "seo_questions": seo.selected_questions,
    }
