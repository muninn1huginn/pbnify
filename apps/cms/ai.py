"""AI Generator sites as a content source: pages are GeneratedPages, an edit is the page's next revision.

The AI Generator's governance stays whole: an edit is an operator revision checked by QA (aigen.edit_page), and it
reaches the site only in an approved release, which the deploy rebuilds and checks file by file against its
preview. Publishing from the editor walks that same path for the edited pages (approve them, build the release,
approve it, deploy it) and refuses when other pages of the release still wait for a reviewer.
"""

import hashlib
import json
import shutil
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError

from apps.aigen import services as aigen
from apps.aigen.builder import get_builder, page_paths
from apps.aigen.models import GeneratedPage, GenerationRun, PageRevision, SiteRelease
from apps.builder.sanitize import AI_BODY

from . import blocks
from .document import document, seo_notes
from .sources import Capabilities, NoContent

NODES = ("heading", "bold", "italic", "link", "bulletList", "orderedList", "blockquote", "faq", "callout", "cta")
PREVIEWS_KEPT = 3


def _revision_row(rev: PageRevision | None) -> dict | None:
    if rev is None:
        return None
    return {"id": rev.pk, "number": rev.number, "author": getattr(rev.author, "username", None) or rev.author_kind,
            "note": rev.note, "created_at": rev.created_at, "content_hash": rev.content_hash}  # fmt: skip


def _document(rev: PageRevision) -> dict:
    c = rev.content
    return {"title": c.get("title", ""), "description": c.get("meta_description", ""),
            "body": blocks.to_html(c.get("blocks") or []), "summary": c.get("summary", "")}  # fmt: skip


class AiSource:
    capabilities = Capabilities(
        kind="ai",
        nodes=NODES,
        fields=("summary",),
        approval="Publishing approves the edited pages, builds and approves a release and deploys it: approvers only.",
        notes=("The page keeps its blocks: headings, paragraphs, lists, FAQ, callouts, quotes and calls to action.",),
    )

    def __init__(self, site):
        self.site = site
        release = aigen.approved_release(site)
        self.run: GenerationRun | None = release.run if release else (
            GenerationRun.objects.filter(site=site, pages__isnull=False).order_by("-created_at").first()
        )  # fmt: skip
        if self.run is None:
            raise NoContent("The AI Generator has not written this site's pages yet")
        self.primary = self.run.snapshot["spec"]["primary_locale"]

    # --- reading -------------------------------------------------------------------------------------------------
    def _all(self) -> list[GeneratedPage]:
        return list(self.run.pages.select_related("current_revision__author").order_by("position", "locale"))

    def _paths(self, pages: list[GeneratedPage]) -> dict[int, str]:
        rows = [{"logical_id": p.logical_id, "locale": p.locale, "page_type": p.page_type,
                 "category_id": p.category_id, "slug": p.slug} for p in pages]  # fmt: skip
        by_key = page_paths(rows, self.primary)
        return {p.pk: by_key[(p.logical_id, p.locale)] for p in pages}

    def _published(self) -> dict[tuple[str, str], int]:
        """(logical_id, locale) → the revision the site carries (the deployed release's)."""
        release = self.run.releases.filter(status=SiteRelease.Status.DEPLOYED).order_by("-number").first()
        if release is None:
            return {}
        revisions = PageRevision.objects.filter(pk__in=[p["revision"] for p in release.manifest["pages"]])
        return {(r.page.logical_id, r.page.locale): r.pk for r in revisions.select_related("page")}

    def _status(self, page: GeneratedPage, published: dict) -> str:
        live = published.get((page.logical_id, page.locale))
        if live is None:
            return "unpublished"
        return "published" if live == page.current_revision_id else "draft"

    def generated(self, path: str) -> GeneratedPage:
        """The written page at this path (ValidationError when there is none): for a caller that edits its
        blocks itself (apps.interlinking) rather than through the editor's HTML."""
        return self._find(path)

    def generated_pages(self) -> dict[str, GeneratedPage]:
        """Every written page by its path."""
        pages = [p for p in self._all() if p.current_revision is not None]
        paths = self._paths(pages)
        return {paths[p.pk]: p for p in pages}

    def _find(self, path: str) -> GeneratedPage:
        pages = self._all()
        paths = self._paths(pages)
        page = next((p for p in pages if paths[p.pk] == path), None)
        if page is None or page.current_revision is None:
            raise ValidationError(f"{path} is not a written page of this site")
        return page

    def pages(self, *, q: str = "", status: str = "", offset: int = 0, limit: int = 50) -> tuple[list[dict], int]:
        every = self._all()
        pages = [p for p in every if p.current_revision is not None and p.archived_at is None]
        paths, published = self._paths(every), self._published()
        rows = [{"path": paths[p.pk], "title": p.current_revision.content.get("title") or p.title,
                 "status": self._status(p, published), "updated_at": p.current_revision.created_at,
                 "locale": p.locale, "page_type": p.page_type} for p in pages]  # fmt: skip
        if status:
            rows = [r for r in rows if r["status"] == status]
        if q:
            needle = q.casefold()
            rows = [r for r in rows if needle in r["path"].casefold() or needle in r["title"].casefold()]
        return rows[offset : offset + limit], len(rows)

    def open(self, path: str) -> dict:
        page = self._find(path)
        rev = page.current_revision
        doc = _document(rev)
        published = self._published().get((page.logical_id, page.locale))
        notes = [f"QA: {i['message']}" for i in page.qa.get("issues", []) if i.get("severity") == "blocker"]
        if page.run.status in GenerationRun.ACTIVE:
            notes.append("The AI Generator is working on this site now: edits wait until it finishes.")
        from .placements import on_page

        return {
            "path": path,
            "status": self._status(page, self._published()),
            "placements": on_page(self.site, path),
            "document": doc,
            "original": None,
            "revision": _revision_row(rev),
            "published": _revision_row(PageRevision.objects.filter(pk=published).first()) if published else None,
            "notes": notes,
            "seo_notes": seo_notes(doc),
            "live_url": self.site.base_url.rstrip("/") + path if published else None,
        }

    def revisions(self, path: str) -> list[dict]:
        page = self._find(path)
        published = self._published().get((page.logical_id, page.locale))
        return [{**_revision_row(r), "document": _document(r), "published": r.pk == published,
                 "current": r.pk == page.current_revision_id}
                for r in page.revisions.select_related("author")]  # fmt: skip

    # --- writing -------------------------------------------------------------------------------------------------
    def normalized(self, data: dict) -> dict:
        return document(data, AI_BODY, extra=self.capabilities.fields)

    def _content(self, page: GeneratedPage, doc: dict) -> dict:
        """The page's content with the editor's document in it: its typed blocks from the HTML."""
        new_blocks = blocks.from_html(doc["body"])
        if not new_blocks:
            raise ValidationError("The page has no content blocks")
        old_blocks = page.current_revision.content.get("blocks") or []
        new_blocks = blocks.carry_visual(old_blocks, new_blocks)
        if blocks.sections(new_blocks) < blocks.sections(old_blocks):
            raise ValidationError("This page has sections laid out in the Visual Editor, and this edit would take one "
                                  "apart: remove a section there, or keep it here")  # fmt: skip
        return {**page.current_revision.content, "title": doc["title"], "meta_description": doc["description"],
                "summary": doc["summary"], "blocks": new_blocks}  # fmt: skip

    def save(self, path: str, data: dict, user, *, base: int | None, note: str = "") -> dict:
        page = self._find(path)
        doc = document(data, AI_BODY, extra=self.capabilities.fields)
        content = self._content(page, doc)
        if _document(_Rev(content)) == _document(page.current_revision):
            return self.open(path)  # nothing a reader could tell apart: no new revision
        aigen.edit_page(page, content, user, base_revision=base)
        return self.open(path)

    def restore(self, path: str, revision: int, user) -> dict:
        page = self._find(path)
        old = page.revisions.filter(pk=revision).first()
        if old is None:
            raise ValidationError("No such revision of this page")
        aigen.edit_page(page, old.content, user, base_revision=page.current_revision_id)
        return self.open(path)

    def discard(self, path: str, user) -> dict:
        raise ValidationError("An AI page has no separate draft: restore an earlier revision instead")

    def revert(self, path: str, user) -> dict:
        raise ValidationError("Restore an earlier revision instead")

    # --- publishing ----------------------------------------------------------------------------------------------
    def can_publish(self, user) -> bool:
        return aigen.can_approve(user)

    def publish(self, paths: list[str], user) -> dict:
        if not self.can_publish(user):
            raise PermissionDenied("Publishing an AI site approves its release: approvers only")
        every = self._all()
        pages = [p for p in every if p.current_revision is not None and p.archived_at is None]
        by_path = self._paths(every)
        published = self._published()
        # the whole site: a new page QA does not pass yet (one the Page Manager made and nobody wrote) waits, said;
        # asked for by its path, it is refused with its reason
        left_out = [] if paths else [p for p in pages if (p.logical_id, p.locale) not in published and any(
            i["severity"] == "blocker" for i in p.qa.get("issues", []))]  # fmt: skip
        chosen = [p for p in pages if (not paths or by_path[p.pk] in paths) and p not in left_out]
        to_approve = [p for p in chosen if p.approved_revision_id != p.current_revision_id]
        manifest = aigen.release_manifest(self.run)
        in_release = {e["revision"] for e in manifest["pages"]}
        waiting = [by_path[p.pk] for p in pages if p not in chosen and p.current_revision_id in in_release
                   and p.approved_revision_id != p.current_revision_id]  # fmt: skip
        if waiting:
            raise ValidationError(["Other pages of the release wait for a reviewer: approve them in the AI Generator "
                                   "or publish them here too:", *waiting[:20]])  # fmt: skip
        if to_approve:
            aigen.approve_pages([(p, p.current_revision_id) for p in to_approve], user, notes="published from Content")
        release = aigen.build_preview(self.run, user)
        aigen.approve_release(release, user, release.content_hash, notes="published from Content")
        job = aigen.deploy(self.run, user)
        return {"published": sorted(by_path[p.pk] for p in to_approve), "job": job.pk, "release": release.number,
                "left_out": sorted(by_path[p.pk] for p in left_out)}  # fmt: skip

    def preview_url(self) -> str | None:
        """The site as the next release would be, built now (the same builder as a release; not a release)."""
        return self._preview()

    def build_problems(self, path: str, document: dict) -> list[str]:
        try:
            self._content(self._find(path), document)
        except ValidationError as exc:
            return exc.messages
        return []

    def preview_document(self, path: str, document: dict, *, edit: int) -> str | None:
        """The next release's preview with this page as the proposal (its content not saved as a revision)."""
        page = self._find(path)
        return self._preview(override=(page, self._content(page, document)))

    def preview_content(self, path: str, content: dict) -> str | None:
        """The next release's preview with this page's content as given (typed blocks; not saved)."""
        return self._preview(override=(self._find(path), content))

    def editor_canvas(self) -> str | None:
        """The site as the Visual Editor's canvas shows it: the next release built in editor mode (each block in a
        wrapper it selects by, no block styles in the stylesheet: the editor sends them live), served as a canvas
        (the console's own origin, where nothing runs: apps.api.preview.CANVAS_CSP)."""
        from apps.api.preview import canvas_url

        return self._preview(editor=True, serve=canvas_url)

    def _preview(self, override: tuple[GeneratedPage, dict] | None = None, *, editor: bool = False,
                 serve=None) -> str | None:  # fmt: skip
        from apps.api.preview import content_ai_preview_url

        manifest = aigen.release_manifest(self.run, drafts=editor)  # the canvas: every page, as it is being written
        if not manifest["pages"]:
            return None
        manifest.update(schema=True, css_hash=True, srcset=True)
        from apps.linkplacement.overlay import apply_live

        from .placements import live

        placed = [p.published_revision_id for p in live(self.site)]  # the preview is the site as it will be
        replaced = None
        if override is not None:
            page, content = override
            if page.current_revision_id not in {e["revision"] for e in manifest["pages"]}:
                raise ValidationError("This page is not in the next release (a QA blocker): it cannot be previewed")
            replaced = [page.logical_id, page.locale, content]
        key = hashlib.sha256(json.dumps([manifest["pages"], manifest["tokens"], placed, replaced, editor],
                                        sort_keys=True, ensure_ascii=False).encode())  # fmt: skip
        out = preview_root(self.site) / key.hexdigest()[:16]
        if not (out / "index.html").is_file():
            data = aigen.build_input(self.run, manifest, date.today().isoformat())
            data["editor"] = editor
            if editor:  # the canvas shows the library's files (the console's origin, as the canvas's)
                from apps.aigen.services.release import media_files

                data["media"] = media_files(data["pages"], editor=True)
            if editor:  # the canvas's blocks carry the ids the editor's document gives them
                from apps.builder.blockstyle import with_ids

                for row in data["pages"]:
                    row["content"] = {**row["content"], "blocks": with_ids(row["content"].get("blocks") or [],
                                                                           row["revision"])}  # fmt: skip
            if replaced is not None:
                for row in data["pages"]:
                    if (row["logical_id"], row["locale"]) == (replaced[0], replaced[1]):
                        row["content"] = replaced[2]
            get_builder(manifest["builder"]).build(data, out)
            if not editor:  # the canvas shows the content as edited: placements are added by every build anyway
                apply_live(self.site, out)
            _prune(out.parent)
        return (serve or content_ai_preview_url)(self.site.pk, out.name)


class _Rev:
    """A revision-shaped view of unsaved content, for comparing what a reader would see."""

    def __init__(self, content: dict):
        self.content = content


def preview_root(site) -> Path:
    return Path(settings.CONTENT_PREVIEW_ROOT) / f"site{site.pk}"


def _prune(parent: Path) -> None:
    builds = sorted((p for p in parent.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in builds[PREVIEWS_KEPT:]:
        shutil.rmtree(old, ignore_errors=True)
