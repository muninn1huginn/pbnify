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
from dataclasses import dataclass
from pathlib import Path

from apps.builder.look import Look
from apps.wayback.ids import host_key
from apps.wayback.postprocess import process_site, write_meta_files

from .languages import Version, file_of, finish, link_tags, localize, page_key, versions
from .models import BlockRewrite, MigrationJob, MigrationPage
from .rewrite import accepted
from .rules import RuleSet, Spec, profile_specs
from .segments import apply_translations
from .source import job_dir, scope_of, snapshot_dir
from .transform import brand_images, leftovers, transform_page
from .translate import translations_for

MANIFEST = ".pbnify-artifact.json"
TRANSFORM_VERSION = 2  # bumped when how a page is transformed changes: every page is transformed again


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


@dataclass
class Plan:
    """Everything that shapes the pages of a build but the snapshot: the rules and the language versions."""

    rules: RuleSet
    versions: list[Version]
    by_address: dict[str, int]  # a page's original address -> its id (how links find the pages)
    domain: str
    metadata: bool
    rewrites: bool = False  # an AI rewrite accepted

    @classmethod
    def of(cls, job: MigrationJob, pages: list[MigrationPage]) -> "Plan":
        rewrites = job.rewrites.filter(status=BlockRewrite.Status.ACCEPTED).exists()
        return cls(ruleset_of(job), versions(job, pages), {page_key(p.url): p.pk for p in pages}, job.site.domain.name,
                   job.translate_metadata, rewrites)  # fmt: skip

    @property
    def root(self) -> Version:
        """The version at the pages' own addresses (not under /<lang>/)."""
        return next(v for v in self.versions if not v.prefix)

    @property
    def digest(self) -> str:
        data = [TRANSFORM_VERSION, self.rules.digest, [v.digest() for v in self.versions],
                sorted(self.by_address.items()), self.domain, self.metadata]  # fmt: skip
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()

    @property
    def moved(self) -> bool:
        """A page is at another address (a translated slug): every page's links to it change."""
        return any(v.paths[pid] != address for address, pid in self.by_address.items() for v in self.versions)

    @property
    def plain(self) -> bool:
        """Nothing to change: the snapshot is the build's source as it is."""
        return not (self.rules or self.rewrites) and len(self.versions) == 1 and not self.versions[0].translated


def transformed(job: MigrationJob, page: MigrationPage, plan: Plan, version: Version | None = None):
    """The page as `version` has it (the first one by default): translated, its links to the version's pages,
    the rules applied. -> (bytes, {"hits", "translated", "untranslated"}). Cached by all that shapes it."""
    version = version or plan.versions[0]
    page_rules = plan.rules.for_page(page.pk)
    translations = translations_for(job, page, version.lang) if version.translated else {}
    rewrites = accepted(job, page, version.lang if version.translated else "")
    shape = [TRANSFORM_VERSION, page.sha256, page_rules.digest, version.digest(), [v.digest() for v in plan.versions],
             sorted(plan.by_address.items()), plan.domain, plan.metadata, sorted(translations.items()),
             sorted(rewrites.items())]  # fmt: skip
    key = hashlib.sha256(json.dumps(shape, ensure_ascii=False).encode()).hexdigest()
    cached = _cached(job, key)
    if cached.exists():
        return cached.read_bytes(), {**json.loads(cached.with_suffix(".json").read_text()), "key": key}
    html = (snapshot_dir(job) / page.path).read_bytes().decode("utf-8", "replace")
    info = {"hits": {}, "translated": 0, "untranslated": []}
    if version.translated:
        html, info["translated"], missing = apply_translations(html, translations, lang=version.lang,
                                                               metadata=plan.metadata)  # fmt: skip
        info["untranslated"] = missing[:50]
    if rewrites:  # the accepted AI rewrites of its blocks, on the text as translated
        html = apply_translations(html, rewrites, metadata=False)[0]
    if len(plan.versions) > 1 or plan.moved:
        html = localize(html, page, version, plan.versions, host=job.source_host, domain=plan.domain,
                        by_address=plan.by_address)  # fmt: skip
    result = transform_page(html, page_rules)
    info["hits"] = result.hits
    data = result.html.encode("utf-8")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.with_suffix(".json").write_text(json.dumps(info, ensure_ascii=False))
    cached.write_bytes(data)
    return data, {**info, "key": key}


def _cached(job: MigrationJob, key: str) -> Path:
    return job_dir(job) / "objects" / "xform" / key[:2] / key


def apply_plan(job: MigrationJob, plan: Plan, pages: list[MigrationPage]) -> tuple[Path, dict, dict, dict]:
    """The snapshot with the plan applied, in a tree of its own (hard links but for the changed pages), what it
    did (hits per rule, pages changed, old values left, branded images, translation) and every page file's
    original-style address: {relpath: url} for the cleanup, and its hreflang links: {relpath: tags}."""
    hits, changed, left, images = Counter(), 0, {}, []
    langs: dict[str, dict] = {}
    needles = job.profile.old_values() if job.profile_id else []
    snap = snapshot_dir(job)
    page_urls, outputs, alternates = (
        {},
        [],
        {},
    )  # outputs: (relpath, the page's cache key) of every page not as in the snapshot
    for version in plan.versions:
        stats = langs.setdefault(version.lang or "original", {"pages": 0, "translated": 0, "untranslated": 0})
        for page in pages:
            address = version.paths[page.pk]
            rel = page.path if address == page_key(page.url) else file_of(job, address)
            page_urls[rel] = f"https://{job.source_host}{address}"
            if len(plan.versions) > 1:
                alternates[rel] = link_tags(page, plan.versions, plan.domain)
            data, info = transformed(job, page, plan, version)
            hits.update(info["hits"])
            stats["pages"] += 1
            stats["translated"] += info["translated"]
            stats["untranslated"] += len(info["untranslated"])
            if rel != page.path or data != (snap / page.path).read_bytes():
                outputs.append((rel, info["key"]))
            text = data.decode("utf-8", "replace")
            if needles and (found := leftovers(text, needles)):
                left[rel] = found
            images += [{"page": rel, "src": src} for src in brand_images(text, needles)]
    changed = len(outputs)
    # the tree is named by what is in it: a corrected translation is another tree, the same pages the same one
    root = job_dir(job) / "transformed" / hashlib.sha256(json.dumps([plan.digest, outputs]).encode()).hexdigest()
    if not root.exists():
        tmp = root.with_name(root.name + ".part")
        shutil.rmtree(tmp, ignore_errors=True)
        for path in snap.rglob("*"):
            if path.is_file():
                target = tmp / path.relative_to(snap)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(path, target)
        for rel, key in outputs:
            target = tmp / rel
            if target.is_file():
                target.unlink()
            target.parent.mkdir(parents=True, exist_ok=True)
            os.link(_cached(job, key), target)
        tmp.replace(root)
        for old in root.parent.iterdir():  # only the current tree is kept (the cache keeps the pages)
            if old != root and old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
    translated = len(plan.versions) > 1 or plan.versions[0].translated
    report = {"rules": dict(hits), "pages_changed": changed, "leftovers": dict(list(left.items())[:200]),
              "brand_images": images[:200], "languages": langs if translated else {}}  # fmt: skip
    return root, report, page_urls, alternates


def build(job: MigrationJob) -> dict:
    """The selected pages and their files, cleaned into an artifact. -> {"hash", "report"}."""
    site = job.site
    pages = list(job.pages.filter(status=MigrationPage.Status.SAVED, selected=True))
    if not pages:
        raise ValueError("No page to build: none saved and selected")
    plan = Plan.of(job, pages)
    if plan.plain:
        source, transform_report, page_urls, alternates = snapshot_dir(job), {}, {p.path: p.url for p in pages}, {}
    else:
        source, transform_report, page_urls, alternates = apply_plan(job, plan, pages)
    only = set(page_urls) | {a.path for a in job.assets.filter(ok=True)}
    tmp = job_dir(job) / "artifacts" / ".building"
    look = Look.for_site(site)
    # The new domain is the site's own too: a domain rule turned its links to itself into https://<new>/…, and those
    # are made relative like the old host's, so the preview stays inside the preview (and the site works on any host)
    scope = scope_of(job)
    if host_key(site.domain.name) != scope.host:
        scope.prefixes[host_key(site.domain.name)] = ""
    report = process_site(source, tmp, scope, page_urls, site.domain.name, outbound="keep",
                          only=only, look=look, strip_scripts=job.strip_scripts)  # fmt: skip
    finish(tmp, alternates)  # hreflang on the new domain: after the cleanup, which drops other hosts' links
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
    # where each page of the old site is now: for the owner's redirects on the old domain, and the 301s of the
    # pages that moved on the new one (made on approval: apps.migration.services.approve)
    data["url_map"] = [{"from": p.url, "to": f"https://{site.domain.name}{plan.root.paths[p.pk]}",
                        "moved": plan.root.paths[p.pk] != page_key(p.url)} for p in pages]  # fmt: skip
    return {"hash": digest, "report": data, "rules_hash": plan.rules.digest if plan.rules else ""}


def verified(job: MigrationJob, digest: str) -> Path:
    """The artifact on disk, checked against its checksum (a file changed or lost since: refused)."""
    root = artifact_dir(job, digest)
    if not root.is_dir():
        raise ValueError(f"The approved artifact {digest[:12]} is not on disk: build and approve again")
    if manifest_of(root)[1] != digest:
        raise ValueError(f"The approved artifact {digest[:12]} has changed on disk: build and approve again")
    return root
