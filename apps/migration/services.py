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
SCAN, IMPORT, TRANSLATE = "migration_scan", "migration_import", "migration_translate"
TRANSLATE_QUEUE = "generation"  # Claude's worker: the crawler and the deploys are not held up by it


def check_source(url: str) -> tuple[str, str]:
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValidationError({"source_url": "A plain http(s) address of the site, e.g. https://example.com/"})
    host = parts.hostname.lower()
    if "." not in host:
        raise ValidationError({"source_url": "A full domain name"})
    return f"{parts.scheme}://{parts.netloc.lower()}{parts.path or '/'}", host


def start(
    site,
    user,
    *,
    source_url: str,
    attested: bool,
    mode: str = "full",
    max_pages: int = 200,
    render_js: bool = False,
    strip_scripts: bool = False,
) -> MigrationJob:
    """A new migration of `site` from `source_url`. Each needs its own declaration: the operator owns the source
    or may copy, move and change its content. It is a declaration, not a check, and is kept in the audit log.
    `render_js`: pages written by JavaScript opened by the isolated renderer (only when one is configured).
    `strip_scripts`: no JavaScript at all on the new site, its own included."""
    from . import render

    if not attested:
        raise ValidationError({"attested": "Confirm that you own the site or may copy, move and change its content"})
    if render_js and not render.enabled():
        raise ValidationError({"render_js": "Rendering pages written by JavaScript is not set up on this platform"})
    url, host = check_source(url=source_url)
    if host in (site.domain.name, f"www.{site.domain.name}"):
        raise ValidationError({"source_url": "The source is the site's own new domain"})
    max_pages = max(1, min(int(max_pages or 0), settings.MIGRATION_MAX_PAGES))
    now = timezone.now()
    with transaction.atomic():
        MigrationJob.objects.filter(site=site).delete()  # a new migration starts clean (a new declaration too)
        job = MigrationJob.objects.create(
            site=site, source_url=url, source_host=host, mode=mode, max_pages=max_pages, render_js=render_js,
            strip_scripts=strip_scripts,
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
    return Job.objects.filter(job_type__in=[SCAN, IMPORT, TRANSLATE], object_id=str(job.site_id),
                              content_type__model="site", status__in=Job.ACTIVE).exists()  # fmt: skip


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
    redirects = moved_redirects(job, user)
    AuditLog.record(AuditLog.Kind.APPROVAL, job.site, actor=user, action="migration_approved",
                    artifact=job.approved_hash, incomplete=bool(failed or missing), redirects=redirects)  # fmt: skip
    return job


def moved_redirects(job: MigrationJob, user) -> int:
    """The pages the approved build moved (translated slugs) get a 301 from their old address, on the new domain
    only: the platform serves it, the old domain it does not control (its list is the report's url_map, for the
    owner). Drafts in Redirect Manager, deployed from there like any rule."""
    from urllib.parse import urlsplit

    from apps.redirects.auto import suggest

    made = 0
    for row in job.report.get("url_map") or []:
        if not row.get("moved"):
            continue
        old, new = urlsplit(row["from"]), urlsplit(row["to"])
        made += bool(suggest(job.site, (old.path or "/") + (f"?{old.query}" if old.query else ""),
                             (new.path or "/") + (f"?{new.query}" if new.query else ""), origin="migration",
                             description="Website Migration: the page's translated address", user=user))  # fmt: skip
    return made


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

    from .build import Plan, transformed
    from .transform import leftovers

    pages = list(job.pages.filter(status=MigrationPage.Status.SAVED, selected=True))
    plan = Plan.of(job, pages)  # the first version's pages: the translation's, when the original is replaced
    rules = plan.rules
    key = f"migration:dry:{job.pk}:{job.snapshot_hash}:{plan.digest}"
    if (hit := cache.get(key)) is not None:
        return hit
    hits, changed, left = {}, 0, {}
    needles = job.profile.old_values() if job.profile_id else []
    for page in pages:
        data, info = transformed(job, page, plan)
        page_hits = info["hits"]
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
    """A page's changes, region by region: what was there and what will be (the rules', on the translated text
    when the original is replaced)."""
    from .build import ruleset_of
    from .segments import apply_translations
    from .source import snapshot_dir
    from .transform import transform_page
    from .translate import settings_problems, translations_for

    source = (snapshot_dir(job) / page.path).read_bytes().decode("utf-8", "replace")
    if job.translate and job.translate_mode == MigrationJob.TranslateMode.REPLACE and not settings_problems(job):
        source = apply_translations(source, translations_for(job, page, job.target_langs[0]),
                                    metadata=job.translate_metadata)[0]  # fmt: skip
    result = transform_page(source, ruleset_of(job).for_page(page.pk), record=True)
    return [{"region": r, "before": b, "after": a} for r, b, a in result.changes]


# --- stage 3: translation ----------------------------------------------------------------------------------
LANG_FIELDS = ("translate", "source_lang", "target_langs", "translate_mode", "translate_metadata", "translate_slugs",
               "glossary")  # fmt: skip


def save_translation(job: MigrationJob, data: dict) -> MigrationJob:
    """The translation settings; checked (the languages, the mode) before they are kept."""
    from .translate import clean_glossary, settings_problems

    for name in LANG_FIELDS:
        if name not in data:
            continue
        value = data[name]
        if name in ("translate", "translate_metadata", "translate_slugs"):
            value = value is True
        elif name == "target_langs":
            value = list(dict.fromkeys(str(v).strip() for v in value or [] if str(v).strip()))
        elif name == "glossary":
            value = clean_glossary(value)
        elif name == "translate_mode":
            value = value if value in MigrationJob.TranslateMode.values else MigrationJob.TranslateMode.REPLACE
        else:
            value = str(value or "").strip()[:20]
        setattr(job, name, value)
    if problems := settings_problems(job):
        raise ValidationError({"translation": problems})
    job.save(update_fields=[*LANG_FIELDS, "updated_at"])
    return job


def translate(job: MigrationJob, user) -> Job:
    """Translate what the memory does not have yet, then build (the steps of migration_translate)."""
    from .translate import estimate

    if busy(job):
        raise ValidationError("A migration step is already running for this site")
    if not job.translate:
        raise ValidationError("Turn the translation on first")
    if not job.snapshot_hash:
        raise ValidationError("Import the site first")
    if problems := estimate(job)["problems"]:
        raise ValidationError({"translation": problems})
    return enqueue_translate(job, user)


def enqueue_translate(job: MigrationJob, user) -> Job:
    MigrationJob.objects.filter(pk=job.pk).update(status=MigrationJob.Status.IMPORTING, error="")
    task = create_job(TRANSLATE, job.site, user=user)
    enqueue_job(task, queue=TRANSLATE_QUEUE)
    return task


def translation_pairs(job: MigrationJob, page: MigrationPage, lang: str) -> list[dict]:
    """A page's segments and their translations, for review: the untranslated ones too."""
    from .translate import segments_of, translations_for

    have = translations_for(job, page, lang)
    return [{"source": t, "target": have.get(t)} for t in segments_of(job, page)]


def correct_translation(job: MigrationJob, page: MigrationPage, lang: str, source: str, target: str, user) -> None:
    """A person's translation of one of the page's segments, kept in the memory in place of Claude's."""
    from .models import TranslationMemory
    from .segments import key_of
    from .translate import checked, glossary_hash, segments_of, source_lang

    if source not in segments_of(job, page):
        raise ValidationError({"source": "Not a segment of this page"})
    value = checked("text", source, target)
    if value is None:
        raise ValidationError({"target": "Keep every <n>…</n> and <n/> tag of the source exactly once"})
    TranslationMemory.objects.update_or_create(
        source_hash=key_of(source), source_lang=source_lang(job) or "auto", target_lang=lang,
        glossary_hash=glossary_hash(job), kind=TranslationMemory.Kind.TEXT,
        defaults={"source": source, "target": value, "edited_by": user},
    )  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, job.site, actor=user, action="migration_translation_edited", lang=lang,
                    page=page.url)  # fmt: skip


# --- stage 3b: AI Rewrite --------------------------------------------------------------------------------------
REWRITE = "migration_rewrite"


def request_rewrite(job: MigrationJob, page: MigrationPage, lang: str, text: str, instruction: str, user):
    """A rewrite of one of the page's blocks, written by Claude's worker and proposed for review."""
    from .models import BlockRewrite
    from .rewrite import page_blocks
    from .segments import key_of

    instruction = (instruction or "").strip()[:500]
    if not instruction:
        raise ValidationError({"instruction": "Say what to change"})
    if lang and lang not in (job.target_langs or []):
        raise ValidationError({"lang": "One of the migration's languages"})
    if text not in page_blocks(job, page, lang):
        raise ValidationError({"text": "Not a block of this page (it may have changed: reload)"})
    rewrite = BlockRewrite.objects.create(job=job, page=page, lang=lang, source_hash=key_of(text), source=text,
                                          instruction=instruction, created_by=user)  # fmt: skip
    task = create_job(REWRITE, job.site, user=user, params={"rewrite": rewrite.pk})
    enqueue_job(task, queue=TRANSLATE_QUEUE)
    rewrite.refresh_from_db()
    return rewrite


def review_rewrite(rewrite, status: str, user):
    """Accepted (it goes in at the next build, in place of an earlier one of that block) or rejected."""
    from .models import BlockRewrite

    S = BlockRewrite.Status
    if status not in (S.ACCEPTED, S.REJECTED) or rewrite.status not in (S.PROPOSED, S.ACCEPTED, S.REJECTED):
        raise ValidationError({"status": "A proposed rewrite is accepted or rejected"})
    with transaction.atomic():
        if status == S.ACCEPTED:
            BlockRewrite.objects.filter(job=rewrite.job, page=rewrite.page, lang=rewrite.lang,
                                        source_hash=rewrite.source_hash,
                                        status=S.ACCEPTED).exclude(pk=rewrite.pk).update(status=S.REJECTED)  # fmt: skip
        rewrite.status = status
        rewrite.save(update_fields=["status"])
    AuditLog.record(AuditLog.Kind.CONFIG, rewrite.job.site, actor=user, action=f"migration_rewrite_{status}",
                    page=rewrite.page.url, lang=rewrite.lang)  # fmt: skip
    return rewrite
