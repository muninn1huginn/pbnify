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

from . import components, document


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
    doc = document.of_content(rev.content, rev.pk)
    return {**doc, "path": path, "revision": rev.pk, "status": src.open(path)["status"],
            "instances": components.describe(src.run, doc["blocks"])}  # fmt: skip


def save(site: Site, path: str, doc: dict, user, *, base: int | None) -> dict:
    """The document as the page's next revision; the same document again makes none."""
    src = source(site)
    page = src._find(path)
    if base != page.current_revision_id:
        raise ValidationError("The page changed since you opened it (another editor or tab): reload it")
    content = document.content_of(page.current_revision.content, doc)
    components.check_refs(src.run, content["blocks"], page.current_revision.content.get("blocks"))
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


# --- the site's design tokens (the AI Generator's, apps.aigen.validation.TOKENS) ------------------------------
def _font_key(stack: str) -> str | None:
    from apps.aigen.validation import FONTS

    return next((k for k, v in FONTS.items() if v == stack), None)


def design(site: Site) -> dict:
    """The site's tokens: the ones set (its design's last revision), what the site shows for each (its Look under
    them) and what each may be; every page of the site follows them."""
    from apps.aigen.validation import TOKENS

    src = source(site)
    adaptation = src.run.look_adaptations.first()
    manifest = aigen.release_manifest(src.run)
    tokens = manifest["tokens"]
    look = styled_look(manifest["look_seed"], tokens)
    shown = {"primary_color": look.colors[0], "background_color": look.colors[1], "accent_color": look.colors[2],
             "font_heading": _font_key(look.font_heading), "font_body": _font_key(look.font_body),
             **{k: getattr(look, k) for k in TOKENS if hasattr(look, k)}}  # fmt: skip
    return {
        "revision": adaptation.revision if adaptation else 0,
        "set": {k: v for k, v in tokens.items() if k in TOKENS},
        "shown": {k: shown.get(k) for k in TOKENS},
        "tokens": [{"name": k, "kind": kind, "choices": allowed} for k, (kind, allowed) in TOKENS.items()],
        "pages": len(manifest["pages"]),
        "history": [
            {"revision": a.revision, "author": a.author_kind, "created_at": a.created_at}
            for a in src.run.look_adaptations.all()[:20]
        ],  # fmt: skip
    }


def set_design(site: Site, changes: dict, user, *, base: int) -> dict:
    """The tokens changed for the whole site, as the design's next revision (the operator's; Claude's CSS and the
    header buttons kept). The site's release must be approved again. `base`: the revision the editor showed."""
    from django.db import transaction

    from apps.aigen.models import LookAdaptation
    from apps.aigen.runtime import ensure_editable, void_release
    from apps.aigen.validation import MIN_CONTRAST, TOKENS, contrast, validate_tokens
    from apps.core.models import AuditLog

    src = source(site)
    run = src.run
    ensure_editable(run)
    if not isinstance(changes, dict) or not changes:
        raise ValidationError("Nothing to change")
    unknown = sorted(set(changes) - set(TOKENS))
    if unknown:  # Claude's CSS and the header buttons are its design's, never set from here
        raise ValidationError([f"{name}: not a design token the editor sets" for name in unknown])
    with transaction.atomic():
        current = run.look_adaptations.select_for_update().first()
        if (current.revision if current else 0) != base:
            raise ValidationError("The site's design changed since you opened it: reload it")
        tokens = dict(current.tokens if current else (run.snapshot["spec"].get("design_tokens") or {}))
        for name, value in changes.items():
            allowed = TOKENS.get(name, (None, None))[1]
            if isinstance(value, str) and allowed and not isinstance(allowed[0], str):
                value = next((a for a in allowed if str(a) == value), value)  # "14" from a select → 14
            if value is None:
                tokens.pop(name, None)  # back to the Look's own
            else:
                tokens[name] = value
        problems = validate_tokens({k: v for k, v in tokens.items() if k in TOKENS})
        was = design(site)["shown"]
        shown = was | {k: v for k, v in tokens.items() if k in TOKENS}
        before = contrast(was["primary_color"], was["background_color"])
        after = contrast(shown["primary_color"], shown["background_color"])
        if not problems and after < MIN_CONTRAST and after < before:  # a Look below it already: not made worse
            problems.append(f"Headings on the background: contrast below {MIN_CONTRAST}:1 (WCAG AA)")
        if problems:
            raise ValidationError(problems)
        revision = (current.revision if current else 0) + 1
        LookAdaptation.objects.create(run=run, revision=revision, tokens=tokens, author_kind="operator")
    void_release(run, "design tokens changed in the Visual Editor", user)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="visual_design_changed", revision=revision,
                    changes={k: v for k, v in changes.items()})  # fmt: skip
    return design(site)


def restore_design(site: Site, revision: int, user, *, base: int) -> dict:
    """An earlier revision of the design back, as the next one."""
    src = source(site)
    old = src.run.look_adaptations.filter(revision=revision).first()
    if old is None:
        raise ValidationError("No such revision of the design")
    current = design(site)["set"]
    from apps.aigen.validation import TOKENS

    changes = {k: old.tokens.get(k) for k in set(TOKENS) & (set(current) | set(old.tokens))}
    return set_design(site, changes, user, base=base)


# --- reusable components (apps.visualeditor.components) -------------------------------------------------------
def _component(src: AiSource, ref: str):
    comp = src.run.components.filter(key=ref).first()
    if comp is None:
        raise ValidationError("No such component on this site")
    return comp


def component_list(site: Site) -> dict:
    return {"components": components.listing(source(site).run)}


def component_create(site: Site, path: str, block_id: str, name: str, user, *, base, description="") -> dict:
    src = source(site)
    comp = components.create(src._find(path), block_id, name, user, base=base, description=description)
    return {"ref": comp.key, "page": open_page(site, path)}


def component_push(site: Site, ref: str, path: str, block_id: str, user, *, base, dry_run: bool) -> dict:
    src = source(site)
    page = src._find(path)
    found = (b for b in components.instances(page.current_revision.content.get("blocks") or [])
             if b.get("id") == block_id)  # fmt: skip
    if next((b["component"]["ref"] for b in found), None) != ref:
        raise ValidationError("This block is not an instance of that component")
    if dry_run:
        return components.push(page, block_id, user, base=base, dry_run=True)
    comp, changed = components.push(page, block_id, user, base=base)
    return {"version": comp.version, "pages": changed, "page": open_page(site, path)}


def component_revert(site: Site, ref: str, version: int, user, *, dry_run: bool) -> dict:
    comp = _component(source(site), ref)
    if dry_run:
        return components.revert(comp, version, user, dry_run=True)
    comp, changed = components.revert(comp, version, user)
    return {"version": comp.version, "pages": changed}


def component_sync(site: Site, ref: str, user) -> dict:
    return {"pages": components.sync(_component(source(site), ref), user)}


def component_edit(site: Site, ref: str, user, *, name=None, description=None, properties=...) -> dict:
    comp = components.describe_as(_component(source(site), ref), user, name=name, description=description,
                                  properties=properties)  # fmt: skip
    return {"ref": comp.key, "name": comp.name, "description": comp.description, "properties": comp.properties}


def component_variant(site: Site, ref: str, path: str, block_id: str, name: str, user, *, base) -> dict:
    src = source(site)
    page = src._find(path)
    found = (b for b in components.instances(page.current_revision.content.get("blocks") or [])
             if b.get("id") == block_id)  # fmt: skip
    if next((b["component"]["ref"] for b in found), None) != ref:
        raise ValidationError("This block is not an instance of that component")
    comp, _ = components.add_variant(page, block_id, name, user, base=base)
    return {"version": comp.version, "page": open_page(site, path)}


def component_delete(site: Site, ref: str, user) -> None:
    components.delete(_component(source(site), ref), user)
