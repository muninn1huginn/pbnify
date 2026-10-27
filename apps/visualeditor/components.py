"""Reusable components (models.Component): a master kept once for the site, instances on its pages.

An instance is an ordinary block (or a section with its blocks) marked {"component": {"ref", "version"}}. What it
overrides is what differs from its master at that version, key by key:

    a field         text, items, qa, href, html, level, … (each on its own)
    style.<bp>      the block's style on one breakpoint (base, tablet, mobile_l, mobile_p)
    children        a section's blocks, as a whole (changed, added, removed or moved)

Variants: a component has a master per variant ("default" and any named one), all of one version; an instance says
its variant ({"ref", "version", "variant"}; none: the default) and is compared with that variant's master.

Properties: what an instance may have of its own (PROPERTIES, by the master's type; "children" is a section's slot:
its own blocks). A component that lists them keeps everything else the master's: the editor locks those fields, a
save that adds an override there is refused, and a new master puts them back. None listed: every property is open.

A component in a component: a section's master may hold instances of other components (blocks: a section holds no
section, so it goes one level deep), each with its mark as the master keeps it. A new version of such an inner
component is a new version of every component whose master holds it too (the inner instance in it renewed as on a
page), and both reach the pages. An inner component is not deleted, nor its variant removed, while a master shows it.

A new version of the master is the master everywhere except what each instance overrides; it reaches every page of
the site whose instance it changes as that page's next revision (aigen.edit_page: its lock, QA and audit), all pages
or none.
"""

import secrets
import string

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.aigen.models import GeneratedPage
from apps.builder import blockstyle
from apps.core.models import AuditLog

from . import document
from .models import Component, ComponentVersion

MAX_COMPONENTS = 200
MAX_VARIANTS = 12
DEFAULT = "default"
VARIANT = blockstyle.VARIANT
# what an instance may have of its own, by the master's type: property → its kind (what the editor shows for it)
PROPERTIES = {
    "heading": {"text": "text", "level": "choice", "style": "style"},
    "paragraph": {"text": "text", "style": "style"},
    "list": {"text": "text", "items": "list", "style": "style"},
    "faq": {"text": "text", "qa": "faq", "collapse": "choice", "style": "style"},
    "callout": {"text": "text", "style": "style"},
    "quote": {"text": "text", "style": "style"},
    "cta": {"text": "text", "href": "link", "style": "style"},
    "image": {"asset": "image", "alt": "text", "caption": "text", "style": "style"},
    "button": {"text": "text", "href": "link", "variant": "choice", "style": "style"},
    "card": {"heading": "text", "text": "text", "href": "link", "link_text": "text", "style": "style"},
    "divider": {"line": "choice", "style": "style"},
    "table": {"text": "text", "rows": "table", "header": "choice", "style": "style"},
    "tabs": {"tabs": "tabs", "style": "style"},
    "link": {"text": "text", "href": "link", "rel": "choice", "style": "style"},
    "icon": {"icon": "choice", "text": "text", "size": "choice", "style": "style"},
    "navigation": {"text": "text", "links": "links", "style": "style"},
    "section": {"style": "style", "children": "slot"},
}
_PART_OF = {"html": "text", "items_html": "items", "ordered": "items"}  # a field that goes with a property
_ABC = string.ascii_lowercase + string.digits
_OWN = ("id", "component", "style", "children", "type", "name")  # not a field compared as such


def _key(taken) -> str:
    while (key := "c" + "".join(secrets.choice(_ABC) for _ in range(8))) in taken:
        pass
    return key


def strip(block: dict, *, inner: bool = False) -> dict:
    """The block as a master keeps it: no ids and no mark of its own; its section's blocks without ids, an instance
    among them (`inner`) keeping its mark."""
    out = {k: v for k, v in block.items() if k != "id" and (inner or k != "component")}
    if "children" in out:
        out["children"] = [strip(c, inner=True) for c in out["children"]]
    return out


def overrides(instance: dict, master: dict) -> list[str]:
    """What the instance changed against the master it was made from (module docstring)."""
    keys = sorted(k for k in set(instance) | set(master) if k not in _OWN and instance.get(k) != master.get(k))
    a, b = instance.get("style") or {}, master.get("style") or {}
    keys += [f"style.{bp}" for bp in blockstyle.STYLE_KEYS if a.get(bp) != b.get(bp)]
    if [strip(c, inner=True) for c in instance.get("children") or []] != (master.get("children") or []):
        keys.append("children")
    return keys


def apply(master: dict, instance: dict, keys: list[str], taken: set[str]) -> dict:
    """The new master as this instance: its overridden keys kept, its ids kept (a section's blocks by place; a block
    the master added gets a new one, unique on the page: `taken`)."""
    out = {k: v for k, v in master.items() if k not in ("style", "children")}
    for key in keys:
        if "." in key or key == "children":
            continue
        if key in instance:
            out[key] = instance[key]
        else:
            out.pop(key, None)
    style = {bp: dict(master.get("style", {})[bp]) for bp in blockstyle.STYLE_KEYS if bp in (master.get("style") or {})}
    for bp in blockstyle.STYLE_KEYS:
        if f"style.{bp}" in keys:
            if bp in (instance.get("style") or {}):
                style[bp] = instance["style"][bp]
            else:
                style.pop(bp, None)
    if style:
        out["style"] = style
    if master.get("type") == blockstyle.CONTAINER:
        if "children" in keys:
            out["children"] = instance.get("children") or []
        else:
            mine = instance.get("children") or []
            out["children"] = [{**c, "id": mine[j]["id"] if j < len(mine) else _fresh(taken)}
                               for j, c in enumerate(master.get("children") or [])]  # fmt: skip
    out["id"] = instance["id"]
    out["component"] = instance["component"]
    return out


def _fresh(taken: set[str]) -> str:
    while (bid := "b" + "".join(secrets.choice(_ABC) for _ in range(8))) in taken:
        pass
    taken.add(bid)
    return bid


def prop_of(key: str) -> str:
    """The property an override key belongs to: style.<bp> → style, html → text, …"""
    return "style" if key.startswith("style.") else _PART_OF.get(key, key)


def _value(block: dict, key: str):
    if key.startswith("style."):
        return (block.get("style") or {}).get(key.split(".", 1)[1])
    if key == "children":
        return [strip(c, inner=True) for c in block.get("children") or []]
    return block.get(key)


def variant_of(block: dict) -> str:
    return block["component"].get("variant", DEFAULT)


def instances(blocks: list[dict]):
    for b in blockstyle.walk(blocks):
        if isinstance(b.get("component"), dict):
            yield b


def _pages(run) -> list[GeneratedPage]:
    return list(run.pages.select_related("current_revision").filter(current_revision__isnull=False))


def _masters(comp: Component) -> dict[tuple[int, str], dict]:
    """{(version, variant): master} over the component's versions."""
    out = {}
    for v in comp.versions.all():
        out[(v.version, DEFAULT)] = v.block
        out.update({(v.version, name): block for name, block in (v.variants or {}).items()})
    return out


def has_master(comp: Component, version, variant: str) -> bool:
    """Whether the component had a master of this variant at this version (an instance of it is valid)."""
    return (version, variant) in _masters(comp)


def _current(comp: Component) -> dict[str, dict]:
    """{variant: master} at the component's current version."""
    v = comp.versions.get(version=comp.version)
    return {DEFAULT: v.block, **(v.variants or {})}


def open_keys(comp: Component, keys: list[str]) -> list[str]:
    """The overrides an instance may keep: those of the component's properties (all of them: none listed)."""
    return keys if comp.properties is None else [k for k in keys if prop_of(k) in comp.properties]


def uses(run) -> dict[str, list[int]]:
    """{component key: [page id, …]} over the pages' current revisions (a page once per instance)."""
    out: dict[str, list[int]] = {}
    for page in _pages(run):
        for b in instances(page.current_revision.content.get("blocks") or []):
            out.setdefault(b["component"]["ref"], []).append(page.pk)
    return out


def check_refs(run, blocks: list[dict], before: list[dict] | None = None) -> None:
    """Every instance refers to one of this site's components, at a version and a variant it had, and adds no
    override outside the component's properties (one it had already, from `before`, is left to the next master)."""
    comps = {c.key: c for c in run.components.prefetch_related("versions")}
    had = {b["id"]: b for b in instances(before or [])}
    problems = set()
    for b in instances(blocks):
        ref, version, variant = b["component"]["ref"], b["component"]["version"], variant_of(b)
        comp = comps.get(ref)
        master = _masters(comp).get((version, variant)) if comp else None
        if master is None:
            problems.add(f"{ref}: no such component on this site (or not at version {version}, variant {variant})")
            continue
        old = had.get(b["id"]) if had.get(b["id"], {}).get("component") == b["component"] else None
        opened = set(comp.properties) if comp.properties is not None else set(PROPERTIES[master["type"]])
        # an override of a locked property it had, as it was, waits for the next master; a new or changed one: no
        locked = sorted({prop_of(k) for k in overrides(b, master)
                         if prop_of(k) not in opened and (old is None or _value(old, k) != _value(b, k))})  # fmt: skip
        if locked:
            problems.add(f"«{comp.name}»: {', '.join(locked)} is the component's own (change the master, or detach)")
    if problems:
        raise ValidationError(sorted(problems))


def describe(run, blocks: list[dict]) -> dict[str, dict]:
    """{block id: {ref, name, version, current, variant, stale, overrides, locked}}: what the editor says about each
    instance. stale: its variant's master changed since its version."""
    found = list(instances(blocks))
    if not found:
        return {}
    comps = {c.key: c for c in run.components.prefetch_related("versions")}
    out = {}
    for b in found:
        ref, version, variant = b["component"]["ref"], b["component"]["version"], variant_of(b)
        comp = comps.get(ref)
        masters = _masters(comp) if comp else {}
        master, now = masters.get((version, variant)), masters.get((comp.version, variant)) if comp else None
        props = PROPERTIES.get(b.get("type"), {})
        out[b["id"]] = {"ref": ref, "name": comp.name if comp else "?", "version": version, "variant": variant,
                        "current": comp.version if comp else None, "stale": now is not None and now != master,
                        "overrides": overrides(b, master) if master is not None else [],
                        "locked": sorted(set(props) - set(comp.properties)) if comp and comp.properties is not None
                        else []}  # fmt: skip
    return out


def listing(run) -> list[dict]:
    used = uses(run)
    paths = {}
    if used:
        from apps.cms.ai import AiSource

        src = AiSource(run.site)
        paths = src._paths(src._all())
    out = []
    for c in run.components.prefetch_related("versions"):
        current = _current(c)
        kinds = PROPERTIES[current[DEFAULT]["type"]]
        out.append({"ref": c.key, "name": c.name, "description": c.description, "version": c.version,
                    "block": current[DEFAULT], "variants": current,
                    "properties": [{"name": k, "kind": kind, "open": c.properties is None or k in c.properties}
                                   for k, kind in kinds.items()],
                    "history": [{"version": v.version, "created_at": v.created_at} for v in c.versions.all()[:20]],
                    "pages": sorted({paths.get(pk, "") for pk in used.get(c.key, [])}),
                    "uses": len(used.get(c.key, [])), "updated_at": c.updated_at})  # fmt: skip
    return out


def _find(blocks: list[dict], block_id: str) -> dict:
    block = next((b for b in blockstyle.walk(blocks) if b.get("id") == block_id), None)
    if block is None:
        raise ValidationError("No such block on the page as saved: save the page first")
    return block


def _name(run, name, *, exclude: int | None = None) -> str:
    name = " ".join(str(name or "").split())[:80]
    if not name:
        raise ValidationError("A component has a name")
    if run.components.filter(name=name).exclude(pk=exclude).exists():
        raise ValidationError(f"There is a component named “{name}” already")
    return name


def _properties(kind: str, properties) -> list[str] | None:
    if properties is None:
        return None
    allowed = PROPERTIES[kind]
    if not isinstance(properties, list) or not all(isinstance(p, str) and p in allowed for p in properties):
        raise ValidationError(f"Properties of a {kind}: {', '.join(allowed)}")
    return [p for p in allowed if p in properties]


def create(page: GeneratedPage, block_id: str, name: str, user, *, base: int | None,
           description: str = "") -> Component:  # fmt: skip
    """The saved page's block becomes the master of a new component, and the block its first instance."""
    from apps.aigen.services import edit_page

    run = page.run
    if base != page.current_revision_id:
        raise ValidationError("The page changed since you opened it: reload it")
    content = page.current_revision.content
    block = _find(content.get("blocks") or [], block_id)
    if "component" in block:
        raise ValidationError("This block is a component's instance already")
    parent = next((s for s in content["blocks"] if any(c is block for c in s.get("children") or [])), None)
    if parent is not None and "component" in parent:
        owner = run.components.filter(key=parent["component"]["ref"]).first()
        if owner is not None and owner.properties is not None and "children" not in owner.properties:
            raise ValidationError(f"The blocks of «{owner.name}»'s section are the component's: change its master")
    with transaction.atomic():
        if run.components.count() >= MAX_COMPONENTS:
            raise ValidationError(f"At most {MAX_COMPONENTS} components on a site")
        comp = Component.objects.create(run=run, key=_key(set(run.components.values_list("key", flat=True))),
                                        name=_name(run, name),
                                        description=" ".join(str(description or "").split())[:300])  # fmt: skip
        ComponentVersion.objects.create(component=comp, version=1, block=strip(block), author=user)
        block["component"] = {"ref": comp.key, "version": 1}
        edit_page(page, {**content, "blocks": document.checked_blocks(content["blocks"])}, user, base_revision=base)
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action="visual_component_created", component=comp.key,
                    name=comp.name, page=page.pk)  # fmt: skip
    return comp


def _short(value) -> object:
    text = value if isinstance(value, str) else repr(value) if value is not None else None
    return text if text is None or len(text) <= 160 else text[:157] + "…"


def _changes(before: dict, after: dict) -> list[dict]:
    """What an instance shows differently after an update: each key with its value before and after."""
    out = []
    for key in overrides(after, before):
        if key.startswith("style."):
            bp = key.split(".", 1)[1]
            a, b = (before.get("style") or {}).get(bp), (after.get("style") or {}).get(bp)
        elif key == "children":
            a, b = len(before.get("children") or []), len(after.get("children") or [])
            a, b = f"{a} block(s)", f"{b} block(s)"
        else:
            a, b = before.get(key), after.get(key)
        out.append({"key": key, "before": _short(a), "after": _short(b)})
    return out


def _renew(b, ctx):
    """The block with the new masters if it is an instance of the component they change (a section: its blocks
    too). ctx: comp, masters (every version's), new ({variant: master}), version, taken, report."""
    comp = ctx["comp"]
    if isinstance(b.get("component"), dict) and b["component"]["ref"] == comp.key:
        variant = variant_of(b)
        old, new = ctx["masters"].get((b["component"]["version"], variant)), ctx["new"].get(variant)
        behind = ctx["force"] and b["component"]["version"] != ctx["version"]
        if new is not None and (old != new or behind):  # a variant the new version has, changed by it
            keys = open_keys(comp, overrides(b, old if old is not None else new))
            after = apply(new, {**b, "component": {**b["component"], "version": ctx["version"]}}, keys, ctx["taken"])
            # kept: what stays the instance's own (an override the new master happens to equal is no longer one)
            ctx["report"].append({"block": b["id"], "variant": variant, "kept": overrides(after, new),
                                  "changes": _changes(b, after)})  # fmt: skip
            return after
        return b
    if b.get("type") == blockstyle.CONTAINER:
        return {**b, "children": [_renew(c, ctx) for c in b.get("children") or []]}
    return b


def _plan(comp: Component, new: dict[str, dict], version: int, *, force: bool = False):
    """Every page with an instance that the masters `new` ({variant: master}) as `version` change, and that page's
    content with them: [(page, content, [{block, variant, kept, changes}])]. Nothing is saved. force: every
    instance, changed or not (the version brought up to date)."""
    masters = _masters(comp)
    out = []
    for page in _pages(comp.run):
        content = page.current_revision.content
        blocks = content.get("blocks") or []
        if not any(b["component"]["ref"] == comp.key for b in instances(blocks)):
            continue
        ctx = {"comp": comp, "masters": masters, "new": new, "version": version, "force": force, "report": [],
               "taken": {b["id"] for b in blockstyle.walk(blocks) if isinstance(b.get("id"), str)}}  # fmt: skip
        renewed = [_renew(b, ctx) for b in blocks]
        if ctx["report"]:
            out.append((page, {**content, "blocks": renewed}, ctx["report"]))
    return out


def impact(comp: Component, new: dict[str, dict], version: int) -> dict:
    """What making `new` ({variant: master}) the component's `version` would do to every page, without doing it:
    the pages, each instance's kept overrides and changes, and what the pages' checks would refuse (then nothing is
    applied)."""
    from apps.aigen.validation import check_content
    from apps.cms.ai import AiSource

    plan = _plan(comp, new, version)
    src = AiSource(comp.run.site)
    paths = src._paths(src._all()) if plan else {}  # a page's path is worked out among all of them
    pages = [{"path": paths.get(page.pk, ""), "instances": report, "problems": check_content(dict(content))}
             for page, content, report in plan]  # fmt: skip
    return {"ref": comp.key, "name": comp.name, "version": version, "pages": pages,
            "instances": sum(len(p["instances"]) for p in pages),
            "holders": [h.name for h in holders(comp) if _renewed(h, comp, new, version) != _current(h)],
            "blocked": any(p["problems"] for p in pages)}  # fmt: skip


def _spread(comp: Component, user, *, force: bool = False) -> int:
    """The current version to every instance it changes, each page as its next revision (its checks and QA; one page
    refused: none changed, the caller's transaction); returns the pages changed."""
    from apps.aigen.services import edit_page

    plan = _plan(comp, _current(comp), comp.version, force=force)
    for page, content, _ in plan:
        edit_page(page, content, user, base_revision=page.current_revision_id)
    return len(plan)


def _instance(page: GeneratedPage, block_id: str, *, base: int | None) -> dict:
    if base != page.current_revision_id:
        raise ValidationError("The page changed since you opened it: reload it")
    block = _find(page.current_revision.content.get("blocks") or [], block_id)
    if "component" not in block:
        raise ValidationError("This block is not a component's instance")
    return block


def _up_to_date(comp: Component, block: dict) -> None:
    masters = _masters(comp)
    if masters.get((block["component"]["version"], variant_of(block))) != masters.get((comp.version,
                                                                                      variant_of(block))):  # fmt: skip
        raise ValidationError("This instance is of an older version: update it to the current one first")


def _shows(masters: dict[str, dict], key: str, variant: str | None = None) -> bool:
    """Whether the masters ({variant: master}) hold an instance of the component `key` (of that variant)."""
    return any(c["component"]["ref"] == key and variant in (None, variant_of(c))
               for m in masters.values() for c in instances(m.get("children") or []))  # fmt: skip


def holders(comp: Component, variant: str | None = None) -> list[Component]:
    """The other components whose current masters hold an instance of `comp` (of that variant)."""
    return [c for c in comp.run.components.exclude(pk=comp.pk).prefetch_related("versions")
            if _shows(_current(c), comp.key, variant)]  # fmt: skip


def _renewed(holder: Component, comp: Component, new: dict[str, dict], version: int) -> dict[str, dict]:
    """The holder's current masters with their instances of `comp` renewed to `new` as `version` (as on a page)."""
    ctx = {"comp": comp, "masters": _masters(comp), "new": new, "version": version, "force": False, "report": [],
           "taken": set()}  # fmt: skip
    out = {}
    for name, master in _current(holder).items():
        kids = [{**c, "id": f"m{j}"} for j, c in enumerate(master.get("children") or [])]  # ids for the moment
        out[name] = strip(_renew({**master, "children": kids}, ctx))
    return out


def _new_version(comp: Component, new: dict[str, dict], user, *, action: str, **audit) -> int:
    """`new` ({variant: master}) as the component's next version, on every page, and of every component holding it
    (their next versions, on every page too); under the caller's lock on comp. Returns the pages changed."""
    if new == _current(comp):
        raise ValidationError("That is the component as it is: nothing to change")
    comp.version += 1
    comp.save(update_fields=["version", "updated_at"])
    ComponentVersion.objects.create(component=comp, version=comp.version, block=new[DEFAULT], author=user,
                                    variants={k: v for k, v in new.items() if k != DEFAULT})  # fmt: skip
    changed = _spread(comp, user)
    for holder in holders(comp):
        holder = Component.objects.select_for_update().get(pk=holder.pk)
        renewed = _renewed(holder, comp, new, comp.version)
        if renewed != _current(holder):
            changed += _new_version(holder, renewed, user, action="visual_component_updated", inner=comp.key)
    AuditLog.record(AuditLog.Kind.CONFIG, comp.run, actor=user, action=action, component=comp.key,
                    version=comp.version, pages=changed, **audit)  # fmt: skip
    return changed


def push(page: GeneratedPage, block_id: str, user, *, base: int | None, dry_run: bool = False):
    """The saved page's instance as its variant's master in the next version, then on every page (overrides kept).
    Dry run: impact() of it, nothing saved."""
    block = _instance(page, block_id, base=base)
    comp = Component.objects.get(run=page.run, key=block["component"]["ref"])
    new = {**_current(comp), variant_of(block): strip(block)}
    if dry_run:
        return impact(comp, new, comp.version + 1)
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(pk=comp.pk)
        _up_to_date(comp, block)
        changed = _new_version(comp, {**_current(comp), variant_of(block): strip(block)}, user,
                               action="visual_component_updated", page=page.pk)  # fmt: skip
    return comp, changed


def add_variant(page: GeneratedPage, block_id: str, name: str, user, *, base: int | None):
    """The saved page's instance as a new variant of its component (the next version; no other instance changes),
    and that instance of it."""
    from apps.aigen.services import edit_page

    block = _instance(page, block_id, base=base)
    name = str(name or "").strip().lower()
    if not VARIANT.match(name) or name == DEFAULT:
        raise ValidationError("A variant's name: up to 24 lowercase letters, digits and hyphens, not “default”")
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(run=page.run, key=block["component"]["ref"])
        _up_to_date(comp, block)
        current = _current(comp)
        if name in current:
            raise ValidationError(f"«{comp.name}» has a variant “{name}” already")
        if len(current) >= MAX_VARIANTS:
            raise ValidationError(f"At most {MAX_VARIANTS} variants of a component")
        changed = _new_version(comp, {**current, name: strip(block)}, user, action="visual_component_variant_added",
                               variant=name, page=page.pk)  # fmt: skip
        page.refresh_from_db()
        content = page.current_revision.content
        mark = {"ref": comp.key, "version": comp.version, "variant": name}

        def marked(b):
            if b.get("id") == block_id:
                return {**b, "component": mark}
            if b.get("type") == blockstyle.CONTAINER:
                return {**b, "children": [marked(c) for c in b.get("children") or []]}
            return b

        edit_page(page, {**content, "blocks": [marked(b) for b in content["blocks"]]}, user,
                  base_revision=page.current_revision_id)  # fmt: skip
    return comp, changed


def revert(comp: Component, version: int, user, *, dry_run: bool = False):
    """An earlier version of the masters back, as the next one, on every page: a global change undone."""
    old = comp.versions.filter(version=version).first()
    if old is None:
        raise ValidationError("No such version of the component")
    new = {DEFAULT: old.block, **(old.variants or {})}
    keys = set(comp.run.components.values_list("key", flat=True))
    if gone := sorted({c["component"]["ref"] for m in new.values() for c in instances(m.get("children") or [])} - keys):
        raise ValidationError(f"Version {version} shows a component deleted since ({', '.join(gone)})")
    if dry_run:
        return impact(comp, new, comp.version + 1)
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(pk=comp.pk)
        changed = _new_version(comp, new, user, action="visual_component_reverted", to=version)
    return comp, changed


def sync(comp: Component, user) -> int:
    """Older instances (a page restored, one made before the last update) brought to the current version."""
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(pk=comp.pk)
        changed = _spread(comp, user, force=True)
    AuditLog.record(AuditLog.Kind.CONFIG, comp.run, actor=user, action="visual_component_synced",
                    component=comp.key, version=comp.version, pages=changed)  # fmt: skip
    return changed


def describe_as(comp: Component, user, *, name=None, description=None, properties=...) -> Component:
    """A new name, description or properties (None: all open): the component's own, no page changes now; a locked
    property comes back to the master with its next version."""
    if name is not None:
        comp.name = _name(comp.run, name, exclude=comp.pk)
    if description is not None:
        comp.description = " ".join(str(description).split())[:300]
    if properties is not ...:
        comp.properties = _properties(_current(comp)[DEFAULT]["type"], properties)
        AuditLog.record(AuditLog.Kind.CONFIG, comp.run, actor=user, action="visual_component_properties",
                        component=comp.key, properties=comp.properties)  # fmt: skip
    comp.save(update_fields=["name", "description", "properties", "updated_at"])
    return comp


def remove_variant(comp: Component, name: str, user) -> int:
    """A variant out of the component (its next version; no instance changes): only one no page uses, and never the
    default. Returns the version."""
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(pk=comp.pk)
        current = _current(comp)
        if name == DEFAULT or name not in current:
            raise ValidationError(f"«{comp.name}» has no variant “{name}” to remove (the default stays)")
        used = [page.pk for page in _pages(comp.run) for b in instances(page.current_revision.content.get("blocks")
                or []) if b["component"]["ref"] == comp.key and variant_of(b) == name]  # fmt: skip
        if used:
            raise ValidationError(f"{len(used)} instance(s) on pages show the variant “{name}”: switch or detach them")
        if shown := holders(comp, name):
            raise ValidationError(f"«{shown[0].name}» shows the variant “{name}”: change its master first")
        _new_version(comp, {k: v for k, v in current.items() if k != name}, user,
                     action="visual_component_variant_removed", variant=name)  # fmt: skip
    return comp.version


def delete(comp: Component, user) -> None:
    """Only a component no page uses: an instance is detached in the editor first (it stays as a block)."""
    if comp.key in uses(comp.run):
        raise ValidationError("Pages still use this component: detach its instances first")
    if shown := holders(comp):
        raise ValidationError(f"«{shown[0].name}» shows this component: change its master first")
    AuditLog.record(AuditLog.Kind.CONFIG, comp.run, actor=user, action="visual_component_deleted",
                    component=comp.key, name=comp.name)  # fmt: skip
    comp.delete()
