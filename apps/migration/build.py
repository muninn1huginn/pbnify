"""The Build layer: the immutable snapshot → a static artifact, named by its checksum.

The Wayback cleanup does the work (apps.wayback.postprocess.process_site): links made relative, srcset and CSS
url() rewritten, trackers and other hosts' resources dropped, sensitive files and malware removed, sitemap and
robots written. Outbound links are kept (it is the owner's own site). The artifact never changes once written: a
new build is a new directory, and the approved one is what the preview shows and the deploy copies.
"""

import dataclasses
import hashlib
import json
import shutil
from pathlib import Path

from apps.builder.look import Look
from apps.wayback.postprocess import process_site, write_meta_files

from .models import MigrationJob, MigrationPage
from .source import job_dir, scope_of, snapshot_dir

MANIFEST = ".pbnify-artifact.json"


def artifact_dir(job: MigrationJob, digest: str) -> Path:
    return job_dir(job) / "artifacts" / digest


def manifest_of(root: Path) -> tuple[dict, str]:
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.name != MANIFEST)
    rows = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    return rows, hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def build(job: MigrationJob) -> dict:
    """The selected pages and their files, cleaned into an artifact. -> {"hash", "report"}."""
    site = job.site
    pages = list(job.pages.filter(status=MigrationPage.Status.SAVED, selected=True))
    if not pages:
        raise ValueError("No page to build: none saved and selected")
    page_urls = {p.path: p.url for p in pages}
    only = set(page_urls) | {a.path for a in job.assets.filter(ok=True)}
    tmp = job_dir(job) / "artifacts" / ".building"
    look = Look.for_site(site)
    report = process_site(snapshot_dir(job), tmp, scope_of(job), page_urls, site.domain.name, outbound="keep",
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
    return {"hash": digest, "report": data}


def verified(job: MigrationJob, digest: str) -> Path:
    """The artifact on disk, checked against its checksum (a file changed or lost since: refused)."""
    root = artifact_dir(job, digest)
    if not root.is_dir():
        raise ValueError(f"The approved artifact {digest[:12]} is not on disk: build and approve again")
    if manifest_of(root)[1] != digest:
        raise ValueError(f"The approved artifact {digest[:12]} has changed on disk: build and approve again")
    return root
