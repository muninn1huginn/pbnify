"""The contract between Claude and the page (schema_version 1): a plan of operations, checked against the page
before anything is applied. Nothing here runs what the plan says: it is data, read through an allowlist.

The page is seen as its fields (title, description, summary on AI pages) and its text as blocks b0…bN: the
top-level blocks of its body (apps.cms.html.blocks_of), the same ones a save keeps or replaces one by one, so an edit
of one block leaves every other block of the page byte for byte as it was.

    page_of(document, fields)      the page as Claude is shown it
    check(answer, page, clean)     the operations if they may be applied, else the problems (nothing applied)
    apply(page, operations)        the page's document with the operations in it
    diff(page, operations)         what changed, for the reviewer
"""

import re
from dataclasses import dataclass, field

from apps.builder.sanitize import Policy, clean, text_of
from apps.cms.html import blocks_of

SCHEMA_VERSION = 1
MAX_OPERATIONS = 40
MAX_BLOCK_HTML = 20_000
MAX_TITLE, MAX_DESCRIPTION, MAX_SUMMARY = 300, 1000, 1000
FIELD_OPS = {"set_title": ("title", MAX_TITLE), "set_description": ("description", MAX_DESCRIPTION),
             "set_summary": ("summary", MAX_SUMMARY)}  # fmt: skip
BLOCK_OPS = ("replace_block", "insert_block", "delete_block", "move_block")
OPERATIONS = (*FIELD_OPS, *BLOCK_OPS)
BLOCK_ID = re.compile(r"b(\d+)\Z")
EDGES = ("start", "end")  # an insert or a move may go before the first block or after the last

# What Claude answers (structured output): every key of an operation is optional but `op`, the check says which
# one an operation needs.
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
                    "block": {"type": "string"},
                    "html": {"type": "string"},
                    "value": {"type": "string"},
                    "after": {"type": "string"},
                    "before": {"type": "string"},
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


@dataclass
class Page:
    title: str
    description: str
    blocks: list[str]
    summary: str | None = None  # None: the page has no summary field
    body: str = ""

    def shown(self) -> dict:
        """What Claude is given: the fields, and the blocks by their ids."""
        out = {"title": self.title, "description": self.description}
        if self.summary is not None:
            out["summary"] = self.summary
        out["blocks"] = [{"id": f"b{i}", "html": b} for i, b in enumerate(self.blocks)]
        return out


def page_of(document: dict, fields: tuple[str, ...] = ()) -> Page:
    body = document.get("body") or ""
    return Page(title=document.get("title") or "", description=document.get("description") or "",
                blocks=blocks_of(body), summary=(document.get("summary") or "") if "summary" in fields else None,
                body=body)  # fmt: skip


@dataclass
class Checked:
    operations: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    summary: str = ""
    warnings: list[str] = field(default_factory=list)
    clarification: str = ""


def _text(value, limit: int) -> str | None:
    return " ".join(value.split())[:limit] if isinstance(value, str) else None


def check(answer, page: Page, policy: Policy) -> Checked:
    """The plan's operations, each read through the allowlist, with its HTML made safe by the page's own policy.
    Any problem refuses the whole plan: a partial one is never applied."""
    out = Checked()
    if not isinstance(answer, dict) or not isinstance(answer.get("operations"), list):
        out.problems.append("The answer is not a plan: {summary, operations, warnings, clarification}")
        return out
    out.summary = _text(answer.get("summary") or "", 300) or ""
    out.warnings = [w for w in (_text(x, 300) for x in answer.get("warnings") or []) if w][:10]
    out.clarification = _text(answer.get("clarification") or "", 1000) or ""
    ops = answer["operations"]
    if len(ops) > MAX_OPERATIONS:
        out.problems.append(f"At most {MAX_OPERATIONS} operations in a plan, not {len(ops)}")
        return out
    n = len(page.blocks)
    deleted: set[str] = set()
    replaced: set[str] = set()

    def block(op: dict, key: str, i: int) -> str | None:
        ref = op.get(key)
        m = BLOCK_ID.match(ref) if isinstance(ref, str) else None
        if m is None or int(m.group(1)) >= n:
            out.problems.append(f"operation {i}: {key} {ref!r} is not a block of the page (b0…b{n - 1})")
            return None
        if ref in deleted:
            out.problems.append(f"operation {i}: {ref} was deleted by an earlier operation")
            return None
        return ref

    def anchor(op: dict, i: int, moving: str | None = None) -> dict | None:
        sides = [k for k in ("after", "before") if op.get(k)]
        if len(sides) != 1:
            out.problems.append(f"operation {i}: give exactly one of after / before")
            return None
        side, ref = sides[0], op[sides[0]]
        if ref in EDGES:
            return {side: ref}
        ref = block(op, side, i)
        if ref is not None and ref == moving:
            out.problems.append(f"operation {i}: a block cannot move next to itself")
            return None
        return {side: ref} if ref is not None else None

    def markup(op: dict, i: int) -> str | None:
        raw = op.get("html")
        if not isinstance(raw, str) or not raw.strip():
            out.problems.append(f"operation {i}: html is empty")
            return None
        if len(raw) > MAX_BLOCK_HTML:
            out.problems.append(f"operation {i}: html longer than {MAX_BLOCK_HTML} characters")
            return None
        safe = clean(raw, policy).strip()
        if not safe or (not text_of(safe) and "<img" not in safe):
            out.problems.append(f"operation {i}: nothing of the html is allowed on this page (scripts, styles, "
                                "embeds and forms are not)")  # fmt: skip
            return None
        if len(blocks_of(safe)) != 1:
            out.problems.append(f"operation {i}: html is {len(blocks_of(safe))} blocks: one operation, one block")
            return None
        return safe

    for i, op in enumerate(ops):
        if not isinstance(op, dict) or op.get("op") not in OPERATIONS:
            out.problems.append(f"operation {i}: {op.get('op') if isinstance(op, dict) else op!r} is not an operation "
                                f"this editor knows ({', '.join(OPERATIONS)})")  # fmt: skip
            continue
        kind = op["op"]
        if kind in FIELD_OPS:
            name, limit = FIELD_OPS[kind]
            if name == "summary" and page.summary is None:
                out.problems.append(f"operation {i}: this page has no summary")
                continue
            value = _text(op.get("value"), 100_000)
            if value is None or (name == "title" and not value):
                out.problems.append(f"operation {i}: {kind} needs a value")
                continue
            if len(value) > limit:
                out.problems.append(f"operation {i}: the {name} is longer than {limit} characters")
                continue
            out.operations.append({"op": kind, "value": value})
        elif kind == "replace_block":
            ref, html = block(op, "block", i), markup(op, i)
            if ref in replaced:
                out.problems.append(f"operation {i}: {ref} is replaced twice")
            elif ref and html:
                replaced.add(ref)
                out.operations.append({"op": kind, "block": ref, "html": html})
        elif kind == "insert_block":
            where, html = anchor(op, i), markup(op, i)
            if where and html:
                out.operations.append({"op": kind, "html": html, **where})
        elif kind == "delete_block":
            if ref := block(op, "block", i):
                deleted.add(ref)
                out.operations.append({"op": kind, "block": ref})
        elif kind == "move_block":
            ref = block(op, "block", i)
            where = anchor(op, i, moving=ref) if ref else None
            if ref and where:
                out.operations.append({"op": kind, "block": ref, **where})
    if out.problems:
        out.operations = []
    return out


def _arrange(page: Page, operations: list[dict]) -> list[tuple[str, str]]:
    """The body's blocks after the operations, as (id, html); an inserted block's id is "+k"."""
    items = [(f"b{i}", b) for i, b in enumerate(page.blocks)]
    added = 0

    def place(item, op):
        if op.get("before") == "start":
            items.insert(0, item)
        elif op.get("after") == "end":
            items.append(item)
        elif op.get("after"):
            items.insert(next(k for k, (bid, _) in enumerate(items) if bid == op["after"]) + 1, item)
        else:
            items.insert(next(k for k, (bid, _) in enumerate(items) if bid == op["before"]), item)

    for op in operations:
        kind = op["op"]
        if kind == "replace_block":
            items = [(bid, op["html"] if bid == op["block"] else html) for bid, html in items]
        elif kind == "delete_block":
            items = [(bid, html) for bid, html in items if bid != op["block"]]
        elif kind == "insert_block":
            added += 1
            place((f"+{added}", op["html"]), op)
        elif kind == "move_block":
            moving = next(item for item in items if item[0] == op["block"])
            items.remove(moving)
            place(moving, op)
    return items


def apply(page: Page, operations: list[dict]) -> dict:
    """The page's document with the operations in it (the body untouched when no block changes)."""
    doc = {"title": page.title, "description": page.description, "body": page.body}
    if page.summary is not None:
        doc["summary"] = page.summary
    for op in operations:
        if op["op"] in FIELD_OPS:
            doc[FIELD_OPS[op["op"]][0]] = op["value"]
    if any(op["op"] in BLOCK_OPS for op in operations):
        doc["body"] = "\n".join(html for _, html in _arrange(page, operations))
    return doc


def diff(page: Page, operations: list[dict]) -> list[dict]:
    """What changed, in the page's order: fields first, then each block that changed, came, went or moved."""
    rows = []
    for op in operations:
        if op["op"] in FIELD_OPS:
            name = FIELD_OPS[op["op"]][0]
            before = getattr(page, name) or ""
            if before != op["value"]:
                rows.append({"kind": "field", "id": name, "status": "changed", "before": before, "after": op["value"]})
    if not any(op["op"] in BLOCK_OPS for op in operations):
        return rows
    after = _arrange(page, operations)
    kept = [bid for bid, _ in after if not bid.startswith("+")]
    original_order = [f"b{i}" for i in range(len(page.blocks)) if f"b{i}" in kept]
    moved = {op["block"] for op in operations if op["op"] == "move_block"} if kept != original_order else set()
    for bid, html in after:
        if bid.startswith("+"):
            rows.append({"kind": "block", "id": bid, "status": "added", "before": "", "after": html})
            continue
        before = page.blocks[int(bid[1:])]
        status = [s for s, on in (("changed", html != before), ("moved", bid in moved)) if on]
        if status:
            rows.append({"kind": "block", "id": bid, "status": "+".join(status), "before": before, "after": html})
    for op in operations:
        if op["op"] == "delete_block":
            rows.append({"kind": "block", "id": op["block"], "status": "removed",
                         "before": page.blocks[int(op["block"][1:])], "after": ""})  # fmt: skip
    return rows
