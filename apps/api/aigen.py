"""AI Generator API. Every object is reached through a site the user may see; prompts are admin-only.

Writes that cost money (starting a run, regenerating a page, testing a prompt) and every approval are
recorded in the audit log by the services they call.
"""

import uuid
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.aigen import services
from apps.aigen.models import (
    GeneratedPage,
    GenerationRun,
    GenerationSpec,
    MediaAsset,
    PageRevision,
    PromptPreset,
    PromptVersion,
    SiteRelease,
)
from apps.aigen.providers import ProviderError, Request, get_provider
from apps.aigen.validation import (
    BLOCK_TYPES,
    BLUEPRINT_SCHEMA,
    CONTENT_SCHEMA,
    PAGE_TYPES,
    BlueprintInvalid,
    check_blueprint,
    default_mix,
    design_schema,
)
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.projects.access import sites_for
from apps.sites.models import Site

from .permissions import IsAdmin, SecondFactorDone
from .preview import aigen_preview_url

SPEC_FIELDS = (
    "brand_name",
    "topic",
    "subtopics",
    "keywords",
    "audience",
    "countries",
    "content_policy",
    "facts",
    "contacts",
    "legal_disclosures",
    "primary_locale",
    "extra_locales",
    "x_default",
    "page_target",
    "page_mix",
    "builder",
    "design_brief",
    "header_buttons",
    "model",
    "tone",
    "length",
    "forbidden_claims",
    "quality_threshold",
    "budget_cap_usd",
    "review_blueprint",
)
MAX_BODY = 200_000  # characters of JSON in one page edit


def _bad(errors, status=400):
    """{"detail": one readable line, "errors": the same, structured (per field when there are fields)}."""
    if isinstance(errors, ValidationError):
        errors = errors.message_dict if hasattr(errors, "error_dict") else errors.messages
    if isinstance(errors, dict):
        detail = "; ".join(f"{k}: {' '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in errors.items())
    elif isinstance(errors, list):
        detail = " ".join(map(str, errors))
    else:
        detail = str(errors)
    return Response({"detail": detail, "errors": errors}, status=status)


def _site(request, site_id) -> Site:
    return get_object_or_404(sites_for(request.user).select_related("domain"), pk=site_id)


def _run(request, pk) -> GenerationRun:
    return get_object_or_404(
        GenerationRun.objects.filter(site__in=sites_for(request.user)).select_related("site__domain"), pk=pk
    )


def _page(request, pk) -> GeneratedPage:
    return get_object_or_404(
        GeneratedPage.objects.filter(site__in=sites_for(request.user)).select_related("run", "current_revision"), pk=pk
    )


def _release(request, pk) -> SiteRelease:
    return get_object_or_404(
        SiteRelease.objects.filter(run__site__in=sites_for(request.user)).select_related("run"), pk=pk
    )


def _guarded(fn):
    """Service errors → 400/403 with the message, never 500."""
    try:
        return fn()
    except PermissionDenied as exc:
        return _bad(str(exc) or "Not allowed", 403)
    except ValidationError as exc:
        return _bad(exc)
    except (ProviderError, RateLimited) as exc:
        return _bad(f"The AI provider is unavailable: {exc}", 503)


# --- serialization --------------------------------------------------------------------------------------


def spec_json(spec: GenerationSpec) -> dict:
    out = {f: getattr(spec, f) for f in SPEC_FIELDS}
    out["budget_cap_usd"] = str(spec.budget_cap_usd)
    out["site"] = spec.site_id
    out["updated_at"] = spec.updated_at
    return out


def revision_json(rev: PageRevision, full=True) -> dict:
    out = {
        "id": rev.pk,
        "number": rev.number,
        "author_kind": rev.author_kind,
        "author": getattr(rev.author, "username", None),
        "model": rev.model,
        "note": rev.note,
        "created_at": rev.created_at,
        "hash": rev.content_hash,
        "prompt_version": rev.prompt_version_id,
    }
    if full:
        out["content"] = rev.content
    return out


def seo_summary(page: GeneratedPage) -> dict | None:
    """Where the page's SEO stands, for the run's overview (the SEO tab has the details)."""
    seo = getattr(page, "seo", None)
    if seo is None or not seo.keywords:
        return None
    current = page.qa.get("seo") if page.qa.get("revision") == page.current_revision_id else None
    return {
        "primary": seo.primary,
        "keywords": len(seo.keywords),
        "serp": len(seo.serp),
        "competitors": sum(1 for c in seo.competitors if not c.get("error")),
        "terms": len((seo.terms or {}).get("terms", [])),
        "structure": "approved" if seo.structure_approved_by_id else "auto" if seo.structure_approved else
                     "draft" if seo.structure else None,  # fmt: skip
        "questions": len(seo.selected_questions),
        "state": seo.state,
        "error": seo.error,
        "score": current["score"] if current else None,
    }


def page_json(page: GeneratedPage, *, full=False) -> dict:
    out = {
        "id": page.pk,
        "run": page.run_id,
        "site": page.site_id,
        "logical_id": page.logical_id,
        "locale": page.locale,
        "page_type": page.page_type,
        "category_id": page.category_id,
        "slug": page.slug,
        "title": page.title,
        "status": page.status,
        "position": page.position,
        "attempts": page.attempts,
        "error": page.error,
        "current_revision": page.current_revision_id,
        "approved_revision": page.approved_revision_id,
        "is_approved": page.is_approved,
        "qa": page.qa,
        "seo": seo_summary(page),
    }
    if full:
        out["brief"] = page.brief
        out["revisions"] = [revision_json(r) for r in page.revisions.select_related("author").order_by("-number")[:30]]
        out["approvals"] = [
            {
                "decision": a.decision,
                "approver": getattr(a.approver, "username", None),
                "revision": a.revision_id,
                "notes": a.notes,
                "at": a.created_at,
            }
            for a in page.approvals.select_related("approver")[:20]
        ]
    return out


def release_json(release: SiteRelease) -> dict:
    return {
        "id": release.pk,
        "number": release.number,
        "status": release.status,
        "content_hash": release.content_hash,
        "pages": len(release.manifest.get("pages", [])),
        "excluded": release.manifest.get("excluded", []),
        "locales": release.manifest.get("locales", []),
        "problems": release.problems,
        "seo_audit": release.seo_audit,
        "files": len(release.build_files),
        "approved_by": getattr(release.approved_by, "username", None),
        "approved_at": release.approved_at,
        "deployed_release": release.deployed_release,
        "created_at": release.created_at,
        "preview_url": aigen_preview_url(release.pk) if release.build_path else None,
    }


def run_json(run: GenerationRun, *, full=False) -> dict:
    counts = dict(run.pages.values_list("status").annotate(n=Count("id")))
    out = {
        "id": run.pk,
        "site": run.site_id,
        "status": run.status,
        "error": run.error,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
        "started_by": getattr(run.started_by, "username", None),
        "job": run.job_id,
        "cost_usd": str(run.cost_usd),
        "input_tokens": run.input_tokens,
        "output_tokens": run.output_tokens,
        "cache_read_tokens": run.cache_read_tokens,
        "cache_write_tokens": run.cache_write_tokens,
        "estimate": run.estimate,
        "batch_id": run.batch_id,
        "pause_requested": run.pause_requested,
        "cancel_requested": run.cancel_requested,
        "budget_cap_usd": run.snapshot.get("spec", {}).get("budget_cap_usd"),
        "model": run.snapshot.get("model"),
        "locales": run.locales if run.snapshot.get("spec") else [],
        "pages_by_status": counts,
        "pages_total": sum(counts.values()),
        "retry_count": run.retry_count,
    }
    if full:
        bp = run.blueprint()
        out["blueprint"] = {"version": bp.version, "data": bp.data, "author_kind": bp.author_kind} if bp else None
        out["pages"] = [page_json(p) for p in run.pages.select_related("seo").order_by("position", "locale")]
        out["releases"] = [release_json(r) for r in run.releases.select_related("approved_by")[:10]]
        adaptation = run.look_adaptations.first()
        out["tokens"] = adaptation.tokens if adaptation else run.snapshot.get("spec", {}).get("design_tokens", {})
        out["design"] = {
            "revision": adaptation.revision if adaptation else None,
            "buttons": (adaptation.tokens if adaptation else {}).get("header_buttons") or [],
            "has_css": bool((adaptation.tokens if adaptation else {}).get("custom_css")),
            "problems": adaptation.problems if adaptation else [],
            "not_done": adaptation.not_done if adaptation else [],
        }
        out["usage"] = list(run.usage.values("step").annotate(calls=Count("id")).order_by("step"))
        out["prompts"] = run.snapshot.get("prompts", {})
        out["look_seed"] = run.snapshot.get("look_seed")
    return out


# --- meta -----------------------------------------------------------------------------------------------


@api_view(["GET"])
def meta(request):
    from apps.ai.models import MODELS, ClaudeAccount

    return Response(
        {
            "models": [{"value": v, "label": label} for v, label in MODELS],
            "default_model": ClaudeAccount.current().model,
            "priced_models": sorted(k for k in settings.AIGEN_MODEL_PRICES if k != "default"),
            "page_types": PAGE_TYPES,
            "block_types": BLOCK_TYPES,
            "lengths": [{"value": v, "label": label} for v, label in GenerationSpec.Length.choices],
            "can_approve": services.can_approve(request.user),
            "provider": settings.AIGEN_PROVIDER,
            "stock": bool(settings.AIGEN_STOCK_PROVIDER),
            "image_generation": bool(settings.AIGEN_IMAGE_PROVIDER),
            "licenses": [{"value": v, "label": label} for v, label in MediaAsset.License.choices],
        }
    )


# --- spec, estimate, runs -------------------------------------------------------------------------------


@api_view(["GET", "PUT"])
def site_spec(request, site_id):
    site = _site(request, site_id)
    spec = GenerationSpec.objects.filter(site=site).first()
    if request.method == "GET":
        mix = default_mix(spec.page_target if spec else 10, bool(spec and spec.contacts))
        runs = [run_json(r) for r in site.ai_runs.select_related("started_by")[:20]]
        return Response(
            {
                "spec": spec_json(spec) if spec else None,
                "default_mix": mix,
                "runs": runs,
                "site_kind": site.kind,
                "domain": site.domain.name,
                "site_status": site.status,
                "look_seed": site.look_seed,
            }
        )
    if site.kind != Site.Kind.GENERATED:
        return _bad("The AI Generator makes generated sites; this one is an archive site")
    data = {k: v for k, v in (request.data or {}).items() if k in SPEC_FIELDS}
    if "budget_cap_usd" in data:
        try:
            data["budget_cap_usd"] = Decimal(str(data["budget_cap_usd"]))
        except InvalidOperation:
            return _bad({"budget_cap_usd": ["A number"]})
    created = spec is None
    spec = spec or GenerationSpec(site=site, owner=request.user)
    for k, v in data.items():
        setattr(spec, k, v)
    try:
        spec.full_clean()
    except ValidationError as exc:
        return _bad(exc)
    spec.save()
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        spec,
        actor=request.user,
        action="aigen_spec_created" if created else "aigen_spec_updated",
        fields=sorted(data),
    )
    return Response(spec_json(spec), status=201 if created else 200)


@api_view(["POST"])
def site_estimate(request, site_id):
    spec = get_object_or_404(GenerationSpec, site=_site(request, site_id))
    return _guarded(lambda: Response(services.estimate(spec)))


@api_view(["POST"])
def site_runs(request, site_id):
    spec = get_object_or_404(GenerationSpec, site=_site(request, site_id))
    key = str(request.data.get("idempotency_key") or request.headers.get("Idempotency-Key") or "")[:80]
    if not key:
        key = f"auto-{uuid.uuid4()}"

    def start():
        run = services.start_run(spec, request.user, f"site{spec.site_id}:{key}")
        run.refresh_from_db()
        return Response(run_json(run, full=True), status=201)

    return _guarded(start)


@api_view(["GET"])
def run_detail(request, pk):
    return Response(run_json(_run(request, pk), full=True))


@api_view(["POST"])
def run_action(request, pk, action):
    run = _run(request, pk)
    user = request.user

    def do():
        if action == "pause":
            services.pause(run, user)
        elif action == "resume":
            cap = request.data.get("budget_cap_usd")
            try:
                cap = Decimal(str(cap)) if cap not in (None, "") else None
            except InvalidOperation as exc:
                raise ValidationError("budget_cap_usd: a number") from exc
            services.resume(run, user, budget_cap=cap)
        elif action == "cancel":
            services.cancel(run, user)
        elif action == "continue":
            services.continue_run(run, user)
        elif action == "build-preview":
            services.build_preview(run, user)
        elif action == "redesign":
            services.redesign(run, user)
        elif action == "deploy":
            job = services.deploy(run, user)
            return Response({"job": job.pk, "job_type": job.job_type, "status": job.status, "error": job.error})
        elif action == "approve-pages":
            ids = request.data.get("revisions")
            if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
                raise ValidationError("revisions: the exact list of revision ids to approve")
            pages = {p.current_revision_id: p for p in run.pages.filter(current_revision_id__in=ids)}
            missing = [i for i in ids if i not in pages]
            if missing:
                raise ValidationError(f"Not current revisions of this run's pages: {missing[:20]}")
            services.approve_pages([(pages[i], i) for i in ids], user, str(request.data.get("notes", ""))[:2000])
        else:
            return _bad("Unknown action", 404)
        run.refresh_from_db()
        return Response(run_json(run, full=True))

    return _guarded(do)


@api_view(["PUT"])
def run_blueprint(request, pk):
    run = _run(request, pk)
    data = request.data.get("data")
    if not isinstance(data, dict):
        return _bad("data: the blueprint object")
    return _guarded(lambda: Response({"version": services.save_blueprint(run, data, request.user).version}))


@api_view(["GET"])
def run_usage(request, pk):
    run = _run(request, pk)
    rows = run.usage.select_related("page").order_by("-created_at")[:500]
    return Response(
        [
            {
                "step": u.step,
                "page": u.page_id,
                "model": u.model,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_read_tokens": u.cache_read_tokens,
                "cache_write_tokens": u.cache_write_tokens,
                "cost_usd": str(u.cost_usd),
                "estimate": u.cost_is_estimate,
                "batch_id": u.batch_id,
                "request_id": u.request_id,
                "at": u.created_at,
            }
            for u in rows
        ]
    )


# --- pages ----------------------------------------------------------------------------------------------


@api_view(["GET", "PATCH"])
def page_detail(request, pk):
    page = _page(request, pk)
    if request.method == "GET":
        return Response(page_json(page, full=True))
    content = request.data.get("content")
    if not isinstance(content, dict) or len(str(content)) > MAX_BODY:
        return _bad("content: the page object (title, summary, meta_description, slug, blocks, claims)")
    content = {
        **{k: content.get(k, [] if k in ("blocks", "claims") else "") for k in CONTENT_SCHEMA["properties"]},
        "media": content.get("media") or [],
    }
    base = request.data.get("base_revision")

    def edit():
        services.edit_page(page, content, request.user, base_revision=base)
        page.refresh_from_db()
        return Response(page_json(page, full=True))

    return _guarded(edit)


@api_view(["POST"])
def page_action(request, pk, action):
    page = _page(request, pk)
    user = request.user

    def do():
        if action == "regenerate":
            job = services.regenerate(page, user, str(request.data.get("notes", ""))[:2000])
            page.refresh_from_db()
            return Response({**page_json(page, full=True), "job": job.pk, "job_status": job.status})
        if action == "approve":
            revision = request.data.get("revision")
            if not isinstance(revision, int):
                raise ValidationError("revision: the id of the revision you reviewed")
            services.approve_pages([(page, revision)], user, str(request.data.get("notes", ""))[:2000])
        elif action == "reject":
            services.reject_page(page, user, str(request.data.get("notes", ""))[:2000])
        else:
            return _bad("Unknown action", 404)
        page.refresh_from_db()
        return Response(page_json(page, full=True))

    return _guarded(do)


# --- releases -------------------------------------------------------------------------------------------


@api_view(["GET"])
def release_detail(request, pk):
    release = _release(request, pk)
    return Response({**release_json(release), "manifest": release.manifest})


@api_view(["POST"])
def release_approve(request, pk):
    release = _release(request, pk)
    seen = str(request.data.get("content_hash", ""))

    def do():
        services.approve_release(release, request.user, seen, str(request.data.get("notes", ""))[:2000])
        release.refresh_from_db()
        return Response(release_json(release))

    return _guarded(do)


# --- prompts (admin) ------------------------------------------------------------------------------------


def version_json(v: PromptVersion) -> dict:
    return {
        "id": v.pk,
        "number": v.number,
        "status": v.status,
        "system": v.system,
        "template": v.template,
        "checksum": v.checksum,
        "changelog": v.changelog,
        "fixture": v.fixture,
        "created_by": getattr(v.created_by, "username", None),
        "created_at": v.created_at,
        "published_by": getattr(v.published_by, "username", None),
        "published_at": v.published_at,
        "runs": GenerationRun.objects.filter(**{f"snapshot__prompts__{v.preset.purpose}": v.pk}).count(),
    }


@api_view(["GET"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def prompts(request):
    rows = PromptPreset.objects.annotate(n=Count("versions"), last=Max("versions__number"))
    return Response(
        [
            {
                "id": p.pk,
                "slug": p.slug,
                "purpose": p.purpose,
                "description": p.description,
                "is_active": p.is_active,
                "versions": p.n,
                "published": getattr(p.published(), "number", None),
            }
            for p in rows
        ]
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def prompt_versions(request, pk):
    preset = get_object_or_404(PromptPreset, pk=pk)
    if request.method == "GET":
        return Response(
            {
                "id": preset.pk,
                "slug": preset.slug,
                "purpose": preset.purpose,
                "versions": [version_json(v) for v in preset.versions.select_related("created_by", "published_by")],
            }
        )
    source = None
    if request.data.get("from_version"):
        source = get_object_or_404(PromptVersion, preset=preset, pk=request.data["from_version"])
    system = str(request.data.get("system", source.system if source else "")).strip()
    template = str(request.data.get("template", source.template if source else "")).strip()
    if not system or not template:
        return _bad("system and template are required")
    fixture = request.data.get("fixture", source.fixture if source else {})
    if not isinstance(fixture, dict):
        return _bad("fixture: an object of placeholder values")
    with transaction.atomic():
        number = (preset.versions.select_for_update().aggregate(n=Max("number"))["n"] or 0) + 1
        version = PromptVersion.objects.create(
            preset=preset,
            number=number,
            system=system,
            template=template,
            fixture=fixture,
            created_by=request.user,
            changelog=str(request.data.get("changelog", "") or (f"Copy of v{source.number}" if source else ""))[:2000],
        )
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        version,
        actor=request.user,
        action="aigen_prompt_version_created",
        preset=preset.slug,
        number=number,
        from_version=getattr(source, "number", None),
    )
    return Response(version_json(version), status=201)


@api_view(["POST"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def prompt_publish(request, pk, version_pk):
    version = get_object_or_404(PromptVersion, preset_id=pk, pk=version_pk)
    with transaction.atomic():
        version.preset.versions.filter(status=PromptVersion.Status.PUBLISHED).exclude(pk=version.pk).update(
            status=PromptVersion.Status.RETIRED
        )
        PromptVersion.objects.filter(pk=version.pk).update(
            status=PromptVersion.Status.PUBLISHED, published_by=request.user, published_at=timezone.now()
        )
    AuditLog.record(
        AuditLog.Kind.CONFIG,
        version,
        actor=request.user,
        action="aigen_prompt_published",
        preset=version.preset.slug,
        number=version.number,
    )
    version.refresh_from_db()
    return Response(version_json(version))


SAMPLE = {
    "brand_name": "Sample site",
    "topic": "hair care",
    "audience": "adults",
    "primary_locale": "en",
    "locale": "en",
    "page_type": "article",
    "title": "Hair care basics",
    "mix": '{"home": 1, "about": 1, "legal": 1, "category": 1, "article": 1}',
    "pages": 5,
}


@api_view(["POST"])
@permission_classes([IsAuthenticated, SecondFactorDone, IsAdmin])
def prompt_test(request, pk):
    """Run one version on its fixture. Nothing is stored except the ledger row (it costs money)."""
    from apps.ai.models import ClaudeAccount
    from apps.aigen import prompts as prompt_text

    preset = get_object_or_404(PromptPreset, pk=pk)
    version = get_object_or_404(PromptVersion, preset=preset, pk=request.data.get("version"))
    values = {**SAMPLE, **(version.fixture or {}), **(request.data.get("fixture") or {})}
    from apps.seo.services import STRUCTURE_SCHEMA

    schema = {"blueprint": BLUEPRINT_SCHEMA, "design": design_schema(), "structure": STRUCTURE_SCHEMA}.get(
        preset.purpose, CONTENT_SCHEMA
    )
    mix = {"home": 1, "about": 1, "legal": 1, "category": 1, "article": 1}
    req = Request(
        kind=preset.purpose,
        model=str(request.data.get("model") or ClaudeAccount.current().model),
        system=version.system,
        prompt=prompt_text.fill(version.template, values),
        schema=schema,
        max_tokens=settings.AIGEN_MAX_TOKENS,
        context={"mix": mix, "topic": values["topic"], "title": values["title"], "locale": values["locale"]},
    )

    def run_test():
        key = f"prompt-test:{version.pk}:{uuid.uuid4()}"
        completion = get_provider().complete_json(req)
        services.record(None, completion, key=key, step=f"prompt-test:{preset.purpose}")
        problems = []
        if completion.data is None:
            problems.append("The answer was not valid JSON")
        elif preset.purpose == "blueprint":
            try:
                check_blueprint(completion.data, pages=5, mix=mix)
            except BlueprintInvalid as exc:
                problems = exc.problems
        AuditLog.record(
            AuditLog.Kind.CONFIG,
            version,
            actor=request.user,
            action="aigen_prompt_tested",
            preset=preset.slug,
            number=version.number,
            request_id=completion.request_id,
        )
        u = completion.usage
        return Response(
            {
                "prompt": req.prompt,
                "output": completion.data,
                "problems": problems,
                "usage": {
                    "input_tokens": u.input_tokens,
                    "output_tokens": u.output_tokens,
                    "cost_usd": str(services.cost(req.model, u.input_tokens, u.output_tokens)),
                },
            }
        )

    return _guarded(run_test)


@api_view(["GET"])
def site_ai_summary(request):
    """The user's generated sites, with the spec in brief (none yet on a new site), the latest run and whether
    the site is live."""
    sites = sites_for(request.user).filter(Q(kind=Site.Kind.GENERATED) | Q(ai_spec__isnull=False))
    latest = {}
    for run in GenerationRun.objects.filter(site__in=sites.values("pk")).order_by("site_id", "-created_at"):
        latest.setdefault(run.site_id, run)
    rows = []
    for site in sites.select_related("domain", "ai_spec").order_by("domain__name"):
        spec = getattr(site, "ai_spec", None)
        run = latest.get(site.pk)
        rows.append(
            {
                "site": site.pk,
                "domain": site.domain.name,
                "site_status": site.status,
                "has_spec": spec is not None,
                "topic": spec.topic if spec else "",
                "page_target": spec.page_target if spec else 0,
                "locales": spec.locales if spec else [],
                "budget_cap_usd": str(spec.budget_cap_usd) if spec else None,
                "run": run.pk if run else None,
                "status": run.status if run else None,
                "cost_usd": str(run.cost_usd) if run else None,
            }
        )
    return Response(rows)


# --- many sites -----------------------------------------------------------------------------------------


@api_view(["GET"])
def runs_list(request):
    """The run queue across the user's sites: filters by status, newest first, paginated by 100."""
    from apps.aigen.services import claude_month_spend, claude_quota

    qs = GenerationRun.objects.filter(site__in=sites_for(request.user)).select_related("site__domain", "started_by")
    if request.query_params.get("status"):
        qs = qs.filter(status__in=request.query_params["status"].split(","))
    page = max(1, int(request.query_params.get("page") or 1))
    rows = [{**run_json(r), "domain": r.site.domain.name} for r in qs[(page - 1) * 100 : page * 100]]
    quota = claude_quota()
    return Response({"count": qs.count(), "results": rows, "month_spend_usd": str(claude_month_spend()),
                     "monthly_quota_usd": None if quota is None else str(quota)})  # fmt: skip


@api_view(["POST"])
def bulk_import(request):
    from apps.aigen import bulk

    upload = request.FILES.get("file")
    if upload is not None and upload.size > bulk.MAX_BYTES:
        return _bad(f"The file is over {bulk.MAX_BYTES // 1024} KiB")
    try:
        text = upload.read().decode("utf-8") if upload else str(request.data.get("csv") or "")
    except UnicodeDecodeError:
        return _bad("The file must be UTF-8 CSV")
    dry_run = str(request.data.get("dry_run", "true")).lower() not in ("false", "0", "no")
    return _guarded(lambda: Response(bulk.import_specs(text, sites_for(request.user), request.user, dry_run=dry_run)))


@api_view(["POST"])
def bulk_start(request):
    """{site_ids, dry_run, idempotency_key}: estimate the group, or start one run per site."""
    from apps.aigen import bulk

    ids = request.data.get("site_ids")
    if not isinstance(ids, list) or not ids or len(ids) > 500 or not all(isinstance(i, int) for i in ids):
        return _bad("site_ids: a list of up to 500 site ids")
    specs = list(GenerationSpec.objects.filter(site__in=sites_for(request.user), site_id__in=ids)
                 .select_related("site__domain"))  # fmt: skip
    missing = sorted(set(ids) - {s.site_id for s in specs})
    if request.data.get("dry_run", True) is not False:
        return _guarded(lambda: Response({**bulk.estimate_group(specs), "without_spec": missing}))
    key = str(request.data.get("idempotency_key") or "")[:60]
    if not key:
        return _bad("idempotency_key: required to start a group")
    return _guarded(lambda: Response({**bulk.start_group(specs, request.user, key), "without_spec": missing}))


@api_view(["POST"])
def bulk_runs(request):
    """{run_ids, action: pause | resume | cancel} on exactly these runs."""
    from apps.aigen import bulk

    ids, action = request.data.get("run_ids"), request.data.get("action")
    if action not in ("pause", "resume", "cancel"):
        return _bad("action: pause, resume or cancel")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids):
        return _bad("run_ids: a list of run ids")
    runs = bulk.group_runs(ids, sites_for(request.user))
    return Response(bulk.act_on_group(runs, action, request.user))


# --- media ----------------------------------------------------------------------------------------------

MEDIA_FIELDS = (
    "license",
    "license_proof_url",
    "attribution",
    "expires_at",
    "allowed_domains",
    "original_url",
    "depicts_real_people",
    "shows_third_party_brands",
    "alt",
    "notes",
)


def media_json(a) -> dict:
    return {
        "id": a.pk,
        "site": a.site_id,
        "source_kind": a.source_kind,
        "provider": a.provider,
        "filename": a.filename,
        "mime": a.mime,
        "width": a.width,
        "height": a.height,
        "size": a.size,
        "sha256": a.sha256,
        "license": a.license,
        "license_proof_url": a.license_proof_url,
        "attribution": a.attribution,
        "expires_at": a.expires_at,
        "allowed_domains": a.allowed_domains,
        "original_url": a.original_url,
        "depicts_real_people": a.depicts_real_people,
        "shows_third_party_brands": a.shows_third_party_brands,
        "alt": a.alt,
        "status": a.status,
        "notes": a.notes,
        "rights_confirmed_by": getattr(a.rights_confirmed_by, "username", None),
        "rights_confirmed_at": a.rights_confirmed_at,
        "created_at": a.created_at,
        "problems": a.rights_problems(a.site.domain.name),
        "url": f"/api/ai-generator/media/{a.pk}/file/",
    }


def _media(request, pk):
    from apps.aigen.models import MediaAsset

    return get_object_or_404(
        MediaAsset.objects.filter(site__in=sites_for(request.user)).select_related(
            "site__domain", "rights_confirmed_by"
        ),
        pk=pk,
    )


def _media_fields(data) -> dict:
    from apps.aigen.models import MediaAsset

    out = {k: data[k] for k in MEDIA_FIELDS if k in data}
    if "license" in out and out["license"] not in MediaAsset.License.values:
        raise ValidationError({"license": [f"One of {', '.join(MediaAsset.License.values)}"]})
    for flag in ("depicts_real_people", "shows_third_party_brands"):
        if flag in out:
            out[flag] = str(out[flag]).lower() in ("true", "1", "yes", "on")
    if "expires_at" in out:
        out["expires_at"] = out["expires_at"] or None
    for key in ("allowed_domains", "alt"):
        if key in out and isinstance(out[key], str):
            import json

            try:
                out[key] = json.loads(out[key] or ("[]" if key == "allowed_domains" else "{}"))
            except ValueError as exc:
                raise ValidationError({key: ["JSON"]}) from exc
    return out


@api_view(["GET", "POST"])
def site_media(request, site_id):
    from apps.aigen import media
    from apps.aigen.models import MediaAsset

    site = _site(request, site_id)
    if request.method == "GET":
        assets = MediaAsset.objects.filter(site=site).select_related("site__domain", "rights_confirmed_by")
        return Response([media_json(a) for a in assets])
    upload = request.FILES.get("file")
    if upload is None:
        return _bad("file: an image")
    if upload.size > media.MAX_BYTES:
        return _bad(f"Images up to {media.MAX_BYTES // 1024 // 1024} MB")

    def do():
        fields = _media_fields(request.data)
        if "license" not in fields:
            raise ValidationError({"license": ["Say where the image comes from and under which licence"]})
        asset = media.ingest(
            site, upload.read(), upload.name, request.user, source_kind=MediaAsset.Source.UPLOAD, **fields
        )
        return Response(media_json(asset), status=201)

    return _guarded(do)


@api_view(["GET", "PATCH"])
def media_detail(request, pk):
    from apps.aigen.models import MediaAsset

    asset = _media(request, pk)
    if request.method == "GET":
        return Response(media_json(asset))

    def do():
        fields = _media_fields(request.data)
        for k, v in fields.items():
            setattr(asset, k, v)
        if fields.keys() - {"alt", "notes"}:  # what the rights rest on changed: confirm again
            asset.status, asset.rights_confirmed_by, asset.rights_confirmed_at = MediaAsset.Status.PENDING, None, None
        asset.full_clean()
        asset.save()
        AuditLog.record(
            AuditLog.Kind.CONFIG, asset, actor=request.user, action="aigen_media_updated", fields=sorted(fields)
        )
        return Response(media_json(asset))

    return _guarded(do)


@api_view(["POST"])
def media_review(request, pk, decision):
    from apps.aigen import media

    asset = _media(request, pk)
    if not services.can_approve(request.user):
        return _bad("Confirming image rights needs the approve permission", 403)
    return _guarded(
        lambda: Response(
            media_json(
                media.review(
                    asset, request.user, approve=decision == "approve", notes=str(request.data.get("notes", ""))[:2000]
                )
            )
        )
    )


@api_view(["GET"])
def media_file(request, pk):
    from django.http import FileResponse

    asset = _media(request, pk)
    response = FileResponse(open(asset.path, "rb"), content_type=asset.mime)
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["Cache-Control"] = "private, max-age=3600"
    return response


@api_view(["POST"])
def media_stock(request, site_id):
    """{query} → candidates; {candidate} → the image imported with its licence (pending rights review)."""
    from apps.aigen import media
    from apps.aigen.models import MediaAsset

    site = _site(request, site_id)
    adapter = media.stock_adapter()
    if adapter is None:
        return _bad("No stock provider is configured (AIGEN_STOCK_PROVIDER)", 503)
    if request.data.get("candidate"):

        def do():
            blob, cand = adapter.fetch(str(request.data["candidate"]))
            asset = media.ingest(
                site,
                blob,
                f"{cand.id}.img",
                request.user,
                source_kind=MediaAsset.Source.STOCK,
                provider=adapter.name,
                original_url=cand.preview_url,
                license=MediaAsset.License.STOCK,
                license_proof_url=cand.proof_url,
                attribution=cand.attribution,
            )
            return Response(media_json(asset), status=201)

        return _guarded(do)
    query = str(request.data.get("query") or "").strip()[:100]
    if not query:
        return _bad("query: what to look for")
    return Response([c.__dict__ for c in adapter.search(query)])


@api_view(["POST"])
def media_generate(request, site_id):
    """{prompt} → a generated image, pending: an approver confirms the rights before it can be published."""
    from apps.aigen import media
    from apps.aigen.models import MediaAsset

    site = _site(request, site_id)
    generator = media.image_generator()
    if generator is None:
        return _bad("No image generation provider is configured (AIGEN_IMAGE_PROVIDER)", 503)
    prompt = str(request.data.get("prompt") or "").strip()[:1000]
    if not prompt:
        return _bad("prompt: what the image shows")

    def do():
        asset = media.ingest(
            site,
            generator.generate(prompt),
            "generated.png",
            request.user,
            source_kind=MediaAsset.Source.GENERATED,
            provider=generator.name,
            license=MediaAsset.License.GENERATED,
            notes=f"Prompt: {prompt}",
        )
        return Response(media_json(asset), status=201)

    return _guarded(do)
