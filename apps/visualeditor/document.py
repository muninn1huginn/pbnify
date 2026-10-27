"""The Visual Editor's document (schema_version 1) of an AI page, and back.

The authoritative format stays the AI Generator's page content (aigen.PageRevision.content): typed blocks the site
builder renders. The editor adds two keys a block may carry, both kept in the revision and checked like the rest:

    id      a stable id ("b" + 6–12 letters/digits): what the canvas selects and a style is attached to
    name    the block's own name in the Navigator (optional, up to 60 characters; never on the page)
    style   the block's own CSS per breakpoint (apps.builder.blockstyle): base, tablet, mobile_l, mobile_p
    component  {ref, version}: the block is an instance of the site's reusable component (apps.visualeditor.models)

A block that has no id yet gets one derived from the revision it was read from, so the same page opens with the same
ids until it is saved, and keeps them afterwards. Everything else of the content (slug, claims, media, …) passes
through untouched: the editor never drops what it does not show.
"""

from django.core.exceptions import ValidationError

from apps.aigen.validation import (
    BLOCK_TYPES,
    COLLAPSE,
    EDITOR_BLOCKS,
    IMAGE,
    MAX_BLOCKS,
    MAX_TEXT,
    editor_block_problems,
)
from apps.builder import blockstyle
from apps.builder.blockstyle import with_ids
from apps.builder.sanitize import INLINE, clean

SCHEMA_VERSION = 1
# How a document of an older schema becomes the next one: {version: its migration (doc → doc of version + 1)}. A
# document an editor kept (this browser's unsaved copy, a tab open over a deploy) is migrated on save, so a change of
# the schema loses nobody's work. None yet: version 1 is the first.
MIGRATIONS: dict = {}


def upgrade(doc: dict) -> dict:
    """The document in the current schema: each migration from its version on, in order."""
    version = doc.get("schema_version") if isinstance(doc, dict) else None
    if not isinstance(version, int) or isinstance(version, bool) or not 1 <= version <= SCHEMA_VERSION:
        raise ValidationError(f"A document of schema_version 1 to {SCHEMA_VERSION}")
    while version < SCHEMA_VERSION:
        if version not in MIGRATIONS:
            raise ValidationError(f"No way from schema_version {version} to {version + 1}: reload the page")
        doc = {**MIGRATIONS[version](doc), "schema_version": version + 1}
        version += 1
    return doc


# What a block may carry besides id and style. Not a contract that every block has every key: only Claude's answer
# schema asks for all of them (aigen.validation.PAGE_SCHEMA); the renderer reads each type's own and the Content
# editor saves only those (cms.blocks.from_html). Stored pages have both forms, so both are accepted, values checked
# by type; new blocks get their type's fields only. Anything else is refused.
FIELDS = {"text": str, "level": int, "items": list, "qa": list, "href": str, "html": str, "items_html": list,
          "ordered": bool, "collapse": str}  # fmt: skip
TYPES = (*BLOCK_TYPES, *EDITOR_BLOCKS)  # and the editor's own (aigen.validation.EDITOR_BLOCKS: their fields there)
CONTAINER = blockstyle.CONTAINER  # "section": blocks inside, laid out in columns; one level deep


NEW_BLOCK = {  # what "Add" inserts: each type with only its own fields, as the Content editor writes blocks
    "heading": {"type": "heading", "level": 2, "text": "New heading"},
    "paragraph": {"type": "paragraph", "text": "New paragraph."},
    "list": {"type": "list", "text": "", "items": ["First item", "Second item"]},
    "faq": {"type": "faq", "text": "", "qa": [{"q": "Question?", "a": "Answer."}]},
    "callout": {"type": "callout", "text": "Something to notice."},
    "quote": {"type": "quote", "text": "A quotation."},
    "cta": {"type": "cta", "text": "Learn more", "href": "/"},
    "image": {"type": "image", "asset": 0, "alt": "", "caption": ""},  # its asset: chosen in Assets
    "button": {"type": "button", "text": "Get in touch", "href": "/", "variant": "primary"},
    "card": {"type": "card", "heading": "A card", "text": "What it is about.", "href": "", "link_text": ""},
    "divider": {"type": "divider", "line": True},
    "table": {"type": "table", "text": "", "header": True, "rows": [["Column", "Column"], ["Text", "Text"]]},
    "tabs": {
        "type": "tabs",
        "tabs": [
            {"label": "First", "text": "What the first tab says."},
            {"label": "Second", "text": "What the second tab says."},
        ],
    },
    "link": {"type": "link", "text": "A link", "href": "/", "rel": ""},
    "icon": {"type": "icon", "icon": "check", "text": "What it stands for", "size": "md"},
    "navigation": {"type": "navigation", "text": "", "links": [{"text": "Home", "href": "/"}]},
    "section": {"type": "section", "children": [], "style": {"base": {"columns": "2", "gap": "24px"}}},
}
LABELS = {"heading": "Heading", "paragraph": "Paragraph", "list": "List", "faq": "FAQ", "callout": "Callout",
          "quote": "Quote", "cta": "Call to action", "image": "Image", "button": "Button", "card": "Card",
          "divider": "Divider / space", "table": "Table", "tabs": "Tabs", "link": "Link", "icon": "Icon",
          "navigation": "Navigation (links)", "section": "Section (columns)"}  # fmt: skip

# Ready sections for Add (each a section with its blocks, its style a starting point): words to replace, links to
# the home page to point somewhere, never an image (chosen from the library by a person). The page's header and
# footer are the site's template's, not a page's blocks: not here.
_CENTER = {"base": {"text_align": "center", "padding_top": "48px", "padding_bottom": "48px"}}
PRESETS = {
    "hero": ("Hero", {"type": "section", "name": "Hero", "style": {"base": {
        "columns": "1", "padding_top": "72px", "padding_bottom": "72px", "text_align": "center",
        "background_gradient": "linear-gradient(135deg, #ffffff, var(--accent))"}}, "children": [
        {"type": "heading", "level": 2, "text": "What this site helps with"},
        {"type": "paragraph", "text": "One or two sentences on why a visitor is in the right place."},
        {"type": "button", "text": "Get started", "href": "/", "variant": "primary"}]}),
    "features": ("Features (3 columns)", {"type": "section", "name": "Features", "style": {
        "base": {"columns": "3", "gap": "24px"}, "tablet": {"columns": "1"}}, "children": [
        {"type": "card", "heading": f"Feature {n}", "text": "What it is and why it matters.", "href": "",
         "link_text": ""} for n in (1, 2, 3)]}),
    "pricing": ("Pricing (3 plans)", {"type": "section", "name": "Pricing", "style": {
        "base": {"columns": "3", "gap": "24px", "align_items": "stretch"}, "tablet": {"columns": "1"}}, "children": [
        {"type": "card", "heading": f"{plan} · {price}", "text": "What the plan includes.", "href": "/",
         "link_text": "Choose"} for plan, price in (("Basic", "$9"), ("Standard", "$19"), ("Premium", "$39"))]}),
    "faq": ("Questions and answers", {"type": "section", "name": "FAQ", "style": {"base": {"columns": "1"}},
        "children": [{"type": "faq", "text": "Questions", "collapse": "all",
                      "qa": [{"q": "A question visitors ask?", "a": "Its short answer."},
                             {"q": "Another question?", "a": "Its answer."}]}]}),
    "cta": ("Closing band with a button", {"type": "section", "name": "Call to action", "style": {"base": {
        **_CENTER["base"], "columns": "1", "background_color": "var(--primary)", "color": "#ffffff",
        "border_radius": "12px"}}, "children": [
        {"type": "heading", "level": 2, "text": "Ready to start?"},
        {"type": "button", "text": "Get in touch", "href": "/", "variant": "secondary"}]}),
    "text_image": ("Text beside text (2 columns)", {"type": "section", "name": "Two columns", "style": {
        "base": {"columns": "2", "gap": "32px", "align_items": "center"}, "mobile_l": {"columns": "1"}},
        "children": [{"type": "heading", "level": 2, "text": "A heading"},
                     {"type": "paragraph", "text": "A paragraph beside it."}]}),
}  # fmt: skip


def of_content(content: dict, revision: int | None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "title": content.get("title", ""),
        "description": content.get("meta_description", ""),
        "summary": content.get("summary", ""),
        "blocks": with_ids(content.get("blocks") or [], revision),
    }


def _section(b: dict, where: str, depth: int) -> tuple[dict, list[str]]:
    problems = []
    if depth:
        return {}, [f"{where}: a section inside a section (one level of sections)"]
    if set(b) - {"type", "id", "style", "children", "component", "name"}:
        problems.append(f"{where}: a section has only its children, id, name, style and component")
    children = b.get("children")
    if not isinstance(children, list):
        return {}, [f"{where}: a section's children are a list of blocks"]
    out = {"type": CONTAINER, "children": []}
    for j, c in enumerate(children):
        child, found = _block(c, j, depth=1, where=f"{where}, child {j + 1}")
        out["children"].append(child)
        problems += found
        if "component" in b and "component" in child:
            problems.append(f"{where}, child {j + 1}: a component's section holds no other component")
    if "id" in b:
        out["id"] = b["id"]
    problems += _name(b, out, where)
    if "component" in b:
        out["component"] = b["component"]
        problems += [f"{where}: {p}" for p in blockstyle.check_instance(b["component"])]
    if b.get("style"):
        out["style"] = _style(b["style"])
        problems += [f"{where}: {p}" for p in blockstyle.check(out["style"], layout=True)]
        if not out["style"]:
            out.pop("style")
    return out, problems


def _name(b: dict, out: dict, where: str) -> list[str]:
    """The block's Navigator name onto `out`, checked; an empty one is no name."""
    if "name" not in b or b["name"] in ("", None):
        return []
    out["name"] = b["name"]
    return [f"{where}: {p}" for p in blockstyle.check_name(b["name"])]


def _style(style):
    return {bp: dict(props) for bp, props in style.items() if props} if isinstance(style, dict) else style


def _block(b, i: int, *, depth: int = 0, where: str = "") -> tuple[dict, list[str]]:
    where = where or f"block {i + 1}"
    if isinstance(b, dict) and b.get("type") == CONTAINER:
        return _section(b, where, depth)
    if not isinstance(b, dict) or b.get("type") not in TYPES:
        return {}, [f"{where}: a block of a known type ({', '.join(TYPES)})"]
    if b["type"] in EDITOR_BLOCKS:  # the editor's own: its fields, checked by the AI Generator's own rules
        return _editor_block(b, where)
    kind, problems = b["type"], []
    allowed = FIELDS
    out = {"type": kind}
    for key, value in b.items():
        if key in ("type", "id", "style", "component", "name"):
            continue
        if key not in allowed:
            problems.append(f"{where}: {kind} has no {key}")
        elif not isinstance(value, allowed[key]) or (allowed[key] is int and isinstance(value, bool)):
            problems.append(f"{where}: {key} is a {allowed[key].__name__}")
        else:
            out[key] = value
    if isinstance(out.get("text"), str) and len(out["text"]) > MAX_TEXT:
        problems.append(f"{where}: text longer than {MAX_TEXT}")
    for key in ("html",):
        if isinstance(out.get(key), str) and out[key]:
            out[key] = clean(out[key], INLINE)
    if kind == "list":
        items = out.get("items") or []
        if not all(isinstance(x, str) for x in items):
            problems.append(f"{where}: list items are text")
        if "items_html" in out:
            out["items_html"] = [clean(x, INLINE) if isinstance(x, str) else "" for x in out["items_html"]]
    if kind == "faq":
        qa = out.get("qa") or []

        def ok(x):
            return (
                isinstance(x, dict) and set(x) <= {"q", "a", "a_html"} and all(isinstance(v, str) for v in x.values())
            )

        if not all(ok(x) for x in qa):
            problems.append(f"{where}: FAQ items are {{q, a}}")
    if "collapse" in out and (kind != "faq" or out["collapse"] not in COLLAPSE):
        problems.append(f"{where}: collapse is an FAQ's: {' or '.join(COLLAPSE)} (absent: always open)")
    if "id" in b:
        out["id"] = b["id"]
    problems += _name(b, out, where)
    if "component" in b:
        out["component"] = b["component"]
        problems += [f"{where}: {p}" for p in blockstyle.check_instance(b["component"])]
    if b.get("style"):
        out["style"] = _style(b["style"])
        problems += [f"{where}: {p}" for p in blockstyle.check(out["style"])]
        if not out["style"]:
            out.pop("style")
    return out, problems


def _editor_block(b: dict, where: str) -> tuple[dict, list[str]]:
    out = {k: v for k, v in b.items() if k not in ("style", "name")}
    problems = [f"{where}: {p}" for p in editor_block_problems(out)] + _name(b, out, where)
    if b["type"] == IMAGE and not problems and out.get("asset", 0) <= 0:
        problems.append(f"{where}: an image is one of the site's library: choose it in Assets")
    if "component" in b:
        problems += [f"{where}: {p}" for p in blockstyle.check_instance(b["component"])]
    if b.get("style"):
        out["style"] = _style(b["style"])
        problems += [f"{where}: {p}" for p in blockstyle.check(out["style"])]
        if not out["style"]:
            out.pop("style")
    return out, problems


def checked_blocks(blocks) -> list[dict]:
    """The editor's blocks, each read through its type's fields (inline HTML cleaned); ValidationError otherwise."""
    if not isinstance(blocks, list) or not blocks:
        raise ValidationError("A page has at least one block")
    out, problems = [], []
    for i, b in enumerate(blocks):
        block, found = _block(b, i)
        out.append(block)
        problems += found
    every = list(blockstyle.walk(out))
    if len(every) > MAX_BLOCKS:
        raise ValidationError(f"At most {MAX_BLOCKS} blocks on a page, sections and their blocks counted")
    ids = [b.get("id") for b in every]
    if any(not (isinstance(x, str) and blockstyle.ID.match(x)) for x in ids):
        problems.append("Every block has an id (b followed by 6 to 12 letters or digits)")
    elif len(set(ids)) != len(ids):
        problems.append("Two blocks have the same id")
    if problems:
        raise ValidationError(problems)
    return out


def content_of(current: dict, doc: dict) -> dict:
    """The page's content with the editor's document in it; whatever the editor does not show passes through."""
    doc = upgrade(doc)
    fields = {k: " ".join(str(doc.get(k) or "").split()) for k in ("title", "description", "summary")}
    if not fields["title"]:
        raise ValidationError("The page has a title")
    return {**current, "title": fields["title"], "meta_description": fields["description"],
            "summary": fields["summary"], "blocks": checked_blocks(doc.get("blocks"))}  # fmt: skip
