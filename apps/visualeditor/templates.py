"""Page templates (models.PageTemplate): a page's blocks kept for the site, to start a new page from or to remake a
page with (Page Manager; ТЗ 7.3).

A template is saved from a page as it is saved: its blocks (a section's too) without ids, an instance keeping its
component's mark. Used, the blocks get new ids (a block's style class is named from its id, so no two pages share
one); what the site no longer has is left out and said: an instance of a component (or its version, or its variant)
gone is a plain block, an image no longer in the library is not there. Applied to a page, the template's blocks take
the place of the page's (its title, description and summary stay) as the page's next revision, through the editor's
own save: its lock, checks, QA and history (an earlier revision restores the page). What it would change is shown
first.
"""

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.aigen.models import GenerationRun
from apps.aigen.services.pages import fresh_ids
from apps.aigen.validation import IMAGE
from apps.builder import blockstyle
from apps.core.models import AuditLog

from . import components, document, services
from .assistant import contract
from .models import PageTemplate

MAX_TEMPLATES = 100


def _without_ids(block: dict) -> dict:
    out = {k: v for k, v in block.items() if k != "id"}
    if "children" in out:
        out["children"] = [_without_ids(c) for c in out["children"]]
    return out


def _row(t: PageTemplate) -> dict:
    return {"id": t.pk, "name": t.name, "description": t.description, "source": t.source,
            "blocks": sum(1 for _ in blockstyle.walk(t.blocks)), "types": [b.get("type") for b in t.blocks],
            "author": getattr(t.author, "username", None), "created_at": t.created_at}  # fmt: skip


def listing(site) -> dict:
    return {"templates": [_row(t) for t in services.source(site).run.page_templates.select_related("author")]}


def _get(run: GenerationRun, template_id) -> PageTemplate:
    template = run.page_templates.filter(pk=template_id).first()
    if template is None:
        raise ValidationError("No such template on this site")
    return template


def save(site, path: str, name, user, *, base: int | None, description: str = "") -> dict:
    """The page as saved (its current revision) as a new template of the site."""
    src = services.source(site)
    page = src._find(path)
    if base != page.current_revision_id:
        raise ValidationError("The page changed since you opened it: save it (or reload it) first")
    name = " ".join(str(name or "").split())[:80]
    if not name:
        raise ValidationError("A template has a name")
    with transaction.atomic():
        run = GenerationRun.objects.select_for_update().get(pk=src.run.pk)  # one count of templates at a time
        if run.page_templates.count() >= MAX_TEMPLATES:
            raise ValidationError(f"At most {MAX_TEMPLATES} templates on a site")
        if run.page_templates.filter(name=name).exists():
            raise ValidationError(f"There is a template named “{name}” already")
        blocks = [_without_ids(b) for b in page.current_revision.content.get("blocks") or []]
        template = PageTemplate.objects.create(run=run, name=name, source=path, blocks=blocks, author=user,
                                               description=" ".join(str(description or "").split())[:300])  # fmt: skip
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="visual_template_saved", template=template.pk,
                    name=name, page=page.pk)  # fmt: skip
    return _row(template)


def delete(site, template_id, user) -> None:
    template = _get(services.source(site).run, template_id)
    AuditLog.record(AuditLog.Kind.CONFIG, template.run, actor=user, action="visual_template_deleted",
                    template=template.pk, name=template.name)  # fmt: skip
    template.delete()


def blocks_of(site, template: PageTemplate) -> tuple[list[dict], list[str]]:
    """The template's blocks as the site can show them now, with new ids, and what was left out of them (notes)."""
    run = template.run
    comps = {c.key: c for c in run.components.prefetch_related("versions")}
    library = set(site.ai_media.values_list("pk", flat=True))
    notes: list[str] = []

    def keep(b: dict) -> dict | None:
        if b.get("type") == IMAGE and b.get("asset") not in library:
            notes.append(f"An image ({b.get('alt') or b.get('asset')}) is no longer in the library: left out")
            return None
        out = dict(b)
        if isinstance(b.get("component"), dict):
            mark, comp = b["component"], comps.get(b["component"].get("ref"))
            if comp is None or not components.has_master(comp, mark.get("version"), components.variant_of(b)):
                notes.append(f"{mark.get('ref')}: no longer a component of the site (or not at that version): "
                             "its blocks are plain ones")  # fmt: skip
                del out["component"]
        if "children" in b:
            out["children"] = [c for c in (keep(c) for c in b["children"]) if c is not None]
        return out

    kept = [b for b in (keep(b) for b in template.blocks) if b is not None]
    if not kept:
        raise ValidationError("Nothing of the template is left to use (its images are gone)")
    return fresh_ids(kept), notes


def apply(site, path: str, template_id, user, *, base: int | None, dry_run: bool = False) -> dict:
    """The template's blocks in place of the page's, as its next revision. Dry run: what it would change, the
    page as it would be (its document) and the notes, nothing saved."""
    src = services.source(site)
    page = src._find(path)
    if base != page.current_revision_id:
        raise ValidationError("The page changed since you opened it: reload it")
    template = _get(src.run, template_id)
    blocks, notes = blocks_of(site, template)
    before = document.of_content(page.current_revision.content, page.current_revision_id)
    after = {**before, "blocks": document.checked_blocks(blocks)}
    if dry_run:
        return {"template": _row(template), "changes": contract.diff(before, after), "notes": notes,
                "removed": sum(1 for _ in blockstyle.walk(before["blocks"])),
                "added": sum(1 for _ in blockstyle.walk(after["blocks"]))}  # fmt: skip
    saved = services.save(site, path, after, user, base=base)
    AuditLog.record(AuditLog.Kind.CONFIG, src.run, actor=user, action="visual_template_applied",
                    template=template.pk, page=page.pk)  # fmt: skip
    return {"page": saved, "notes": notes}


def new_page_blocks(site, template_id) -> list[dict]:
    """A new page's blocks from the template (Page Manager), checked as a save checks them."""
    src = services.source(site)
    blocks, _ = blocks_of(site, _get(src.run, template_id))
    checked = document.checked_blocks(blocks)
    components.check_refs(src.run, checked)
    services.own_images(site, checked)
    return checked
