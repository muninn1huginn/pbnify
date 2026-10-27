"""The contract between Claude and the Visual Editor's document (visual_edit, schema_version 1): a plan of operations
on blocks by their ids, checked one by one against the document as the plan has made it so far, within the scope the
operator chose. Nothing here runs what the plan says: it is data, read through an allowlist.

    set_fields      {target, fields: {text, level, items, qa, href}}   a block's content, its type's fields only
    set_style       {target, breakpoint, property, value}               one style property ("" clears it)
    insert_block    {block: {type, …fields, children}, parent, after | before, ref}
    remove_block    {target}
    move_block      {target, parent, after | before}
    duplicate_block {target, ref}
    set_page        {title, description, summary}

Ids: a target is a block's id, or the `ref` ("new1", …) an earlier insert or duplicate of the same plan gave; new
blocks get their ids here, never from Claude. Positions: `parent` is a section's id (none: the page), `after` /
`before` a block of that list or "start" / "end".

Scope ({level, target}): "page" (everything), "section" (the section and its blocks; inserts and moves within it),
"block" (that block's content and style only). Outside it an operation is refused, never widened.

Components: an instance changes only as itself (its overrides), and only in what its component leaves open
(apps.visualeditor.components.PROPERTIES); its master is never changed from here, and no operation takes its mark.
"""

import copy
import hashlib
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from apps.aigen.validation import COLLAPSE, EDITOR_BLOCKS, IMAGE, MAX_BLOCKS, MAX_TEXT, RELS
from apps.builder import blockstyle
from apps.builder.icons import ICONS

from .. import components, document

SCHEMA_VERSION = 1
MAX_OPERATIONS = 40
MAX_ITEMS = 50
OPERATIONS = ("set_fields", "set_style", "insert_block", "remove_block", "move_block", "duplicate_block", "set_page")
LEVELS = ("block", "section", "page")
EDGES = ("start", "end")
REF = re.compile(r"\Anew\d{1,3}\Z")
HREF = re.compile(r"\A/[a-z0-9/._-]*\Z")  # inside the site, as aigen.validation.check_content wants
PAGE_FIELDS = {"title": 300, "description": 1000, "summary": 1000}
# a type's content fields (the Inspector's): what set_fields and insert_block may give it
FIELDS = {
    "heading": ("text", "level"),
    "paragraph": ("text",),
    "list": ("text", "items"),
    "faq": ("text", "qa", "collapse"),
    "callout": ("text",),
    "quote": ("text",),
    "cta": ("text", "href"),
    "image": ("alt", "caption"),  # never its asset: images are chosen by a person, from the library
    "button": ("text", "href", "variant"),
    "card": ("heading", "text", "href", "link_text"),
    "divider": ("line",),
    "table": ("text", "rows", "header"),
    "tabs": ("tabs",),
    "link": ("text", "href", "rel"),
    "icon": ("icon", "text", "size"),
    "navigation": ("text", "links"),
    "section": (),
}
FORMATTING = {"text": "html", "items": "items_html"}  # plain text set: the inline formatting it had goes

_FIELDS_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "level": {"type": "integer"},
        "items": {"type": "array", "items": {"type": "string"}},
        "qa": {"type": "array", "items": {"type": "object", "properties": {"q": {"type": "string"},
                                                                          "a": {"type": "string"}},
                                          "required": ["q", "a"], "additionalProperties": False}},
        "href": {"type": "string"},
        "alt": {"type": "string"},
        "caption": {"type": "string"},
        "heading": {"type": "string"},
        "link_text": {"type": "string"},
        "variant": {"type": "string", "enum": ["primary", "secondary"]},
        "line": {"type": "boolean"},
        "header": {"type": "boolean"},
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
        "collapse": {"type": "string", "enum": ["all", "one", "open"]},
        "rel": {"type": "string", "enum": list(RELS)},
        "icon": {"type": "string", "enum": sorted(ICONS)},
        "size": {"type": "string", "enum": ["sm", "md", "lg"]},
        "links": {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"},
                                                                             "href": {"type": "string"}},
                                             "required": ["text", "href"], "additionalProperties": False}},
        "tabs": {"type": "array", "items": {"type": "object", "properties": {"label": {"type": "string"},
                                                                            "text": {"type": "string"}},
                                            "required": ["label", "text"], "additionalProperties": False}},
    },
    "additionalProperties": False,
}  # fmt: skip
_BLOCK_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": [t for t in FIELDS if t != IMAGE]},
        **_FIELDS_SCHEMA["properties"],
        "children": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": [t for t in FIELDS if t not in (blockstyle.CONTAINER, IMAGE)]},
            **_FIELDS_SCHEMA["properties"]}, "required": ["type"], "additionalProperties": False}},
    },
    "required": ["type"],
    "additionalProperties": False,
}  # fmt: skip
# What Claude answers (structured output): every key of an operation but `op` is optional; check() says which one an
# operation needs.
SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "operations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": list(OPERATIONS)},
                    "target": {"type": "string"},
                    "fields": _FIELDS_SCHEMA,
                    "breakpoint": {"type": "string", "enum": list(blockstyle.STYLE_KEYS)},
                    "property": {"type": "string", "enum": list(blockstyle.PROPERTIES)},
                    "value": {"type": "string"},
                    "block": _BLOCK_SCHEMA,
                    "parent": {"type": "string"},
                    "after": {"type": "string"},
                    "before": {"type": "string"},
                    "ref": {"type": "string"},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "summary": {"type": "string"},
                },
                "required": ["op"],
                "additionalProperties": False,
            },
        },
        "warnings": {"type": "array", "items": {"type": "string"}},
        "clarification": {"type": "string"},
    },
    "required": ["summary", "operations", "warnings", "clarification"],
    "additionalProperties": False,
}


class Refused(Exception):
    """One operation that may not be applied: the whole plan is refused with it."""


@dataclass
class Checked:
    summary: str = ""
    operations: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    clarification: str = ""
    problems: list[str] = field(default_factory=list)
    document: dict | None = None  # the document with the plan in it, when nothing is refused
    notes: list[str] = field(default_factory=list)  # what applying it did that the reviewer should know


@dataclass
class Context:
    """What a plan is checked against: the scope, each component's open properties ({ref: [names] | None}), a seed
    for the new blocks' ids (the run and the attempt: the same plan gets the same ids)."""

    scope: dict
    properties: dict[str, list[str] | None]
    seed: str


class _Doc:
    """The document as the plan makes it: blocks by id, refs given so far, ids taken."""

    def __init__(self, doc: dict, ctx: Context):
        self.doc = copy.deepcopy(doc)
        self.ctx = ctx
        self.refs: dict[str, str] = {}
        self.taken = {b["id"] for b in blockstyle.walk(self.doc["blocks"])}
        self.notes: list[str] = []
        self.n = 0

    # where things are
    @property
    def blocks(self) -> list[dict]:
        return self.doc["blocks"]

    def resolve(self, name, what="target") -> str:
        if not isinstance(name, str) or not name:
            raise Refused(f"needs a {what}")
        bid = self.refs.get(name, name)
        if REF.match(name) and name not in self.refs:
            raise Refused(f"{name} is no block an earlier operation of this plan made")
        if self.find(bid) is None:
            raise Refused(f"no block {name} on the page (never make up an id)")
        return bid

    def find(self, bid: str) -> dict | None:
        return next((b for b in blockstyle.walk(self.blocks) if b.get("id") == bid), None)

    def parent_of(self, bid: str) -> dict | None:
        return next((s for s in self.blocks if any(c.get("id") == bid for c in s.get("children") or [])), None)

    def list_of(self, parent: str | None) -> list[dict]:
        if parent is None:
            return self.blocks
        section = self.find(parent)
        if section is None or section.get("type") != blockstyle.CONTAINER:
            raise Refused(f"{parent} is not a section")
        return section.setdefault("children", [])

    def new_id(self) -> str:
        while True:
            self.n += 1
            bid = "b" + hashlib.sha256(f"{self.ctx.seed}:{self.n}".encode()).hexdigest()[:9]
            if bid not in self.taken:
                self.taken.add(bid)
                return bid

    # what the scope and the components allow
    def within(self, bid: str) -> bool:
        level, target = self.ctx.scope["level"], self.ctx.scope.get("target")
        if level == "page":
            return True
        if level == "block":
            return bid == target
        parent = self.parent_of(bid)
        return bid == target or (parent is not None and parent["id"] == target)

    def may_change(self, bid: str) -> None:
        if not self.within(bid):
            raise Refused(f"{bid} is outside the part of the page asked about ({self._scope_name()})")

    def may_arrange_in(self, parent: str | None) -> None:
        """Inserting into or moving within this list: the page's (page scope) or the scope's section's."""
        level, target = self.ctx.scope["level"], self.ctx.scope.get("target")
        if level == "block" or (level == "section" and parent != target):
            raise Refused(f"blocks are added and moved only within the part of the page asked about "
                          f"({self._scope_name()})")  # fmt: skip
        if parent is not None:
            section = self.find(parent)
            if section is not None and "component" in section:
                self.may_override(section, "children")

    def _scope_name(self) -> str:
        level, target = self.ctx.scope["level"], self.ctx.scope.get("target")
        return "the page" if level == "page" else f"the {level} {target}"

    def may_override(self, block: dict, prop: str) -> None:
        """An instance changes only in what its component leaves open; a block of an instance's section (an instance
        of its own too: a component in a component) is that section's slot, "children"."""
        parent = self.parent_of(block["id"])
        for owner, what in ((block, prop), (parent, "children")):
            if owner is None or "component" not in owner:
                continue
            opened = self.ctx.properties.get(owner["component"]["ref"], None)
            if opened is not None and what not in opened:
                raise Refused(f"{what} of {owner['id']} is its component's own: the master is not changed from here")


def _question(x) -> bool:
    return isinstance(x, dict) and all(isinstance(x.get(k), str) and x[k].strip() for k in ("q", "a"))


def _fields(kind: str, fields, where: str) -> dict:
    """The fields given, checked by the block's type."""
    if not isinstance(fields, dict) or not fields:
        raise Refused(f"{where}: needs fields")
    allowed = FIELDS[kind]
    out = {}
    for key, value in fields.items():
        if key not in allowed:
            raise Refused(f"{where}: a {kind} has no {key} ({', '.join(allowed) or 'no fields'})")
        if key == "text":
            if not isinstance(value, str) or len(value) > MAX_TEXT:
                raise Refused(f"{where}: text is up to {MAX_TEXT} characters")
            value = " ".join(value.split()) if kind != "paragraph" else value.strip()
        elif key == "level" and value not in (2, 3, 4):
            raise Refused(f"{where}: a heading's level is 2, 3 or 4")
        elif key == "items" and not (isinstance(value, list) and 0 < len(value) <= MAX_ITEMS
                                     and all(isinstance(x, str) and x.strip() for x in value)):  # fmt: skip
            raise Refused(f"{where}: items are 1 to {MAX_ITEMS} texts")
        elif key == "qa" and not (isinstance(value, list) and 0 < len(value) <= MAX_ITEMS
                                  and all(_question(x) for x in value)):  # fmt: skip
            raise Refused(f"{where}: questions are 1 to {MAX_ITEMS} {{q, a}}")
        elif kind in EDITOR_BLOCKS and key in EDITOR_BLOCKS[kind] and not EDITOR_BLOCKS[kind][key](value):
            raise Refused(f"{where}: {key} of a {kind} is not valid")  # the AI Generator's own rule for it
        elif key == "href" and kind not in EDITOR_BLOCKS and not (isinstance(value, str) and HREF.match(value)):
            raise Refused(f"{where}: a call to action links to a page of this site (/…)")
        elif key == "collapse" and value not in (*COLLAPSE, "open"):
            raise Refused(f"{where}: an FAQ is {', '.join(COLLAPSE)} or open")
        out[key] = value
    return out


def _put(block: dict, fields: dict) -> None:
    """The fields on the block; an FAQ made open again has no collapse (as Claude writes one)."""
    for key, value in fields.items():
        if key == "collapse" and value == "open":
            block.pop("collapse", None)
        else:
            block[key] = [{"q": x["q"], "a": x["a"]} for x in value] if key == "qa" else value


def _set_fields(d: _Doc, op: dict) -> None:
    bid = d.resolve(op.get("target"))
    d.may_change(bid)
    block = d.find(bid)
    fields = _fields(block["type"], op.get("fields"), bid)
    for key in fields:
        d.may_override(block, components.prop_of(key))
    for key in fields:
        if FORMATTING.get(key) in block:
            del block[FORMATTING[key]]
            d.notes.append(f"{bid}: its bold text and links are plain now (the text was rewritten)")
        if key == "qa" and any("a_html" in x for x in block.get("qa") or []):
            d.notes.append(f"{bid}: its answers' bold text and links are plain now")
    _put(block, fields)


def _set_style(d: _Doc, op: dict) -> None:
    bid = d.resolve(op.get("target"))
    d.may_change(bid)
    block = d.find(bid)
    bp, prop, value = op.get("breakpoint"), op.get("property"), op.get("value")
    if bp not in blockstyle.STYLE_KEYS:
        raise Refused(f"{bid}: a breakpoint of {', '.join(blockstyle.KEYS)} or the {blockstyle.HOVER} state")
    if prop not in blockstyle.PROPERTIES:
        raise Refused(f"{bid}: no style property {prop!r}")
    if prop in blockstyle.LAYOUT and block["type"] != blockstyle.CONTAINER:
        raise Refused(f"{bid}: {prop} is a section's only")
    d.may_override(block, "style")
    if prop == "hidden" and value in ("true", "false"):
        value = value == "true"
    style = {k: dict(v) for k, v in (block.get("style") or {}).items()}
    clear = value in ("", None) or (prop == "hidden" and value is False)
    if clear:
        style.get(bp, {}).pop(prop, None)
    else:
        style.setdefault(bp, {})[prop] = value
    style = {k: v for k, v in style.items() if v}
    problems = blockstyle.check(style, layout=block["type"] == blockstyle.CONTAINER)
    if problems:
        raise Refused(f"{bid}: {'; '.join(problems)}")
    if style:
        block["style"] = style
    else:
        block.pop("style", None)


def _place(d: _Doc, op: dict) -> tuple[list[dict], int, str | None]:
    """Where an insert or a move puts its block: (the list, the index, the parent section's id)."""
    parent = op.get("parent") or None
    if parent is not None:
        parent = d.resolve(parent, "parent")
    d.may_arrange_in(parent)
    items = d.list_of(parent)
    after, before = op.get("after"), op.get("before")
    if bool(after) == bool(before):
        raise Refused("says where: after or before (a block of that list, or start / end)")
    anchor = after or before
    if anchor in EDGES:
        return items, 0 if anchor == "start" else len(items), parent
    bid = d.resolve(anchor, "position")
    at = next((i for i, b in enumerate(items) if b.get("id") == bid), None)
    if at is None:
        raise Refused(f"{anchor} is not in {'the section ' + parent if parent else 'the page'}")
    return items, at + 1 if after else at, parent


def _new_block(d: _Doc, spec, *, nested: bool) -> dict:
    if not isinstance(spec, dict) or spec.get("type") not in FIELDS:
        raise Refused("a new block of a known type")
    if spec["type"] == IMAGE:
        raise Refused("images are chosen from the site's library by a person, not added by the AI")
    kind = spec["type"]
    if kind == blockstyle.CONTAINER and nested:
        raise Refused("a section inside a section (one level of sections)")
    given = {k: v for k, v in spec.items() if k not in ("type", "children")}
    base = {k: v for k, v in document.NEW_BLOCK[kind].items() if k not in ("children",)}
    block = {**copy.deepcopy(base), "id": d.new_id()}
    _put(block, _fields(kind, given, f"a new {kind}") if given else {})
    if kind == blockstyle.CONTAINER:
        block["children"] = [_new_block(d, c, nested=True) for c in spec.get("children") or []]
    elif spec.get("children"):
        raise Refused(f"a {kind} holds no blocks")
    return block


def _remember(d: _Doc, op: dict, bid: str) -> None:
    ref = op.get("ref")
    if ref is None:
        return
    if not (isinstance(ref, str) and REF.match(ref)) or ref in d.refs:
        raise Refused(f"ref {ref!r}: new1, new2, … once each")
    d.refs[ref] = bid


def _insert(d: _Doc, op: dict) -> None:
    items, at, parent = _place(d, op)
    block = _new_block(d, op.get("block"), nested=parent is not None)
    items.insert(at, block)
    _remember(d, op, block["id"])


def _remove(d: _Doc, op: dict) -> None:
    bid = d.resolve(op.get("target"))
    parent = d.parent_of(bid)
    d.may_arrange_in(parent["id"] if parent else None)
    items = d.list_of(parent["id"] if parent else None)
    if parent is None and len(items) == 1:
        raise Refused("the page keeps at least one block")
    items[:] = [b for b in items if b.get("id") != bid]


def _move(d: _Doc, op: dict) -> None:
    bid = d.resolve(op.get("target"))
    block, parent = d.find(bid), d.parent_of(bid)
    d.may_arrange_in(parent["id"] if parent else None)
    source = d.list_of(parent["id"] if parent else None)
    index = source.index(block)
    source.pop(index)
    try:
        items, at, into = _place(d, op)
    except Refused:
        source.insert(index, block)
        raise
    if into is not None and block["type"] == blockstyle.CONTAINER:
        source.insert(index, block)
        raise Refused(f"{bid}: a section goes into no section")
    items.insert(at, block)


def _duplicate(d: _Doc, op: dict) -> None:
    bid = d.resolve(op.get("target"))
    parent = d.parent_of(bid)
    d.may_arrange_in(parent["id"] if parent else None)
    items = d.list_of(parent["id"] if parent else None)
    original = d.find(bid)
    copy_ = {**copy.deepcopy(original), "id": d.new_id()}  # an instance's copy: another instance of it
    if copy_.get("children"):
        copy_["children"] = [{**c, "id": d.new_id()} for c in copy_["children"]]
    items.insert(items.index(original) + 1, copy_)
    _remember(d, op, copy_["id"])


def _set_page(d: _Doc, op: dict) -> None:
    if d.ctx.scope["level"] != "page":
        raise Refused("the page's title, description and summary are changed only when the page is asked about")
    given = {k: op[k] for k in PAGE_FIELDS if op.get(k) is not None}
    if not given:
        raise Refused("set_page: title, description or summary")
    for key, value in given.items():
        if not isinstance(value, str) or len(value) > PAGE_FIELDS[key] or (key == "title" and not value.strip()):
            raise Refused(f"set_page: {key} is a text of up to {PAGE_FIELDS[key]} characters")
        d.doc[key] = " ".join(value.split())


APPLY = {"set_fields": _set_fields, "set_style": _set_style, "insert_block": _insert, "remove_block": _remove,
         "move_block": _move, "duplicate_block": _duplicate, "set_page": _set_page}  # fmt: skip


def check(answer, doc: dict, ctx: Context) -> Checked:
    """The plan if every operation may be applied, in order, to the document within the scope (then `document` is
    the result); else the problems, nothing applied."""
    if not isinstance(answer, dict):
        return Checked(problems=["The answer is not a plan"])
    out = Checked(summary=str(answer.get("summary") or "")[:500],
                  warnings=[str(w)[:300] for w in answer.get("warnings") or []][:10],
                  clarification=str(answer.get("clarification") or "")[:1000])  # fmt: skip
    ops = answer.get("operations")
    if not isinstance(ops, list):
        out.problems.append("operations: a list")
        return out
    if len(ops) > MAX_OPERATIONS:
        out.problems.append(f"At most {MAX_OPERATIONS} operations")
        return out
    d = _Doc(doc, ctx)
    for i, op in enumerate(ops, 1):
        if not isinstance(op, dict) or op.get("op") not in APPLY:
            out.problems.append(f"Operation {i}: unknown operation {op.get('op') if isinstance(op, dict) else op!r}")
            continue
        try:
            APPLY[op["op"]](d, op)
        except Refused as exc:
            out.problems.append(f"Operation {i} ({op['op']}): {exc}")
    if not out.problems and len(list(blockstyle.walk(d.blocks))) > MAX_BLOCKS:
        out.problems.append(f"At most {MAX_BLOCKS} blocks on a page")
    if not out.problems:
        out.operations, out.document, out.notes = list(ops), d.doc, d.notes
    return out


# --- what changed, for the reviewer ----------------------------------------------------------------------------
def _short(value) -> str | None:
    if value is None:
        return None
    text = value if isinstance(value, str) else ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    return text if len(text) <= 200 else text[:197] + "…"


def _places(blocks: list[dict]) -> dict[str, tuple[str | None, int]]:
    out = {}
    for i, b in enumerate(blocks):
        out[b["id"]] = (None, i)
        for j, c in enumerate(b.get("children") or []):
            out[c["id"]] = (b["id"], j)
    return out


def diff(before: dict, after: dict) -> list[dict]:
    """[{kind: page|added|removed|moved|field|style, block, type, key, before, after}] between two documents."""
    out = [{"kind": "page", "block": None, "type": None, "key": k, "before": _short(before.get(k)),
            "after": _short(after.get(k))} for k in PAGE_FIELDS if before.get(k) != after.get(k)]  # fmt: skip
    old = {b["id"]: b for b in blockstyle.walk(before["blocks"])}
    new = {b["id"]: b for b in blockstyle.walk(after["blocks"])}
    moved = _moved(before["blocks"], after["blocks"])
    for bid, b in new.items():
        if bid not in old:
            out.append({"kind": "added", "block": bid, "type": b["type"], "key": None, "before": None,
                        "after": _short(b.get("text")) or b["type"]})  # fmt: skip
            continue
        a = old[bid]
        if bid in moved:
            out.append({"kind": "moved", "block": bid, "type": b["type"], "key": None, "before": None, "after": None})
        for key in sorted((set(a) | set(b)) - {"id", "type", "style", "children", "component"}):
            if a.get(key) != b.get(key):
                out.append({"kind": "field", "block": bid, "type": b["type"], "key": key,
                            "before": _short(a.get(key)), "after": _short(b.get(key))})  # fmt: skip
        sa, sb = a.get("style") or {}, b.get("style") or {}
        for bp in blockstyle.STYLE_KEYS:
            for prop in sorted(set(sa.get(bp) or {}) | set(sb.get(bp) or {})):
                x, y = (sa.get(bp) or {}).get(prop), (sb.get(bp) or {}).get(prop)
                if x != y:
                    out.append({"kind": "style", "block": bid, "type": b["type"], "key": f"{bp}.{prop}",
                                "before": _short(x), "after": _short(y)})  # fmt: skip
    for bid, a in old.items():
        if bid not in new:
            out.append({"kind": "removed", "block": bid, "type": a["type"], "key": None,
                        "before": _short(a.get("text")) or a["type"], "after": None})  # fmt: skip
    return out


def _sequence(places: dict, common: set[str], parent: str | None) -> list[str]:
    """The blocks both documents have, of one list, in this document's order."""
    return [b for b, (p, _) in sorted(places.items(), key=lambda x: x[1][1]) if b in common and p == parent]


def _moved(before: list[dict], after: list[dict]) -> set[str]:
    """The blocks that changed place: into another list, or out of the longest order the blocks of a list kept (an
    insert or a removal next to a block does not move it; a block moved first moves only itself)."""
    was, now = _places(before), _places(after)
    common = set(was) & set(now)
    out = {bid for bid in common if was[bid][0] != now[bid][0]}
    for parent in {was[b][0] for b in common} | {None}:
        a, b = _sequence(was, common, parent), _sequence(now, common, parent)
        kept = {a[m.a + k] for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
                for k in range(m.size)}  # fmt: skip
        out |= set(a) - kept
    return out
