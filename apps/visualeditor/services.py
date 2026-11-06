"""The Visual Editor's work on a site: which sites it can edit and
how, a page's document, saving it as the page's next revision, rendering blocks for the live canvas.

Saving goes through the AI Generator's own edit (aigen.edit_page): an operator revision, checked by QA, under the
optimistic lock (the revision the editor opened), published only in an approved release. History, restore and
publishing are the Content editor's, which works on the same revisions.
"""

from django.core.exceptions import ValidationError

from apps.aigen import services as aigen
from apps.aigen.builder import render_blocks, styled_look
from apps.builder import blockstyle
from apps.builder.icons import ICONS
from apps.cms.ai import AiSource
from apps.cms.sources import NoContent
from apps.sites.models import Site

from . import components, document


def support(site: Site) -> dict:
    """What the editor can do with this site, said plainly (docs: section 1.1)."""
    if site.kind == Site.Kind.HREFLANG:
        return {"level": "unsupported", "reason": "An hreflang copy repeats its main site: edit the main site.",
                "content": False}  # fmt: skip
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
    own_images(site, content["blocks"])
    if content != page.current_revision.content:
        aigen.edit_page(page, content, user, base_revision=base)
    return open_page(site, path)


def own_images(site: Site, blocks: list[dict]) -> None:
    """An image block shows one of this site's library: another site's is refused, not saved to fail later."""
    from apps.aigen.validation import IMAGE

    wanted = {b["asset"] for b in blockstyle.walk(blocks) if b.get("type") == IMAGE}
    foreign = wanted - set(site.ai_media.filter(pk__in=wanted).values_list("pk", flat=True))
    if foreign:
        raise ValidationError(f"Image {', '.join(map(str, sorted(foreign)))}: not in this site's library")


def render(site: Site, blocks) -> dict:
    """Blocks as the canvas shows them (editor mode: a wrapper per block, no class) and their live CSS."""
    from apps.aigen.services.release import media_files

    src = source(site)
    checked = document.checked_blocks(blocks)
    look = _look(src)
    own = set(site.ai_media.values_list("pk", flat=True))  # another site's library is never shown here
    assets = {k: v for k, v in media_files([{"content": {"blocks": checked}}], editor=True).items() if k in own}
    rendered = {b["id"]: render_blocks([b], look, editor=True, assets=assets) for b in checked}  # sections whole
    return {
        "blocks": rendered,
        "css": blockstyle.css(checked, look.seed, editor=True, unit=look.spacing, shadow=look.shadow),
    }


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
        "hover": list(blockstyle.HOVER_PROPERTIES),  # what the hover state takes (style.hover)
        "icons": sorted(ICONS),
        "presets": [{"key": k, "label": label, "block": b} for k, (label, b) in document.PRESETS.items()],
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


def merged_tokens(tokens: dict, changes: dict) -> dict:
    """The design's tokens with the changes in: a select's "14" is the token's 14, None is back to the Look's own."""
    from apps.aigen.validation import TOKENS

    tokens = dict(tokens)
    for name, value in changes.items():
        allowed = TOKENS.get(name, (None, None))[1]
        if isinstance(value, str) and allowed and not isinstance(allowed[0], str):
            value = next((a for a in allowed if str(a) == value), value)
        if value is None:
            tokens.pop(name, None)
        else:
            tokens[name] = value
    return tokens


def design_problems(site: Site, tokens: dict) -> list[str]:
    """What is wrong with the design's tokens (empty: they may be applied): allowlisted names and values, and
    headings readable on the background (a Look below 4.5:1 already: not made worse)."""
    from apps.aigen.validation import MIN_CONTRAST, TOKENS, contrast, validate_tokens

    problems = validate_tokens({k: v for k, v in tokens.items() if k in TOKENS})
    was = design(site)["shown"]
    shown = was | {k: v for k, v in tokens.items() if k in TOKENS}
    before = contrast(was["primary_color"], was["background_color"])
    after = contrast(shown["primary_color"], shown["background_color"])
    if not problems and after < MIN_CONTRAST and after < before:
        problems.append(f"Headings on the background: contrast below {MIN_CONTRAST}:1 (WCAG AA)")
    return problems


def set_design(site: Site, changes: dict, user, *, base: int) -> dict:
    """The tokens changed for the whole site, as the design's next revision (the operator's; Claude's CSS and the
    header buttons kept). The site's release must be approved again. `base`: the revision the editor showed."""
    from django.db import transaction

    from apps.aigen.models import LookAdaptation
    from apps.aigen.runtime import ensure_editable, void_release
    from apps.aigen.validation import TOKENS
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
        tokens = merged_tokens(dict(current.tokens if current else (run.snapshot["spec"].get("design_tokens") or {})),
                               changes)  # fmt: skip
        problems = design_problems(site, tokens)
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


def component_variant_remove(site: Site, ref: str, name: str, user) -> dict:
    return {"version": components.remove_variant(_component(source(site), ref), str(name or ""), user)}


def component_delete(site: Site, ref: str, user) -> None:
    components.delete(_component(source(site), ref), user)


# --- the Page Manager (apps.aigen.services.pages) ---------------------------------------------------------------
def page_list(site: Site) -> dict:
    """Every page of the site (archived ones too) as the Page Manager shows it: its address, type, status, whether
    it is in the main menu or live, which pages link to it and which of its links lead nowhere."""
    from apps.aigen.services import pages as aipages

    src = source(site)
    run = src.run
    every = src._all()
    where, published, menu, links = src._paths(every), src._published(), aipages.in_menu(run), aipages.link_map(run)
    by_pk = {p.pk: p for p in every}
    titles = {p.category_id: (p.current_revision.content.get("title") if p.current_revision else p.title)
              for p in every if p.page_type == "category" and p.locale == src.primary}  # fmt: skip
    written = {(p.logical_id, p.locale) for p in every if p.current_revision_id}
    untranslated = {p.logical_id: [loc for loc in src.run.locales if (p.logical_id, loc) not in written]
                    for p in every if p.locale == src.primary}  # fmt: skip
    rows = []
    for p in every:
        path = where[p.pk]
        rows.append({
            "path": path, "logical_id": p.logical_id, "locale": p.locale, "page_type": p.page_type,
            "category_id": p.category_id, "category": titles.get(p.category_id, ""), "slug": p.slug,
            "title": (p.current_revision.content.get("title") if p.current_revision else None) or p.title,
            "status": "archived" if p.archived_at else src._status(p, published) if p.current_revision else "planned",
            "archived": bool(p.archived_at), "live": (p.logical_id, p.locale) in published,
            "in_menu": p.logical_id in menu, "primary": p.locale == src.primary,
            "untranslated": untranslated.get(p.logical_id, []) if p.locale == src.primary else [],
            "linked_from": sorted({where[pk] for pk in links["to"].get(path, []) if pk in by_pk and pk != p.pk}),
            "broken_links": sorted(set(links["broken"].get(p.pk, []))),
        })  # fmt: skip
    return {"pages": rows, "types": list(aipages.NEW_TYPES), "locales": src.run.locales, "primary": src.primary,
            "categories": [{"id": k, "title": v} for k, v in titles.items()]}  # fmt: skip


def page_create(site: Site, user, data: dict) -> dict:
    """A new page; with {template}, made of that template's blocks (apps.visualeditor.templates); with {locales},
    translated into those languages of the site at once (aigen.locales.translate_page)."""
    from apps.aigen.services import locales as ailocales
    from apps.aigen.services import pages as aipages

    from . import templates

    src = source(site)
    wanted = data.get("locales") or []
    if not isinstance(wanted, list) or not set(wanted) <= set(src.run.locales) - {src.primary}:
        raise ValidationError({"locales": f"Some of the site's other languages: {', '.join(src.run.locales[1:])}"})
    blocks = templates.new_page_blocks(site, data["template"]) if data.get("template") else None
    if wanted:  # what would stop the translation stops the page too: no page made only half
        others = [loc for loc in src.run.locales if loc != src.primary]
        est = ailocales.translation_estimate(src.run, wanted, others, {"title": data.get("title"),
                                                                       "blocks": blocks or []})  # fmt: skip
        if est["problems"]:
            raise ValidationError(est["problems"])
    page = aipages.create(src.run, user, title=data.get("title"), page_type=data.get("page_type"),
                          category_id=str(data.get("category_id") or ""), slug=str(data.get("slug") or ""),
                          in_menu=data.get("in_menu") is True, blocks=blocks)  # fmt: skip
    out = {"path": src._paths(src._all())[page.pk]}
    if wanted:
        page.refresh_from_db()
        ailocales.translate_page(page, wanted, user)
        out["translating"] = wanted
    return out


def page_action(site: Site, path: str, action: str, user, data: dict) -> dict:
    """duplicate | slug {slug} | menu {on} | archive {redirect_to} | restore | translate {locales, dry_run} ->
    {path, …}."""
    from apps.aigen.services import locales as ailocales
    from apps.aigen.services import pages as aipages

    src = source(site)
    page = src._find(path) if action != "restore" else _any_page(src, path)
    if action == "duplicate":
        copy = aipages.duplicate(page, user)
        return {"path": src._paths(src._all())[copy.pk]}
    if action == "slug":
        out = aipages.set_slug(page, str(data.get("slug") or ""), user)
        return {"path": src._paths(src._all())[page.pk], **out}
    if action == "menu":
        return {"path": path, "changed": aipages.set_in_menu(page, data.get("on") is True, user)}
    if action == "archive":
        redirect_to = str(data.get("redirect_to") or "")
        if redirect_to and redirect_to not in {r["path"] for r in page_list(site)["pages"] if not r["archived"]}:
            raise ValidationError({"redirect_to": "A page of this site that is not archived"})
        live = (page.logical_id, page.locale) in src._published()
        return {"path": path, **aipages.archive(page, user, live=live, redirect_to=redirect_to)}
    if action == "restore":
        aipages.restore(page, user)
        return {"path": src._paths(src._all())[page.pk]}
    if action == "translate":
        wanted = data.get("locales") if isinstance(data.get("locales"), list) else []
        if data.get("dry_run") is True:
            return {"path": path, **ailocales.page_translation_estimate(page, wanted)}
        ailocales.translate_page(page, wanted, user)
        return {"path": path, "translating": wanted}
    raise ValidationError(f"No action {action}")


def _any_page(src: AiSource, path: str):
    """A page by its path, archived or not (restore finds it by the path it had)."""
    every = src._all()
    paths = src._paths(every)
    page = next((p for p in every if paths[p.pk] == path), None)
    if page is None:
        raise ValidationError(f"{path} is not a page of this site")
    return page


# --- Assets: the site's image library (apps.aigen.media), as the editor uses it --------------------------------
def assets(site: Site) -> dict:
    """The site's library, each image with the pages that show it now (their media or image blocks) and whether a
    release would take it (its rights)."""
    from apps.aigen.media import page_images
    from apps.api.aigen import media_json

    src = source(site)
    every = src._all()
    where = src._paths(every)
    used: dict[int, set[str]] = {}
    for p in every:
        if p.current_revision is None or p.archived_at:
            continue
        for m in page_images(p.current_revision.content):
            if isinstance(m.get("asset"), int):
                used.setdefault(m["asset"], set()).add(where[p.pk])
    items = site.ai_media.select_related("site__domain", "rights_confirmed_by")
    return {"assets": [{**media_json(a), "used_on": sorted(used.get(a.pk, ()))} for a in items]}
