"""The Build layer: the immutable snapshot → (the rules, if any) → a static artifact, named by its checksum.

The rules (a brand profile's, then the job's: apps.migration.rules) are applied to each selected page of the
snapshot into a transformed tree beside it: unchanged files are hard links, a transformed page is cached by its
own hash and the rules' digest, so a rebuild with the same rules computes nothing and every result is made from the
original snapshot, never from a page already changed.

The Wayback cleanup does the work (apps.wayback.postprocess.process_site): links made relative, srcset and CSS
url() rewritten, trackers and other hosts' resources dropped, sensitive files and malware removed, sitemap and
robots written. Outbound links are kept (it is the owner's own site). The artifact never changes once written: a
new build is a new directory, and the approved one is what the preview shows and the deploy copies.
"""

import dataclasses
import hashlib
import json
import os
import shutil
from collections import Counter
from pathlib import Path

from apps.builder.look import Look
from apps.wayback.postprocess import process_site, write_meta_files

from .models import MigrationJob, MigrationPage
from .rules import RuleSet, Spec, profile_specs
from .source import job_dir, scope_of, snapshot_dir
from .transform import brand_images, leftovers, transform_page

MANIFEST = ".pbnify-artifact.json"


def artifact_dir(job: MigrationJob, digest: str) -> Path:
    return job_dir(job) / "artifacts" / digest


def manifest_of(root: Path) -> tuple[dict, str]:
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name != MANIFEST)
    rows = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    return rows, hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def ruleset_of(job: MigrationJob) -> RuleSet:
    specs = profile_specs(job.profile) if job.profile_id else []
    specs += [Spec(r.find, r.replace, kind=r.kind, match=r.match, scope=r.scope, pages=tuple(r.pages or ()), id=r.pk)
              for r in job.rules.filter(enabled=True)]  # fmt: skip
    return RuleSet.of(specs)


def transformed(job: MigrationJob, page: MigrationPage, rules: RuleSet) -> tuple[bytes, dict]:
    """The page through the rules that apply to it: (bytes, hits). Cached by the page's hash and the rules'."""
    page_rules = rules.for_page(page.pk)
    key = hashlib.sha256(f"{page.sha256}:{page_rules.digest}".encode()).hexdigest()
    cached = job_dir(job) / "objects" / "xform" / key[:2] / key
    if cached.exists():
        return cached.read_bytes(), json.loads(cached.with_suffix(".json").read_text())
    source = (snapshot_dir(job) / page.path).read_bytes().decode("utf-8", "replace")
    result = transform_page(source, page_rules)
    data = result.html.encode("utf-8")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.with_suffix(".json").write_text(json.dumps(result.hits))
    cached.write_bytes(data)
    return data, result.hits


def apply_rules(job: MigrationJob, rules: RuleSet, pages: list[MigrationPage]) -> tuple[Path, dict]:
    """The snapshot with the rules applied, in a tree of its own (hard links but for the changed pages), and what
    they did: hits per rule, pages changed, old values left, branded images."""
    root = job_dir(job) / "transformed" / rules.digest
    hits, changed, left, images = Counter(), 0, {}, []
    needles = job.profile.old_values() if job.profile_id else []
    fresh = not root.exists()
    if fresh:
        tmp = root.with_name(root.name + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        snap = snapshot_dir(job)
        for path in snap.rglob("*"):
            if path.is_file():
                target = tmp / path.relative_to(snap)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(path, target)
    for page in pages:
        data, page_hits = transformed(job, page, rules)
        hits.update(page_hits)
        changed += bool(page_hits)
        text = data.decode("utf-8", "replace")
        if needles and (found := leftovers(text, needles)):
            left[page.path] = found
        images += [{"page": page.path, "src": src} for src in brand_images(text, needles)]
        if fresh and page_hits:
            target = tmp / page.path
            target.unlink()
            target.write_bytes(data)
    if fresh:
        tmp.replace(root)
        for old in root.parent.iterdir():  # only the current rules' tree is kept (the cache keeps the pages)
            if old != root and old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
    report = {"rules": dict(hits), "pages_changed": changed, "leftovers": dict(list(left.items())[:200]),
              "brand_images": images[:200]}  # fmt: skip
    return root, report


def build(job: MigrationJob) -> dict:
    """The selected pages and their files, cleaned into an artifact. -> {"hash", "report"}."""
    site = job.site
    pages = list(job.pages.filter(status=MigrationPage.Status.SAVED, selected=True))
    if not pages:
        raise ValueError("No page to build: none saved and selected")
    page_urls = {p.path: p.url for p in pages}
    only = set(page_urls) | {a.path for a in job.assets.filter(ok=True)}
    rules = ruleset_of(job)
    source, transform_report = apply_rules(job, rules, pages) if rules else (snapshot_dir(job), {})
    tmp = job_dir(job) / "artifacts" / ".building"
    look = Look.for_site(site)
    report = process_site(source, tmp, scope_of(job), page_urls, site.domain.name, outbound="keep",
                          only=only, look=look)  # fmt: skip
    write_meta_files(tmp, site.domain.name, look)  # sitemap and robots for the new domain: in what is previewed
    rows, digest = manifest_of(tmp)
    (tmp / MANIFEST).write_text(json.dumps(rows, indent=1))
    final = artifact_dir(job, digest)
    if final.exists():  # the same snapshot and rules: the same artifact
        shutil.rmtree(tmp)
    else:
        tmp.replace(final)
    failed = list(job.pages.filter(status=MigrationPage.Status.FAILED).values_list("url", "error"))
    data = {
        "pages": len(pages), "files": len(rows), "pages_failed": [{"url": u, "error": e} for u, e in failed[:200]],
        "assets_failed": list(job.assets.filter(ok=False).values_list("url", flat=True)[:200]),
        "cleanup": dataclasses.asdict(report),
    }  # fmt: skip
    data["transform"] = transform_report
    return {"hash": digest, "report": data, "rules_hash": rules.digest if rules else ""}


def verified(job: MigrationJob, digest: str) -> Path:
    """The artifact on disk, checked against its checksum (a file changed or lost since: refused)."""
    root = artifact_dir(job, digest)
    if not root.is_dir():
        raise ValueError(f"The approved artifact {digest[:12]} is not on disk: build and approve again")
    if manifest_of(root)[1] != digest:
        raise ValueError(f"The approved artifact {digest[:12]} has changed on disk: build and approve again")
    return root
