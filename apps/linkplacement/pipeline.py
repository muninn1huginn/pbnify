"""The placement's jobs, on the platform's job engine (resumable steps, retries, a log per step).

link_placement_prepare (queue "generation"): validate → check the donor → build the site without this
placement (the base) → analyze the page → Claude → apply the change to a copy of the base (the preview) →
check the preview → a new revision → review. Its mode says where the change comes from: "generate" (Claude),
"edit" (an operator's edit, in the job's params) or "preview" (the current revision again, when its preview is
gone); the last two skip the analysis and Claude.

link_placement_publish (queue "deploy", it needs the deploy key): wait until nothing else changes the site →
put the approved revision in the site → the platform's build and upload (which applies every placement in the
site) → activate → check the live HTML. Until the release is activated the site is unchanged, and a failure puts
the placement back as it was; after it, the placement stays in the site (it is live) and can be rolled back.

link_placement_verify (queue "monitoring"): the live check alone, after a deploy or once a day.
"""

import re
import shutil
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.aigen.providers import ProviderError, backoff
from apps.builder.look import Look
from apps.core.jobs import StepContext, StepRetry, register_pipeline
from apps.core.models import AuditLog
from apps.core.ratelimit import RateLimited
from apps.deploy import services as deploy
from apps.sites.models import Site

from . import donors, markup, writing
from .checks import preview_checks
from .models import LinkPlacementSettings, Placement, PlacementRevision
from .overlay import apply_change, html_files, link_tree, read, refresh_manifest
from .safety import donor_path, page_file
from .verify import verify

PREPARE, PUBLISH, VERIFY = "link_placement_prepare", "link_placement_publish", "link_placement_verify"
S = Placement.Status
T = Placement.Type
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
OTHER_PAGES = 40
TEMPLATE_CANDIDATES = 300
VERIFY_ATTEMPTS = 3


def preview_root(placement) -> Path:
    return Path(settings.LINK_PREVIEW_ROOT) / f"p{placement.pk}"


def _placement(ctx: StepContext) -> Placement:
    return Placement.objects.select_related(
        "acceptor", "plan", "current_revision", "approved_revision", "published_revision",
        "donor_site__domain", "donor_site__server__provider",
    ).get(pk=ctx.job.object_id)  # fmt: skip


def _halted(ctx: StepContext) -> str:
    """An earlier step ended the job's work (the page does not fit): the rest of the steps do nothing."""
    for output in ctx.job.steps.filter(order__lt=ctx.step.order).values_list("output", flat=True):
        if (output or {}).get("halt"):
            return output["halt"]
    return ""


def _mode(ctx: StepContext) -> str:
    return ctx.job.params.get("mode", "generate")


def prepare_step(status: str | None = None, *, modes=("generate", "edit", "preview")):
    """A prepare step: skipped in other modes or after a halt; a transient Claude error retries with backoff;
    any other failure marks the placement failed with the reason."""

    def deco(fn):
        def wrapped(ctx: StepContext):
            placement = _placement(ctx)
            if placement.job_id != ctx.job.pk:
                return {"skipped": "a newer job took over this placement"}
            if _mode(ctx) not in modes:
                return {"skipped": f"not in {_mode(ctx)} mode"}
            if halt := _halted(ctx):
                return {"skipped": halt}
            try:
                if status and placement.status != status:
                    placement.set_status(status)
                return fn(ctx, placement) or {}
            except (StepRetry, RateLimited):
                raise
            except ProviderError as exc:
                if exc.transient and ctx.step.attempts <= settings.AIGEN_MAX_RETRIES:
                    raise StepRetry(str(exc), countdown=max(exc.retry_after, backoff(ctx.step.attempts))) from exc
                placement.set_status(S.FAILED, error=str(exc))
                raise
            except Exception as exc:
                placement.set_status(S.FAILED, error=f"{fn.__name__}: {exc}")
                raise

        wrapped.__name__ = fn.__name__
        return wrapped

    return deco


# --- prepare ---------------------------------------------------------------------------------------------


@prepare_step()
def validate_input(ctx, placement):
    from .services import placement_errors

    errors = placement_errors(placement, user=ctx.job.started_by)
    if errors:
        raise ValueError("; ".join(f"{k}: {v}" for k, v in errors.items()))
    if _mode(ctx) == "generate":
        cfg = LinkPlacementSettings.current()
        writing = Placement.objects.filter(status__in=[S.ANALYZING, S.GENERATING]).exclude(pk=placement.pk)
        on_site = writing.filter(donor_site=placement.donor_site).count()
        if on_site >= cfg.max_per_site:
            raise StepRetry(
                f"queued: {on_site} placement(s) on this site being written (at most {cfg.max_per_site})", 20
            )
        if (count := writing.count()) >= cfg.max_parallel:
            raise StepRetry(f"queued: {count} placement(s) being written (at most {cfg.max_parallel})", 20)
    return {"mode": _mode(ctx)}


@prepare_step()
def check_donor(ctx, placement):
    found = donors.problems(placement.donor_site, check_busy=False)
    if found:
        raise ValueError("The donor cannot take a placement now: " + "; ".join(found))
    return {"site": placement.donor_site.domain.name, "release": placement.donor_site.current_release}


@prepare_step(S.ANALYZING)
def load_content(ctx, placement):
    """The site as it is deployed, without this placement: built fresh, exactly like a deploy builds it."""
    base = preview_root(placement) / f"base-j{ctx.job.pk}"
    if not base.is_dir():
        result = deploy.build(placement.donor_site, f"lp{placement.pk}j{ctx.job.pk}", exclude_placement=placement.pk)
        if result.problems:
            shutil.rmtree(result.path, ignore_errors=True)
            raise ValueError("The site does not build: " + "; ".join(result.problems[:5]))
        base.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(result.path), base)
    for old in base.parent.glob("base-j*"):
        if old != base and not _in_use(placement, old):
            shutil.rmtree(old, ignore_errors=True)
    return {"base": str(base)}


def _in_use(placement, path: Path) -> bool:
    return str(path) in (placement.preview.get("base"), placement.preview.get("root"))


def _title(text: str) -> str:
    m = TITLE.search(text[:20000])
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


def _path_of(rel: str) -> str:
    return "/" + rel.removesuffix("index.html")


@prepare_step(S.ANALYZING, modes=("generate",))
def analyze_page(ctx, placement):
    base = Path(ctx.output_of("load_content")["base"])
    site = placement.donor_site
    files = [f for f in html_files(base) if f not in ("404.html",) and not f.startswith(".")]
    out = {"label_class": "" if site.kind == Site.Kind.WAYBACK else Look.for_site(site).cls.get("disclosure", "")}
    if placement.placement_type == T.NEW_PAGE:
        candidates = [f for f in files if f != "index.html"][:TEMPLATE_CANDIDATES]
        scored = sorted(((markup.template_score(read(base, f)), f) for f in candidates), reverse=True)
        if not scored or scored[0][0] == 0:
            raise ValueError("The site has no inner page with a main text to build the new page from")
        out["template_file"] = scored[0][1]
        out["taken"] = sorted({f.split("/")[0] for f in files if "/" in f})
        out["analysis"] = markup.analyze(read(base, "index.html")) if "index.html" in files else {}
    else:
        if placement.placement_type == T.HOMEPAGE:
            rel = "index.html"
            if rel not in files:
                raise ValueError("The site has no home page")
        else:
            rel = page_file(base, donor_path(site.domain.name, placement.source_page_url))
        page = read(base, rel)
        out["file"], out["path"] = rel, _path_of(rel)
        out["analysis"] = markup.analyze(page)
        main = markup.main_content(markup.parse(page))
        out["classes"] = {s["id"]: markup.classes_near(main, s)["p"] for s in out["analysis"]["sections"]}
    current = out.get("file")
    out["other_pages"] = [{"path": _path_of(f), "title": _title(read(base, f))} for f in files if f != current][
        :OTHER_PAGES
    ]
    ctx.log(f"{out.get('file') or out.get('template_file')}: {len(out['analysis'].get('sections') or [])} section(s)")
    return out


@prepare_step(S.GENERATING, modes=("generate",))
def generate_content(ctx, placement):
    found = ctx.output_of("analyze_page")
    cfg = LinkPlacementSettings.current()
    answer = writing.ask(placement, found, key=f"lp{placement.pk}:j{ctx.job.pk}",
                         notes=ctx.job.params.get("notes", ""))  # fmt: skip
    data = answer["data"]
    if placement.placement_type != T.NEW_PAGE and (not data["fits"] or data["relevance"] < cfg.min_relevance):
        suggestion = {"relevance": data["relevance"], "reason": data["reason"],
                      "alternative_page": data.get("alternative_page", ""),
                      "new_page_topic": data.get("new_page_topic", "")}  # fmt: skip
        why = (
            f"The page does not fit the acceptor (relevance {data['relevance']} < {cfg.min_relevance}): "
            f"{data['reason']}"
        )
        placement.set_status(S.FAILED, error=why, suggestion=suggestion)
        return {"halt": why, "suggestion": suggestion}
    change = writing.change_from(placement, found, data, answer["ctx"], cfg)
    analysis = {k: data.get(k) for k in ("reason", "relevance", "section_id")}
    analysis["sections"] = [{"id": s["id"], "heading": s["heading"], "words": s["words"]}
                            for s in (found.get("analysis") or {}).get("sections") or []]  # fmt: skip
    return {"change": change, "analysis": analysis, "model": answer["model"],
            "prompt_version": answer["prompt_version"]}  # fmt: skip


def _change(ctx, placement) -> dict:
    mode = _mode(ctx)
    if mode == "generate":
        return ctx.output_of("generate_content")["change"]
    if mode == "edit":
        return ctx.job.params["change"]
    return placement.current_revision.change


@prepare_step()
def apply_draft(ctx, placement):
    base = Path(ctx.output_of("load_content")["base"])
    preview = preview_root(placement) / f"preview-j{ctx.job.pk}"
    shutil.rmtree(preview, ignore_errors=True)
    link_tree(base, preview)
    site = placement.donor_site
    applied = apply_change(preview, _change(ctx, placement), placement.pk, base_url=site.base_url,
                           host=site.domain.name)  # fmt: skip
    if applied.problems:
        raise ValueError("; ".join(applied.problems))
    refresh_manifest(preview, applied.changed)
    return {"preview": str(preview), "changed": applied.changed, "notes": applied.notes}


@prepare_step()
def validate_html(ctx, placement):
    draft = ctx.output_of("apply_draft")
    checks = preview_checks(Path(draft["preview"]), Path(ctx.output_of("load_content")["base"]),
                            _change(ctx, placement), placement.pk, draft["changed"],
                            placement.donor_site.base_url,
                            duplicate_confirmed=placement.duplicate_confirmed_at is not None)  # fmt: skip
    failed = [c for c in checks if not c["ok"]]
    ctx.log(f"{len(checks) - len(failed)}/{len(checks)} checks passed")
    return {"checks": checks}


@prepare_step()
def create_revision(ctx, placement):
    draft = ctx.output_of("apply_draft")
    mode = _mode(ctx)
    if mode == "preview":
        revision = placement.current_revision
    else:
        revision = placement.revisions.filter(analysis__job=ctx.job.pk).first()  # a re-run after a crash
        if revision is None:
            generated = ctx.output_of("generate_content") if mode == "generate" else {}
            if mode == "edit":  # the page's sections stay known for the next edit
                generated = {"analysis": {"sections": (placement.current_revision.analysis or {}).get("sections", [])}}
            revision = PlacementRevision.next_for(
                placement,
                change=_change(ctx, placement),
                author_kind=PlacementRevision.Author.AI if mode == "generate" else PlacementRevision.Author.OPERATOR,
                author=None if mode == "generate" else ctx.job.started_by,
                model=generated.get("model", ""),
                prompt_version_id=generated.get("prompt_version"),
                analysis={**generated.get("analysis", {}), "job": ctx.job.pk},
                checks=ctx.output_of("validate_html")["checks"],
                note=ctx.job.params.get("note", "")[:255],
            )
    preview = {"revision": revision.pk, "root": draft["preview"], "base": ctx.output_of("load_content")["base"],
               "changed": draft["changed"], "notes": draft["notes"],
               "checks": ctx.output_of("validate_html")["checks"]}  # fmt: skip
    Placement.objects.filter(pk=placement.pk).update(current_revision=revision, preview=preview,
                                                     page_path=revision.page, updated_at=timezone.now())  # fmt: skip
    for old in preview_root(placement).glob("preview-j*"):
        if str(old) != draft["preview"]:
            shutil.rmtree(old, ignore_errors=True)
    return {"revision": revision.number}


@prepare_step()
def await_approval(ctx, placement):
    placement.refresh_from_db()
    if _mode(ctx) == "preview":
        placement.set_status(ctx.job.params.get("restore_status", S.READY_FOR_REVIEW))
        return {"status": placement.status}
    blockers = placement.current_revision.blockers
    error = (
        ("The preview has problems: " + "; ".join(f"{b['code']}: {b['detail']}" for b in blockers)) if blockers else ""
    )
    placement.set_status(S.READY_FOR_REVIEW, error=error, submitted_at=None, suggestion={})
    from .services import refresh_plan

    refresh_plan(placement.plan)
    return {"status": placement.status, "blockers": len(blockers)}


@register_pipeline(PREPARE)
def prepare_steps():
    return [
        ("validate_input", validate_input),
        ("check_donor", check_donor),
        ("load_content", load_content),
        ("analyze_page", analyze_page),
        ("generate_content", generate_content),
        ("apply_draft", apply_draft),
        ("validate_html", validate_html),
        ("create_revision", create_revision),
        ("await_approval", await_approval),
    ]


# --- publish -----------------------------------------------------------------------------------------------


def publish_step(*, live: bool):
    """A publish step. A failure before the release is live puts the placement back as it was (approved, the
    site unchanged); after it, the placement is failed but stays in the site, which is what visitors get."""

    def deco(fn):
        def wrapped(ctx: StepContext):
            placement = _placement(ctx)
            try:
                return fn(ctx, placement) or {}
            except (StepRetry, RateLimited):
                raise
            except Exception as exc:
                if live:
                    placement.set_status(S.FAILED, error=f"{fn.__name__}: {exc}")
                else:
                    _restore(ctx, placement, f"Deploy failed, the site is unchanged: {exc}")
                raise

        wrapped.__name__ = fn.__name__
        return wrapped

    return deco


def _restore(ctx, placement, error: str) -> None:
    lock = ctx.job.steps.filter(name="lock_site", status="done").values_list("output", flat=True).first()
    with transaction.atomic():
        row = Placement.locked(placement.pk)
        if lock:
            row.published_revision_id = lock["previous"]["published_revision"]
            row.in_site = lock["previous"]["in_site"]
        row.set_status(S.APPROVED if row.approved_revision_id else S.FAILED, error=error,
                       published_revision_id=row.published_revision_id, in_site=row.in_site)  # fmt: skip


@publish_step(live=False)
def lock_site(ctx, placement):
    """Wait for whatever else is changing the site, then put the approved revision in it."""
    if placement.status not in (S.APPROVED, S.DEPLOYING) or placement.approved_revision is None:
        raise ValueError(f"The placement is {placement.get_status_display().lower()}, not approved")
    site = placement.donor_site
    found = donors.problems(site, check_busy=False)
    if found:
        raise ValueError("The donor cannot be deployed now: " + "; ".join(found))
    busy = donors.busy_job(site, exclude_job=ctx.job.pk, before=ctx.job)
    if busy is not None:
        raise StepRetry(f"waiting for job #{busy.pk} ({busy.job_type}) on {site}", countdown=30)
    with transaction.atomic():
        row = Placement.locked(placement.pk)
        previous = {"published_revision": row.published_revision_id, "in_site": row.in_site,
                    "release": site.current_release}  # fmt: skip
        row.set_status(S.DEPLOYING, published_revision_id=row.approved_revision_id, in_site=True)
    return {"previous": previous, "revision": placement.approved_revision_id}


@publish_step(live=False)
def build_and_upload(ctx, placement):
    release = deploy.build_and_upload(placement.donor_site)
    return {"release": release}


@publish_step(live=True)
def activate(ctx, placement):
    site = placement.donor_site
    release = ctx.output_of("build_and_upload")["release"]
    deploy.activate_release(site, release)
    placement.set_status(S.DEPLOYING, deployed_release=release)
    health = deploy.health_check(site)
    ctx.log(f"release {release} active; health {'ok' if health['ok'] else health['problems']}")
    return {"release": release, "health_ok": health["ok"]}


@publish_step(live=True)
def verify_live(ctx, placement):
    result = verify(placement)
    if not result.ok and ctx.step.attempts < VERIFY_ATTEMPTS:  # a cache or a slow reload may lag behind
        raise StepRetry("the live page does not match yet: " + _failed(result), countdown=30)
    if not result.ok:
        raise ValueError("verification failed: " + _failed(result))
    placement.set_status(S.PUBLISHED, published_at=placement.published_at or timezone.now())
    AuditLog.record(AuditLog.Kind.CONFIG, placement, actor=ctx.job.started_by, action="link_placement_published",
                    release=placement.deployed_release, revision=placement.published_revision.number)  # fmt: skip
    from .services import refresh_plan

    refresh_plan(placement.plan)
    return {"verification": result.pk, "ok": True}


def _failed(result) -> str:
    return "; ".join(f"{c['code']} ({c['detail']})" for c in result.checks if not c["ok"])


@register_pipeline(PUBLISH)
def publish_steps():
    return [
        ("lock_site", lock_site),
        ("build_and_upload", build_and_upload),
        ("activate", activate),
        ("verify_live", verify_live),
    ]


def verify_only(ctx):
    placement = _placement(ctx)
    if not placement.in_site or placement.published_revision is None:
        return {"skipped": "not in the site"}
    result = verify(placement)
    if not result.ok:
        placement.set_status(placement.status, error="The last live check failed: " + _failed(result))
    elif placement.error.startswith("The last live check failed"):
        placement.set_status(placement.status)
    return {"verification": result.pk, "ok": result.ok}


@register_pipeline(VERIFY)
def verify_steps():
    return [("verify", verify_only)]
