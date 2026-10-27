"""The Visual Editor's work on a site (docs/AI_VISUAL_EDITOR_IMPLEMENTATION_PLAN.md): which sites it can edit and
how, a page's document, saving it as the page's next revision, rendering blocks for the live canvas.

Saving goes through the AI Generator's own edit (aigen.edit_page): an operator revision, checked by QA, under the
optimistic lock (the revision the editor opened), published only in an approved release. History, restore and
publishing are the Content editor's, which works on the same revisions.
"""

from django.core.exceptions import ValidationError

from apps.aigen import services as aigen
from apps.aigen.builder import render_blocks, styled_look
from apps.builder import blockstyle
from apps.cms.ai import AiSource
from apps.cms.sources import NoContent
from apps.sites.models import Site

from . import document


def support(site: Site) -> dict:
    """What the editor can do with this site, said plainly (docs: section 1.1)."""
    if site.kind in (Site.Kind.WAYBACK, Site.Kind.MIGRATED):
        why = ("A restored or migrated site is its own HTML and CSS: the visual editor does not rewrite it. Edit its "
               "text in Content, or ask the AI Editor there.")  # fmt: skip
        return {"level": "limited", "reason": why, "content": True}
    if not aigen.has_generator(site):
        return {"level": "unsupported", "reason": "This site's pages are made by its template: there is nothing to "
                "edit visually.", "content": False}  # fmt: skip
    try:
        AiSource(site)
    except NoContent as exc:
        return {"level": "unsupported", "reason": exc.messages[0], "content": False}
    return {"level": "native", "reason": "", "content": True}


def source(site: Site) -> AiSource:
    level = support(site)
    if level["level"] != "native":
        raise NoContent(level["reason"])
    return AiSource(site)


def _look(src: AiSource):
    manifest = aigen.release_manifest(src.run)
    return styled_look(manifest["look_seed"], manifest["tokens"])


def open_page(site: Site, path: str) -> dict:
    src = source(site)
    page = src._find(path)
    rev = page.current_revision
    return {**document.of_content(rev.content, rev.pk), "path": path, "revision": rev.pk,
            "status": src.open(path)["status"]}  # fmt: skip


def save(site: Site, path: str, doc: dict, user, *, base: int | None) -> dict:
    """The document as the page's next revision; the same document again makes none."""
    src = source(site)
    page = src._find(path)
    if base != page.current_revision_id:
        raise ValidationError("The page changed since you opened it (another editor or tab): reload it")
    content = document.content_of(page.current_revision.content, doc)
    if content != page.current_revision.content:
        aigen.edit_page(page, content, user, base_revision=base)
    return open_page(site, path)


def render(site: Site, blocks) -> dict:
    """Blocks as the canvas shows them (editor mode: a wrapper per block, no class) and their live CSS."""
    src = source(site)
    checked = document.checked_blocks(blocks)
    look = _look(src)
    return {"blocks": {b["id"]: render_blocks([b], look, editor=True) for b in checked},  # top level: sections whole
            "css": blockstyle.css(checked, look.seed, editor=True)}  # fmt: skip


def canvas_url(site: Site) -> str | None:
    return source(site).editor_canvas()


def schema() -> dict:
    """What the editor offers: block types, the style properties and the breakpoints."""
    return {
        "schema_version": document.SCHEMA_VERSION,
        "blocks": [
            {"type": t, "label": document.LABELS[t], "new": document.NEW_BLOCK[t]}
            for t in (*document.TYPES, document.CONTAINER)
        ],
        "properties": [
            {"name": n, "css": p[0], "label": p[2], "layout": n in blockstyle.LAYOUT}
            for n, p in blockstyle.PROPERTIES.items()
        ],  # fmt: skip
        "breakpoints": [
            {"key": k, "max_width": w, "label": label, "canvas": c} for k, w, label, c in blockstyle.BREAKPOINTS
        ],  # fmt: skip
    }
