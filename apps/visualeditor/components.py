"""Reusable components (models.Component): a master kept once for the site, instances on its pages.

An instance is an ordinary block (or a section with its blocks) marked {"component": {"ref", "version"}}. What it
overrides is what differs from its master at that version, key by key:

    a field         text, items, qa, href, html, level, … (each on its own)
    style.<bp>      the block's style on one breakpoint (base, tablet, mobile_l, mobile_p)
    children        a section's blocks, as a whole (changed, added, removed or moved)

A new version of the master is the master everywhere except what each instance overrides; it reaches every page of
the site as that page's next revision (aigen.edit_page: its lock, QA and audit), all pages or none.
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
_ABC = string.ascii_lowercase + string.digits
_OWN = ("id", "component", "style", "children", "type")  # not a field compared as such


def _key(taken) -> str:
    while (key := "c" + "".join(secrets.choice(_ABC) for _ in range(8))) in taken:
        pass
    return key


def strip(block: dict) -> dict:
    """The block as a master keeps it: no ids, no mark (its section's blocks' neither)."""
    out = {k: v for k, v in block.items() if k not in ("id", "component")}
    if "children" in out:
        out["children"] = [strip(c) for c in out["children"]]
    return out


def overrides(instance: dict, master: dict) -> list[str]:
    """What the instance changed against the master it was made from (module docstring)."""
    keys = sorted(k for k in set(instance) | set(master) if k not in _OWN and instance.get(k) != master.get(k))
    a, b = instance.get("style") or {}, master.get("style") or {}
    keys += [f"style.{bp}" for bp in blockstyle.KEYS if a.get(bp) != b.get(bp)]
    if [strip(c) for c in instance.get("children") or []] != (master.get("children") or []):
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
    style = {bp: dict(master.get("style", {})[bp]) for bp in blockstyle.KEYS if bp in (master.get("style") or {})}
    for bp in blockstyle.KEYS:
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


def instances(blocks: list[dict]):
    for b in blockstyle.walk(blocks):
        if isinstance(b.get("component"), dict):
            yield b


def _pages(run) -> list[GeneratedPage]:
    return list(run.pages.select_related("current_revision").filter(current_revision__isnull=False))


def uses(run) -> dict[str, list[int]]:
    """{component key: [page id, …]} over the pages' current revisions."""
    out: dict[str, list[int]] = {}
    for page in _pages(run):
        for b in instances(page.current_revision.content.get("blocks") or []):
            out.setdefault(b["component"]["ref"], []).append(page.pk)
    return out


def check_refs(run, blocks: list[dict]) -> None:
    """Every instance refers to one of this site's components, at a version it had."""
    known = {c.key: c.version for c in run.components.all()}
    problems = sorted({f"{b['component']['ref']}: no such component on this site (or not at version "
                       f"{b['component']['version']})" for b in instances(blocks)
                       if not 1 <= b["component"]["version"] <= known.get(b["component"]["ref"], 0)})  # fmt: skip
    if problems:
        raise ValidationError(problems)


def describe(run, blocks: list[dict]) -> dict[str, dict]:
    """{block id: {ref, name, version, current, overrides}}: what the editor says about each instance."""
    found = list(instances(blocks))
    if not found:
        return {}
    comps = {c.key: c for c in run.components.all()}
    masters = {(v.component.key, v.version): v.block
               for v in ComponentVersion.objects.filter(component__run=run).select_related("component")}  # fmt: skip
    out = {}
    for b in found:
        ref, version = b["component"]["ref"], b["component"]["version"]
        comp, master = comps.get(ref), masters.get((ref, version))
        out[b["id"]] = {"ref": ref, "name": comp.name if comp else "?", "version": version,
                        "current": comp.version if comp else None,
                        "overrides": overrides(b, master) if master is not None else []}  # fmt: skip
    return out


def listing(run) -> list[dict]:
    used = uses(run)
    paths = {}
    if used:
        from apps.cms.ai import AiSource

        pages = AiSource(run.site)._all()
        paths = AiSource(run.site)._paths(pages)
    return [{"ref": c.key, "name": c.name, "description": c.description, "version": c.version,
             "block": c.versions.first().block,
             "history": [{"version": v.version, "created_at": v.created_at} for v in c.versions.all()[:20]],
             "pages": sorted({paths.get(pk, "") for pk in used.get(c.key, [])}), "uses": len(used.get(c.key, [])),
             "updated_at": c.updated_at} for c in run.components.prefetch_related("versions")]  # fmt: skip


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
        raise ValidationError("A block of a component's section is that component's: make the section one instead")
    if block.get("type") == blockstyle.CONTAINER and any("component" in c for c in block.get("children") or []):
        raise ValidationError("A section holding an instance cannot be a component (one level of components)")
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


def _renew(b, stale, ref, version, master, olds, taken, report):
    """The block as `master` at `version` if it is one of the stale instances (a section: its blocks too)."""
    if any(b is s for s in stale):
        keys = overrides(b, olds.get(b["component"]["version"], master))
        after = apply(master, {**b, "component": {"ref": ref, "version": version}}, keys, taken)
        # kept: what stays the instance's own (an override the new master happens to equal is no longer one)
        report.append({"block": b["id"], "kept": overrides(after, master), "changes": _changes(b, after)})
        return after
    if b.get("type") == blockstyle.CONTAINER:
        return {**b, "children": [_renew(c, stale, ref, version, master, olds, taken, report)
                                  for c in b.get("children") or []]}  # fmt: skip
    return b


def _plan(comp: Component, master: dict, version: int):
    """Every page with an instance of `comp` not at `version`, and that page's content with `master` as `version`
    in it: [(page, content, [{block, kept, changes}])]. Nothing is saved."""
    olds = {v.version: v.block for v in comp.versions.all()}
    out = []
    for page in _pages(comp.run):
        content = page.current_revision.content
        blocks = content.get("blocks") or []
        stale = [b for b in instances(blocks) if b["component"]["ref"] == comp.key
                 and b["component"]["version"] != version]  # fmt: skip
        if not stale:
            continue
        taken = {b["id"] for b in blockstyle.walk(blocks) if isinstance(b.get("id"), str)}
        report: list[dict] = []
        renewed = [_renew(b, stale, comp.key, version, master, olds, taken, report) for b in blocks]
        out.append((page, {**content, "blocks": renewed}, report))
    return out


def impact(comp: Component, master: dict, version: int) -> dict:
    """What making `master` the component's `version` would do to every page, without doing it: the pages, each
    instance's kept overrides and changes, and what the pages' checks would refuse (then nothing is applied)."""
    from apps.aigen.validation import check_content
    from apps.cms.ai import AiSource

    plan = _plan(comp, master, version)
    src = AiSource(comp.run.site)
    paths = src._paths(src._all()) if plan else {}  # a page's path is worked out among all of them
    pages = [{"path": paths.get(page.pk, ""), "instances": report, "problems": check_content(dict(content))}
             for page, content, report in plan]  # fmt: skip
    return {"ref": comp.key, "name": comp.name, "version": version, "pages": pages,
            "instances": sum(len(p["instances"]) for p in pages),
            "blocked": any(p["problems"] for p in pages)}  # fmt: skip


def spread(comp: Component, user) -> int:
    """The master's current version to every instance of it that is older, each page as its next revision (its
    checks and QA; one page refused: none changed, the caller's transaction); returns the pages changed."""
    from apps.aigen.services import edit_page

    plan = _plan(comp, comp.versions.get(version=comp.version).block, comp.version)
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


def _new_version(comp: Component, master: dict, user, *, action: str, **audit) -> int:
    """`master` as the component's next version, on every page; under the caller's lock on `comp`."""
    if master == comp.versions.get(version=comp.version).block:
        raise ValidationError("That is the component as it is: nothing to change")
    comp.version += 1
    comp.save(update_fields=["version", "updated_at"])
    ComponentVersion.objects.create(component=comp, version=comp.version, block=master, author=user)
    changed = spread(comp, user)
    AuditLog.record(AuditLog.Kind.CONFIG, comp.run, actor=user, action=action, component=comp.key,
                    version=comp.version, pages=changed, **audit)  # fmt: skip
    return changed


def push(page: GeneratedPage, block_id: str, user, *, base: int | None, dry_run: bool = False):
    """The saved page's instance as the master's next version, then on every page (its overrides kept). Dry run:
    impact() of it, nothing saved."""
    block = _instance(page, block_id, base=base)
    comp = Component.objects.get(run=page.run, key=block["component"]["ref"])
    if dry_run:
        return impact(comp, strip(block), comp.version + 1)
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(pk=comp.pk)
        if block["component"]["version"] != comp.version:
            raise ValidationError("This instance is of an older version: update it to the current one first")
        changed = _new_version(comp, strip(block), user, action="visual_component_updated", page=page.pk)
    return comp, changed


def revert(comp: Component, version: int, user, *, dry_run: bool = False):
    """An earlier version of the master back, as the next one, on every page: a global change undone."""
    old = comp.versions.filter(version=version).first()
    if old is None:
        raise ValidationError("No such version of the component")
    if dry_run:
        return impact(comp, old.block, comp.version + 1)
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(pk=comp.pk)
        changed = _new_version(comp, old.block, user, action="visual_component_reverted", to=version)
    return comp, changed


def sync(comp: Component, user) -> int:
    """Older instances (a page restored, one made before the last update) brought to the current version."""
    with transaction.atomic():
        comp = Component.objects.select_for_update().get(pk=comp.pk)
        changed = spread(comp, user)
    AuditLog.record(AuditLog.Kind.CONFIG, comp.run, actor=user, action="visual_component_synced",
                    component=comp.key, version=comp.version, pages=changed)  # fmt: skip
    return changed


def describe_as(comp: Component, user, *, name=None, description=None) -> Component:
    """A new name or description: the component's own, no page changes."""
    if name is not None:
        comp.name = _name(comp.run, name, exclude=comp.pk)
    if description is not None:
        comp.description = " ".join(str(description).split())[:300]
    comp.save(update_fields=["name", "description", "updated_at"])
    return comp


def delete(comp: Component, user) -> None:
    """Only a component no page uses: an instance is detached in the editor first (it stays as a block)."""
    if comp.key in uses(comp.run):
        raise ValidationError("Pages still use this component: detach its instances first")
    AuditLog.record(AuditLog.Kind.CONFIG, comp.run, actor=user, action="visual_component_deleted",
                    component=comp.key, name=comp.name)  # fmt: skip
    comp.delete()
