"""A site's Migration tab (apps.migration): start with the declaration, scan, pick pages, import, preview,
approve. Everything on a site the user may see; approving for deploy is an admin's, as an AI release's is."""

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from apps.core.models import Job
from apps.migration import render, services
from apps.migration import translate as translation
from apps.migration.models import ATTESTATION_TEXT, MigrationJob, MigrationPage
from apps.projects.access import sites_for

from .permissions import IsAdmin
from .preview import preview_url

PAGE_SIZE = 100


def _site(request, pk):
    return get_object_or_404(sites_for(request.user).select_related("domain"), pk=pk)


def _job(request, pk) -> MigrationJob:
    return get_object_or_404(MigrationJob.objects.select_related("site__domain"), site=_site(request, pk))


def _bad(exc: ValidationError) -> Response:
    detail = exc.message_dict if hasattr(exc, "error_dict") else {"detail": exc.messages}
    return Response(detail, status=status.HTTP_400_BAD_REQUEST)


def job_json(job: MigrationJob) -> dict:
    pages = job.pages.values("status", "selected")
    types = [services.SCAN, services.IMPORT, services.TRANSLATE]
    task = (Job.objects.filter(job_type__in=types, object_id=str(job.site_id), content_type__model="site")
            .order_by("-created_at").first())  # fmt: skip
    return {
        "site": job.site_id, "source_url": job.source_url, "source_host": job.source_host, "mode": job.mode,
        "max_pages": job.max_pages, "status": job.status, "error": job.error, "analysis": job.analysis,
        "attested_by": job.attested_by.username if job.attested_by else None, "attested_at": job.attested_at,
        "pages": {"found": len(pages), "saved": sum(p["status"] == "saved" for p in pages),
                  "failed": sum(p["status"] == "failed" for p in pages),
                  "selected": sum(p["selected"] and p["status"] == "saved" for p in pages)},
        "assets": {"saved": job.assets.filter(ok=True).count(), "failed": job.assets.filter(ok=False).count()},
        "bytes_downloaded": job.bytes_downloaded, "snapshot_hash": job.snapshot_hash,
        "artifact_hash": job.artifact_hash, "approved_hash": job.approved_hash, "report": job.report,
        "approved_by": job.approved_by.username if job.approved_by else None, "approved_at": job.approved_at,
        "preview": preview_url(job.site_id, "migration") if job.artifact_hash else None,
        "task": {"id": task.pk, "type": task.job_type, "status": task.status, "error": task.error} if task else None,
        "profile": job.profile_id, "advanced": job.advanced, "rules": job.rules.count(), "rules_hash": job.rules_hash,
        "translate": job.translate, "source_lang": job.source_lang, "detected_lang": translation.source_lang(job),
        "target_langs": job.target_langs, "translate_mode": job.translate_mode,
        "translate_metadata": job.translate_metadata, "translate_slugs": job.translate_slugs,
        "glossary": job.glossary, "translation": job.translation,
        "render_js": job.render_js, "renderer_available": render.enabled(), "strip_scripts": job.strip_scripts,
    }  # fmt: skip


@api_view(["GET"])
def migration(request, pk: int):
    """The site's migration, or {"migration": null, "attestation": the text to confirm} before one starts;
    "renderer": whether pages written by JavaScript can be rendered."""
    site = _site(request, pk)
    job = MigrationJob.objects.filter(site=site).select_related("site__domain", "attested_by", "approved_by").first()
    return Response({"migration": job_json(job) if job else None, "attestation": ATTESTATION_TEXT,
                     "renderer": render.enabled()})  # fmt: skip


@api_view(["POST"])
def migration_start(request, pk: int):
    """{"source_url", "attested": true, "mode": "full"|"selected", "max_pages", "render_js", "strip_scripts"}: a new
    migration."""
    site = _site(request, pk)
    d = request.data
    try:
        job = services.start(site, request.user, source_url=str(d.get("source_url") or ""),
                             attested=d.get("attested") is True, mode=d.get("mode") or "full",
                             max_pages=d.get("max_pages") or 200, render_js=d.get("render_js") is True,
                             strip_scripts=d.get("strip_scripts") is True)  # fmt: skip
    except ValidationError as exc:
        return _bad(exc)
    return Response(job_json(job), status=status.HTTP_201_CREATED)


@api_view(["GET"])
def migration_pages(request, pk: int):
    """?q=&status=&page=: the pages found, 100 a page."""
    job = _job(request, pk)
    rows = job.pages.all()
    if q := request.query_params.get("q", "").strip():
        rows = rows.filter(Q(url__icontains=q) | Q(path__icontains=q))
    if st := request.query_params.get("status"):
        rows = rows.filter(status=st)
    page = max(1, int(request.query_params["page"])) if request.query_params.get("page", "").isdigit() else 1
    return Response({"count": rows.count(), "results": list(
        rows.values("id", "url", "path", "status", "selected", "http_status", "size", "error")
        [(page - 1) * PAGE_SIZE : page * PAGE_SIZE])})  # fmt: skip


@api_view(["POST"])
def migration_select(request, pk: int):
    """{"ids": [...], "selected": bool} or {"all": true, "selected": bool}: which pages the site gets."""
    job = _job(request, pk)
    on = bool(request.data.get("selected"))
    if request.data.get("all") is True:
        n = job.pages.filter(status=MigrationPage.Status.SAVED).update(selected=on)
    else:
        ids = [int(i) for i in request.data.get("ids") or [] if str(i).isdigit()]
        n = services.select(job, ids, on)
    return Response({"changed": n})


@api_view(["POST"])
def migration_import(request, pk: int):
    """Import the selected pages up to a build (steps already done are not redone)."""
    job = _job(request, pk)
    try:
        task = services.run(job, request.user, services.IMPORT)
    except ValidationError as exc:
        return _bad(exc)
    return Response({"job": task.pk, "status": task.status}, status=status.HTTP_202_ACCEPTED)


@api_view(["POST"])
@permission_classes([IsAdmin])
def migration_approve(request, pk: int):
    """{"accept_incomplete": bool}: the last build is the one the site deploys (Launch or Redeploy after)."""
    job = _job(request, pk)
    try:
        job = services.approve(job, request.user, accept_incomplete=request.data.get("accept_incomplete") is True)
    except ValidationError as exc:
        return _bad(exc)
    return Response(job_json(job))


# --- stage 2: brand profiles, rules, dry run, diff -----------------------------------------------------------
PROFILE_FIELDS = ("name", "old_brand", "new_brand", "old_domain", "new_domain", "old_company", "new_company",
                  "old_email", "new_email", "old_phone", "new_phone", "dictionary")  # fmt: skip
RULE_FIELDS = ("id", "find", "replace", "kind", "match", "scope", "pages", "priority", "enabled")


def profile_json(p) -> dict:
    return {"id": p.pk, "project": p.project_id, **{f: getattr(p, f) for f in PROFILE_FIELDS}}


def _profile_data(request) -> dict:
    data = {f: request.data[f] for f in PROFILE_FIELDS if f in request.data}
    if "dictionary" in data:
        rows = data["dictionary"] if isinstance(data["dictionary"], list) else []
        data["dictionary"] = [{"find": str(r.get("find", ""))[:500], "replace": str(r.get("replace", ""))[:500]}
                              for r in rows if isinstance(r, dict) and r.get("find")][:500]  # fmt: skip
    for f in PROFILE_FIELDS[:-1]:
        if f in data:
            data[f] = str(data[f] or "").strip()[:250]
    return data


@api_view(["GET", "POST"])
def brand_profiles(request):
    """The brand profiles the user may use; POST a new one ({"project"} required for an operator)."""
    from apps.migration.models import BrandReplacementProfile
    from apps.projects.access import is_admin, projects_for

    if request.method == "GET":
        return Response([profile_json(p) for p in services.profiles_for(request.user)])
    data = _profile_data(request)
    if not data.get("name"):
        return Response({"name": ["A name"]}, status=400)
    project = request.data.get("project")
    if project is not None and not projects_for(request.user).filter(pk=project).exists():
        return Response({"project": ["No such project"]}, status=400)
    if project is None and not is_admin(request.user):
        return Response({"project": ["Choose the project it is for"]}, status=400)
    p = BrandReplacementProfile.objects.create(project_id=project, created_by=request.user, **data)
    return Response(profile_json(p), status=201)


@api_view(["PATCH", "DELETE"])
def brand_profile(request, pk: int):
    p = get_object_or_404(services.profiles_for(request.user), pk=pk)
    if request.method == "DELETE":
        p.delete()
        return Response(status=204)
    for k, v in _profile_data(request).items():
        setattr(p, k, v)
    p.save()
    return Response(profile_json(p))


@api_view(["PATCH"])
def migration_settings(request, pk: int):
    """{"profile": id|null, "advanced": bool (admins), "render_js": bool, "strip_scripts": bool}: what the next
    build (or scan) applies.
    Rendering takes effect on pages not yet saved: a scan already done is redone by starting the migration again."""
    from apps.projects.access import is_admin

    job = _job(request, pk)
    if "profile" in request.data:
        pid = request.data["profile"]
        job.profile = get_object_or_404(services.profiles_for(request.user), pk=pid) if pid else None
    if "advanced" in request.data:
        if not is_admin(request.user):
            return Response({"detail": "Only admins switch the Advanced mode"}, status=403)
        job.advanced = request.data["advanced"] is True
    if "render_js" in request.data:
        if request.data["render_js"] is True and not render.enabled():
            return Response({"render_js": ["Rendering is not set up on this platform"]}, status=400)
        job.render_js = request.data["render_js"] is True
    if "strip_scripts" in request.data:
        job.strip_scripts = request.data["strip_scripts"] is True
    job.save(update_fields=["profile", "advanced", "render_js", "strip_scripts", "updated_at"])
    return Response(job_json(job))


@api_view(["GET", "POST"])
def migration_rules(request, pk: int):
    job = _job(request, pk)
    if request.method == "GET":
        return Response(list(job.rules.values(*RULE_FIELDS)))
    try:
        rule = services.save_rule(job, request.data, request.user)
    except ValidationError as exc:
        return _bad(exc)
    return Response({f: getattr(rule, f) if f != "id" else rule.pk for f in RULE_FIELDS}, status=201)


@api_view(["PATCH", "DELETE"])
def migration_rule(request, pk: int, rule_id: int):
    job = _job(request, pk)
    rule = get_object_or_404(job.rules, pk=rule_id)
    if request.method == "DELETE":
        rule.delete()
        return Response(status=204)
    try:
        rule = services.save_rule(job, request.data, request.user, rule)
    except ValidationError as exc:
        return _bad(exc)
    return Response({f: getattr(rule, f) if f != "id" else rule.pk for f in RULE_FIELDS})


@api_view(["POST"])
def migration_rules_bulk(request, pk: int):
    """{"rules": [{find, replace, kind?, match?, scope?, priority?}], "replace": bool}: all or none."""
    job = _job(request, pk)
    rows = request.data.get("rules")
    if not isinstance(rows, list) or not rows:
        return Response({"rules": ["A list of rules"]}, status=400)
    out = services.add_rules(job, [r for r in rows if isinstance(r, dict)], request.user,
                             replace_all=request.data.get("replace") is True)  # fmt: skip
    return Response(out, status=400 if out.get("errors") else 201)


@api_view(["GET"])
def migration_dry_run(request, pk: int):
    """What the rules would change, counted on the saved pages, before any build."""
    return Response(services.dry_run(_job(request, pk)))


@api_view(["GET"])
def migration_diff(request, pk: int, page_id: int):
    job = _job(request, pk)
    page = get_object_or_404(job.pages.filter(status=MigrationPage.Status.SAVED), pk=page_id)
    return Response({"page": page.url, "changes": services.diff(job, page)})


# --- stage 3: translation ------------------------------------------------------------------------------------
@api_view(["PATCH"])
def migration_translation(request, pk: int):
    """{"translate", "source_lang", "target_langs", "translate_mode", "translate_metadata", "glossary"}."""
    job = _job(request, pk)
    try:
        job = services.save_translation(job, request.data)
    except ValidationError as exc:
        return _bad(exc)
    return Response(job_json(job))


@api_view(["GET"])
def migration_estimate(request, pk: int):
    """What translating would send and cost (the memory's segments are free), before anything is paid for."""
    return Response(translation.estimate(_job(request, pk)))


@api_view(["POST"])
def migration_translate(request, pk: int):
    """Translate the missing segments, then build."""
    job = _job(request, pk)
    try:
        task = services.translate(job, request.user)
    except ValidationError as exc:
        return _bad(exc)
    return Response({"job": task.pk, "status": task.status}, status=status.HTTP_202_ACCEPTED)


@api_view(["GET", "POST"])
def migration_page_translation(request, pk: int, page_id: int):
    """GET ?lang=: the page's segments and translations. POST {"lang", "source", "target"}: a translation
    corrected by hand (into the memory: every page with that text gets it at the next build)."""
    job = _job(request, pk)
    page = get_object_or_404(job.pages.filter(status=MigrationPage.Status.SAVED), pk=page_id)
    lang = str(request.data.get("lang") if request.method == "POST" else request.query_params.get("lang") or "")
    if lang not in (job.target_langs or []):
        return Response({"lang": ["One of the migration's languages"]}, status=400)
    if request.method == "GET":
        return Response({"page": page.url, "lang": lang, "segments": services.translation_pairs(job, page, lang)})
    try:
        services.correct_translation(job, page, lang, str(request.data.get("source") or ""),
                                     str(request.data.get("target") or ""), request.user)  # fmt: skip
    except ValidationError as exc:
        return _bad(exc)
    return Response({"page": page.url, "lang": lang, "segments": services.translation_pairs(job, page, lang)})


# --- stage 3b: AI Rewrite --------------------------------------------------------------------------------------
REWRITE_FIELDS = ("id", "page_id", "lang", "source", "target", "instruction", "status", "error", "created_at")


def rewrite_json(r) -> dict:
    return {f: getattr(r, f) for f in REWRITE_FIELDS}


@api_view(["GET"])
def migration_blocks(request, pk: int, page_id: int):
    """?lang=: the page's blocks as the build has them (translated, before the rules), each with its rewrites;
    accepted rewrites of blocks that changed since are "stale" (no longer applied)."""
    from apps.migration.models import BlockRewrite
    from apps.migration.rewrite import page_blocks

    job = _job(request, pk)
    page = get_object_or_404(job.pages.filter(status=MigrationPage.Status.SAVED), pk=page_id)
    lang = request.query_params.get("lang", "")
    if lang and lang not in (job.target_langs or []):
        return Response({"lang": ["One of the migration's languages"]}, status=400)
    texts = page_blocks(job, page, lang)
    rows = {}
    for r in BlockRewrite.objects.filter(job=job, page=page, lang=lang).order_by("-created_at"):
        rows.setdefault(r.source, []).append(rewrite_json(r))
    stale = [r for t, rs in rows.items() if t not in set(texts) for r in rs if r["status"] == "accepted"]
    found = [{"text": t, "rewrites": rows.get(t, [])} for t in texts]
    return Response({"page": page.url, "lang": lang, "blocks": found, "stale": stale})


@api_view(["POST"])
def migration_rewrites(request, pk: int):
    """{"page", "lang", "text", "instruction"}: Claude rewrites the block (a job); it is proposed for review."""
    job = _job(request, pk)
    page = get_object_or_404(job.pages.filter(status=MigrationPage.Status.SAVED), pk=request.data.get("page"))
    try:
        d = request.data
        r = services.request_rewrite(job, page, str(d.get("lang") or ""), str(d.get("text") or ""),
                                     str(d.get("instruction") or ""), request.user)  # fmt: skip
    except ValidationError as exc:
        return _bad(exc)
    return Response(rewrite_json(r), status=status.HTTP_202_ACCEPTED)


@api_view(["PATCH"])
def migration_rewrite(request, pk: int, rewrite_id: int):
    """{"status": "accepted"|"rejected"}: an accepted rewrite goes in at the next build (Import)."""
    job = _job(request, pk)
    r = get_object_or_404(job.rewrites.select_related("page", "job__site"), pk=rewrite_id)
    try:
        r = services.review_rewrite(r, str(request.data.get("status") or ""), request.user)
    except ValidationError as exc:
        return _bad(exc)
    return Response(rewrite_json(r))
