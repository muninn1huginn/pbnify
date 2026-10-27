"""Preview → approval → deploy: the release manifest (exact revisions, design, slugs), its build, the approval of
exactly that build, and the hooks the platform's own launch/redeploy jobs call to rebuild and activate it.
"""

from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.models import AuditLog
from apps.core.tasks import enqueue_job
from apps.seo import technical

from ..builder import BuilderUnavailable, get_builder
from ..media import check_media
from ..models import (
    EditorialApproval,
    GeneratedPage,
    GenerationRun,
    GenerationSpec,
    MediaAsset,
    PageRevision,
    SiteRelease,
    content_hash,
)
from ..runtime import P, R
from .runs import can_approve


def page_row(page: GeneratedPage, revision: PageRevision | None = None) -> dict:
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


def release_manifest(run: GenerationRun, *, drafts: bool = False) -> dict:
    """What a release would contain now: every page with a current revision and no blockers. A locale without
    its home page is left out whole, so no published page links to a missing translation. `drafts`: every page
    with a current revision, checked or not (the Visual Editor's canvas, where a page is written: never a release)."""
    primary = run.snapshot["spec"]["primary_locale"]
    rows, excluded = [], []
    for page in run.pages.select_related("current_revision").order_by("position", "locale"):
        if page.archived_at:
            excluded.append({"page": page.pk, "logical_id": page.logical_id, "locale": page.locale, "why": "archived"})
            continue
        blockers = [i for i in page.qa.get("issues", []) if i["severity"] == "blocker"]
        unchecked = blockers or page.qa.get("revision") != page.current_revision_id
        if page.current_revision is None or (unchecked and not drafts):
            excluded.append(
                {
                    "page": page.pk,
                    "logical_id": page.logical_id,
                    "locale": page.locale,
                    "why": "blockers" if blockers else "no checked content",
                }
            )
            continue
        rows.append(page_row(page))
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


def media_files(pages: list[dict], *, editor: bool = False, srcset: bool = False) -> dict[int, dict]:
    """Asset id → what the builder needs to copy and show it (attribution when the licence asks for it), for every
    image of the pages (their media and their image blocks). `editor`: the Visual Editor's canvas, which shows the
    library's file (the console's origin, as the canvas) instead of the site's copy. `srcset`: with its narrower
    copies (media.variants) for smaller screens, as the site's own files beside it."""
    from ..media import page_images, variants

    ids = {m.get("asset") for p in pages for m in page_images(p["content"]) if isinstance(m.get("asset"), int)}
    out = {}
    for a in MediaAsset.objects.filter(pk__in=ids):
        own = f"/media/{a.sha256[:16]}.{a.path.rsplit('.', 1)[-1]}"  # the site's copy of it
        credit = a.attribution if a.license in (*a.NEEDS_ATTRIBUTION, a.License.STOCK) else ""
        out[a.pk] = {
            "path": a.path,
            "src": f"/api/ai-generator/media/{a.pk}/file/" if editor else own,
            "width": a.width,
            "height": a.height,
            "attribution": credit,
        }
        if srcset and not editor:
            stem = own.rsplit(".", 1)[0]
            out[a.pk]["variants"] = [{**v, "src": f"{stem}-{v['width']}w.webp"} for v in variants(a)]
    return out


def release_media_problems(manifest: dict, site) -> list[str]:
    """Rights are checked again when a release is approved and when it is deployed: they can expire."""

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
    pages = [page_row(revisions[p["revision"]].page, revisions[p["revision"]]) for p in manifest["pages"]]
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
        "media": media_files(pages, srcset=manifest.get("srcset", False)),
        "schema": manifest.get("schema", False),
        "css_hash": manifest.get("css_hash", False),
        "robots_comment": manifest.get("robots_comment", False),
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
    manifest["robots_comment"] = True  # robots.txt opens with a comment of the site's own, not one form for all
    manifest["srcset"] = True  # images with narrower copies for smaller screens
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
    previous = SiteRelease.objects.filter(run__site=site, status=SiteRelease.Status.DEPLOYED).exclude(pk=release.pk)
    from apps.redirects.auto import ai_release_live

    ai_release_live(site, previous.first(), release)  # pages that moved: redirects proposed (drafts)
    previous.update(status=SiteRelease.Status.SUPERSEDED)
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
