"""Starting a migration (with the operator's declaration), scanning, importing, approving the artifact."""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.jobs import create_job
from apps.core.models import AuditLog, Job
from apps.core.tasks import enqueue_job

from .models import ATTESTATION_TEXT, ATTESTATION_VERSION, MigrationJob, MigrationPage

QUEUE = "wayback"  # the network worker that restores archives: crawling is the same kind of work
SCAN, IMPORT = "migration_scan", "migration_import"


def check_source(url: str) -> tuple[str, str]:
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValidationError({"source_url": "A plain http(s) address of the site, e.g. https://example.com/"})
    host = parts.hostname.lower()
    if "." not in host:
        raise ValidationError({"source_url": "A full domain name"})
    return f"{parts.scheme}://{parts.netloc.lower()}{parts.path or '/'}", host


def start(site, user, *, source_url: str, attested: bool, mode: str = "full", max_pages: int = 200) -> MigrationJob:
    """A new migration of `site` from `source_url`. Each needs its own declaration: the operator owns the source
    or may copy, move and change its content. It is a declaration, not a check, and is kept in the audit log."""
    if not attested:
        raise ValidationError({"attested": "Confirm that you own the site or may copy, move and change its content"})
    url, host = check_source(url=source_url)
    if host in (site.domain.name, f"www.{site.domain.name}"):
        raise ValidationError({"source_url": "The source is the site's own new domain"})
    max_pages = max(1, min(int(max_pages or 0), settings.MIGRATION_MAX_PAGES))
    now = timezone.now()
    with transaction.atomic():
        MigrationJob.objects.filter(site=site).delete()  # a new migration starts clean (a new declaration too)
        job = MigrationJob.objects.create(
            site=site, source_url=url, source_host=host, mode=mode, max_pages=max_pages,
            attested_by=user, attested_at=now, attestation_text=ATTESTATION_TEXT,
            attestation_version=ATTESTATION_VERSION,
        )  # fmt: skip
        AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="migration_declared", source_domain=host,
                        source_url=url, text=ATTESTATION_TEXT, version=ATTESTATION_VERSION,
                        at=now.isoformat())  # fmt: skip
    run(job, user, SCAN if mode == MigrationJob.Mode.SELECTED else IMPORT)
    job.refresh_from_db()  # the steps may have run already (no worker in between: tests, dev)
    return job


def busy(job: MigrationJob) -> bool:
    return Job.objects.filter(job_type__in=[SCAN, IMPORT], object_id=str(job.site_id), content_type__model="site",
                              status__in=Job.ACTIVE).exists()  # fmt: skip


def run(job: MigrationJob, user, job_type: str = IMPORT) -> Job:
    """Scan (find and save the pages) or import (the rest, up to a build): steps already done are not redone."""
    if busy(job):
        raise ValidationError("A migration step is already running for this site")
    MigrationJob.objects.filter(pk=job.pk).update(status=MigrationJob.Status.ANALYZING, error="")
    task = create_job(job_type, job.site, user=user)
    enqueue_job(task, queue=QUEUE)
    return task


def select(job: MigrationJob, page_ids: list[int], selected: bool) -> int:
    return job.pages.filter(pk__in=page_ids).update(selected=selected)


def approve(job: MigrationJob, user, *, accept_incomplete: bool = False) -> MigrationJob:
    """The last build becomes the one to deploy (the preview showed it). Pages or files that failed must be
    accepted explicitly: an incomplete site is not deployed by default."""
    if job.status != MigrationJob.Status.BUILT or not job.artifact_hash:
        raise ValidationError("Nothing to approve: import the site first")
    failed = job.pages.filter(status=MigrationPage.Status.FAILED, selected=True).count()
    missing = len(job.report.get("assets_failed", []))
    if (failed or missing) and not accept_incomplete:
        raise ValidationError(f"{failed} page(s) and {missing} file(s) failed: approve as incomplete, or import again")
    job.approved_hash, job.approved_by, job.approved_at = job.artifact_hash, user, timezone.now()
    job.status = MigrationJob.Status.APPROVED
    job.save(update_fields=["approved_hash", "approved_by", "approved_at", "status", "updated_at"])
    AuditLog.record(AuditLog.Kind.APPROVAL, job.site, actor=user, action="migration_approved",
                    artifact=job.approved_hash, incomplete=bool(failed or missing))  # fmt: skip
    return job


# --- stage 2: rules and brand profiles ----------------------------------------------------------------------
def profiles_for(user):
    """The brand profiles this user may use: an admin all; an operator those of their projects."""
    from apps.projects.access import is_admin, projects_for

    from .models import BrandReplacementProfile

    if is_admin(user):
        return BrandReplacementProfile.objects.all()
    return BrandReplacementProfile.objects.filter(project__in=projects_for(user))


def save_rule(job: MigrationJob, data: dict, user, rule=None):
    """A rule created or changed, checked first (a regex only in the Advanced mode)."""
    from .models import ReplacementRule
    from .rules import RuleError, Spec, check

    if rule is None and job.rules.count() >= ReplacementRule.MAX_PER_JOB:
        raise ValidationError(f"At most {ReplacementRule.MAX_PER_JOB} rules a migration")
    fields = {k: data[k] for k in ("find", "replace", "kind", "match", "scope", "pages", "priority", "enabled")
              if k in data}  # fmt: skip
    if "pages" in fields:
        valid = set(job.pages.values_list("pk", flat=True))
        fields["pages"] = sorted({int(p) for p in fields["pages"] or [] if str(p).isdigit() and int(p) in valid})
    current = {"find": "", "replace": "", "kind": "text", "match": "phrase", "scope": "everywhere", "pages": []}
    if rule is not None:
        current = {k: getattr(rule, k) for k in current}
    merged = {**current, **fields}
    try:
        check(Spec(merged["find"], merged["replace"], kind=merged["kind"], match=merged["match"],
                   scope=merged["scope"]), advanced=job.advanced)  # fmt: skip
    except RuleError as exc:
        raise ValidationError({"find": str(exc)}) from exc
    if rule is None:
        return ReplacementRule.objects.create(job=job, **fields)
    for k, v in fields.items():
        setattr(rule, k, v)
    rule.save()
    return rule


def add_rules(job: MigrationJob, rows: list[dict], user, *, replace_all: bool = False) -> dict:
    """Many rules at once (a pasted list): every row checked first; none is saved if one is wrong."""
    from .models import ReplacementRule

    errors = {}
    with transaction.atomic():
        if replace_all:
            job.rules.all().delete()
        created = 0
        for i, row in enumerate(rows):
            try:
                save_rule(job, row, user)
                created += 1
            except ValidationError as exc:
                errors[i + 1] = "; ".join(m for ms in exc.message_dict.values() for m in ms)
        if errors:
            transaction.set_rollback(True)
            return {"created": 0, "errors": errors}
    return {"created": created, "total": ReplacementRule.objects.filter(job=job).count()}


def dry_run(job: MigrationJob) -> dict:
    """What the rules would do, before a build: matches per rule, pages changed, old values left. Cached by the
    snapshot and the rules (the per-page cache of the build is the same one)."""
    from django.core.cache import cache

    from .build import ruleset_of, transformed
    from .transform import leftovers

    rules = ruleset_of(job)
    key = f"migration:dry:{job.pk}:{job.snapshot_hash}:{rules.digest}"
    if (hit := cache.get(key)) is not None:
        return hit
    pages = list(job.pages.filter(status=MigrationPage.Status.SAVED, selected=True))
    hits, changed, left = {}, 0, {}
    needles = job.profile.old_values() if job.profile_id else []
    for page in pages:
        data, page_hits = transformed(job, page, rules)
        for k, n in page_hits.items():
            hits[k] = hits.get(k, 0) + n
        changed += bool(page_hits)
        for needle, n in (leftovers(data.decode("utf-8", "replace"), needles) if needles else {}).items():
            left[needle] = left.get(needle, 0) + n
    out = {"rules": [{"key": r.key, "id": r.spec.id, "source": r.spec.source, "find": r.spec.find,
                      "hits": hits.get(r.key, 0)} for r in rules.rules],
           "pages": len(pages), "pages_changed": changed, "leftovers": left, "rules_hash": rules.digest}  # fmt: skip
    cache.set(key, out, 3600)
    return out


def diff(job: MigrationJob, page: MigrationPage) -> list[dict]:
    """A page's changes, region by region: what was there and what will be."""
    from .build import ruleset_of
    from .source import snapshot_dir
    from .transform import transform_page

    source = (snapshot_dir(job) / page.path).read_bytes().decode("utf-8", "replace")
    result = transform_page(source, ruleset_of(job).for_page(page.pk), record=True)
    return [{"region": r, "before": b, "after": a} for r, b, a in result.changes]
