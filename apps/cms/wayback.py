"""Restored (Wayback) sites as a content source: pages are the archive's HTML files, edits are ContentRevisions.

The archive on disk is never written. A page's published revision is applied to every build (apps.cms.overlay):
the title, the meta description and the text region; the rest of the file stays as restored, byte for byte.
"""

import html
import re
from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.builder.files import OutsideSite, html_files, inside
from apps.builder.sanitize import PAGE, clean
from apps.core.jobs import create_job
from apps.core.models import AuditLog
from apps.core.tasks import enqueue_job
from apps.projects.access import is_admin

from . import images, restored
from .document import document, seo_notes
from .html import canonical
from .models import ContentPage, ContentRevision
from .sources import Capabilities, NoContent

TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
HEAD_BYTES = 32_768
HISTORY_KEPT = 10  # the newest revisions of a page kept (the draft among them), and the published one: no more
NOT_KEPT = re.compile(r"<(script|iframe|form|object|embed|noscript|svg|video|audio|canvas)\b|\son[a-z]+\s*=", re.I)
NODES = ("heading1", "heading", "bold", "italic", "underline", "strike", "link", "bulletList", "orderedList",
         "blockquote", "code", "codeBlock", "horizontalRule", "image", "table", "subscript", "superscript")  # fmt: skip


def _title_of(path: Path) -> str:
    with path.open("rb") as f:
        head = f.read(HEAD_BYTES).decode("utf-8", errors="replace")
    m = TITLE.search(head)
    return " ".join(html.unescape(m.group(1)).split()) if m else ""


def _revision_row(rev: ContentRevision | None) -> dict | None:
    if rev is None:
        return None
    return {"id": rev.pk, "number": rev.number, "author": getattr(rev.author, "username", None) or "system",
            "note": rev.note, "created_at": rev.created_at, "content_hash": rev.content_hash}  # fmt: skip


def _status(page: ContentPage | None) -> str:
    if page is None or page.current_revision_id is None and page.published_revision_id is None:
        return "original"
    return "draft" if page.has_draft else "published"


class RestoredSource:
    capabilities = Capabilities(
        kind="wayback",
        nodes=NODES,
        html_mode=True,
        revert=True,
        discard=True,
        approval="Publishing redeploys the site; admins and editors with the publish right can publish.",
        notes=(
            "Only the page's text area, title and meta description change; the rest of the page stays as restored.",
        ),
    )

    def __init__(self, site):
        self.site = site
        plan = getattr(site, "wayback_plan", None)
        if plan is None or not plan.output_dir or not plan.output_path.is_dir():
            raise NoContent("Restore the site first: there are no pages to edit yet")
        self.root = plan.output_path

    # --- reading -------------------------------------------------------------------------------------------------
    def _file(self, path: str) -> Path:
        rel = restored.file_of(path)
        try:
            target = inside(self.root, rel)
        except OutsideSite as exc:
            raise ValidationError("No such page") from exc
        if not target.is_file() or target.suffix != ".html":
            raise ValidationError(f"{path} is not a page of the restored site")
        return target

    def _page(self, path: str, *, lock: bool = False) -> ContentPage | None:
        qs = ContentPage.objects.select_related("current_revision", "published_revision")
        if lock:
            qs = qs.select_for_update(of=("self",))  # Postgres locks no row of a nullable outer join
        return qs.filter(site=self.site, path=path).first()

    def pages(self, *, q: str = "", status: str = "", offset: int = 0, limit: int = 50) -> tuple[list[dict], int]:
        edited = {p.path: p for p in ContentPage.objects.filter(site=self.site).select_related("current_revision")}
        paths = [restored.url_path(rel) for rel in html_files(self.root)]
        if status:
            paths = [p for p in paths if _status(edited.get(p)) == status]
        rows = []
        for path in paths:
            page = edited.get(path)
            title = page.current_revision.document["title"] if page and page.current_revision else None
            rows.append({"path": path, "title": title, "status": _status(page),
                         "updated_at": page.updated_at if page else None})  # fmt: skip
        if q:
            needle = q.casefold()
            rows = [r for r in rows if needle in r["path"].casefold() or needle in (r["title"] or "").casefold()]
        total = len(rows)
        shown = rows[offset : offset + limit]
        for r in shown:  # titles are read from disk for the rows on screen only
            if r["title"] is None:
                r["title"] = _title_of(self._file(r["path"]))
        return shown, total

    def open(self, path: str) -> dict:
        source = self._file(path).read_text(encoding="utf-8", errors="replace")
        original, region = restored.read(source)
        page = self._page(path)
        current = page.current_revision if page else None
        doc = current.document if current else {**original, "body": clean(original["body"], PAGE)}
        notes = []
        if region["whole_body"]:
            notes.append("This page has no separate text area: the whole page body is edited, menus included.")
        if NOT_KEPT.search(original["body"]):
            notes.append("The text has scripts, forms or embeds the editor does not show: they stay where they are.")
        if current and current.region.get("hash") != region["hash"]:
            notes.append("The restored page changed after this edit was made (a new restore): check the text.")
        notes += [f"{p}: it cannot be published until it is fixed." for p in images.problems(self.site, doc["body"])]
        from .placements import on_page

        return {
            "path": path,
            "status": _status(page),
            "placements": on_page(self.site, path),
            "document": doc,
            "original": original,
            "revision": _revision_row(current),
            "published": _revision_row(page.published_revision) if page else None,
            "notes": notes,
            "seo_notes": seo_notes(doc),
            "live_url": self.site.base_url.rstrip("/") + path,
        }

    def revisions(self, path: str) -> list[dict]:
        page = self._page(path)
        if page is None:
            return []
        return [{**_revision_row(r), "document": r.document, "published": r.pk == page.published_revision_id,
                 "current": r.pk == page.current_revision_id}
                for r in page.revisions.select_related("author")]  # fmt: skip

    # --- writing -------------------------------------------------------------------------------------------------
    def _new_revision(self, page: ContentPage, doc: dict, region: dict, user, note: str) -> ContentRevision:
        number = (page.revisions.aggregate(n=Max("number"))["n"] or 0) + 1
        rev = ContentRevision.objects.create(page=page, number=number, document=doc, region=region, author=user,
                                             note=note[:255])  # fmt: skip
        page.current_revision = rev
        page.save(update_fields=["current_revision", "updated_at"])
        newest = page.revisions.order_by("-number").values_list("pk", flat=True)[:HISTORY_KEPT]
        old = page.revisions.exclude(pk__in=[*newest, page.published_revision_id or 0])
        ContentRevision.objects.filter(pk__in=[r.pk for r in old]).delete()
        return rev

    def normalized(self, data: dict) -> dict:
        return document(data, PAGE)

    def save(self, path: str, data: dict, user, *, base: int | None, note: str = "") -> dict:
        source = self._file(path).read_text(encoding="utf-8", errors="replace")
        original, region = restored.read(source)
        region.pop("whole_body", None)
        doc = document(data, PAGE)
        images.foreign(self.site, doc["body"])
        with transaction.atomic():
            page, _ = ContentPage.objects.get_or_create(site=self.site, path=path)
            page = ContentPage.objects.select_for_update().get(pk=page.pk)
            if base != page.current_revision_id:
                raise ValidationError("The page was saved by someone else since you opened it: reload it first")
            current = page.current_revision
            same_as_restored = canonical(doc["body"], PAGE) == canonical(original["body"], PAGE) and (
                doc["title"], doc["description"]) == (original["title"], original["description"])  # fmt: skip
            unchanged = doc == current.document if current else same_as_restored
            if not unchanged:
                rev = self._new_revision(page, doc, region, user, note or "edited")
                AuditLog.record(AuditLog.Kind.CONFIG, self.site, actor=user, action="content_saved", path=path,
                                revision=rev.number)  # fmt: skip
        return self.open(path)

    def restore(self, path: str, revision: int, user) -> dict:
        page = self._page(path)
        old = page.revisions.filter(pk=revision).first() if page else None
        if old is None:
            raise ValidationError("No such revision of this page")
        return self.save(path, old.document, user, base=page.current_revision_id, note=f"restored r{old.number}")

    def discard(self, path: str, user) -> dict:
        with transaction.atomic():
            page = self._page(path, lock=True)
            if page is None or not page.has_draft:
                raise ValidationError("There is no draft to drop")
            page.current_revision = page.published_revision
            page.save(update_fields=["current_revision", "updated_at"])
        AuditLog.record(AuditLog.Kind.CONFIG, self.site, actor=user, action="content_draft_dropped", path=path)
        return self.open(path)

    def revert(self, path: str, user) -> dict:
        """Back to the page as restored: a draft of "no edit", published like any other draft."""
        with transaction.atomic():
            page = self._page(path, lock=True)
            if page is None or page.current_revision_id is None:
                raise ValidationError("The page is as restored already")
            page.current_revision = None
            page.save(update_fields=["current_revision", "updated_at"])
        AuditLog.record(AuditLog.Kind.CONFIG, self.site, actor=user, action="content_reverted", path=path)
        return self.open(path)

    # --- publishing ----------------------------------------------------------------------------------------------
    def can_publish(self, user) -> bool:
        return is_admin(user) or bool(user and user.is_authenticated and user.has_perm("cms.publish_content"))

    def publish(self, paths: list[str], user) -> dict:
        from apps.linkplacement.donors import busy_job

        if not self.can_publish(user):
            raise PermissionDenied("You may not publish edits")
        site = self.site
        if busy := busy_job(site):
            raise ValidationError(f"Job #{busy.pk} ({busy.job_type}) is changing the site: publish when it is done")
        drafts = ContentPage.objects.filter(site=site)
        if paths:
            drafts = drafts.filter(path__in=paths)
        with transaction.atomic():
            locked = drafts.select_for_update(of=("self",)).select_related("current_revision")
            pages = [p for p in locked if p.has_draft]
            if not pages:
                raise ValidationError("Nothing to publish: no page has a draft")
            if blocked := [f"{p.path}: {m}" for p in pages if p.current_revision
                           for m in images.problems(site, p.current_revision.document["body"])]:  # fmt: skip
                raise ValidationError(blocked[:10])
            now = timezone.now()
            for p in pages:
                p.published_revision_id, p.published_at = p.current_revision_id, now
                p.save(update_fields=["published_revision", "published_at", "updated_at"])
        published = sorted(p.path for p in pages)
        job = None
        if site.server_id and site.current_release:  # a site on line: rebuild it with the edits
            job = create_job("redeploy_site", site, user=user)
            enqueue_job(job, queue="deploy")
        AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="content_published", paths=published,
                        job=job.pk if job else None)  # fmt: skip
        return {"published": published, "job": job.pk if job else None}

    def preview_url(self) -> str | None:
        from apps.api.preview import content_preview_url

        return content_preview_url(self.site.pk)

    def build_problems(self, path: str, document: dict) -> list[str]:
        """The document applied to the page as a build applies a revision: what would keep it out of the page."""
        text = self._file(path).read_text(encoding="utf-8", errors="replace")
        applied = restored.apply(text, document, restored.read(text)[1])
        return applied.problems + images.problems(self.site, document["body"])

    def preview_document(self, path: str, document: dict, *, edit: int) -> str | None:
        """The drafts' preview with this page as the proposal: applied when the page is served (the archive and
        the drafts are not written)."""
        from apps.api.preview import content_edit_preview_url

        self._file(path)  # a page of the site
        return content_edit_preview_url(self.site.pk, edit)


class MigratedSource(RestoredSource):
    """A migrated site (apps.migration): the same editing over its approved artifact. The artifact is never
    written; edits are ContentRevisions applied to every build, as for a restored site."""

    def __init__(self, site):
        from apps.migration.build import artifact_dir

        self.site = site
        job = getattr(site, "migration", None)
        if job is None or not job.approved_hash or not artifact_dir(job, job.approved_hash).is_dir():
            raise NoContent("Import the site and approve the result first: there are no pages to edit yet")
        self.root = artifact_dir(job, job.approved_hash)
