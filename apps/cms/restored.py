"""A restored page, read and written by its parts: the title, the meta description, the text region.

    url_path(rel) / file_of(path)   "about/index.html" ↔ "/about/"
    read(page) → (document, region)  what the editor opens
    apply(page, revision) → Result   the page with the revision in it; everything else byte for byte

The text region is the page's main content (apps.builder.regions), the same one Link Placement writes into. A
revision remembers which region it was made on; if a new restore moved the text elsewhere, the revision is not
applied to the wrong element: the build reports it.
"""

import hashlib
import html
from dataclasses import dataclass, field

from apps.builder import regions
from apps.builder.dom import Edits, Node, parse
from apps.builder.sanitize import PAGE

from .html import canonical, merge


def url_path(rel: str) -> str:
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel.removesuffix("index.html")
    return "/" + rel


def file_of(path: str) -> str:
    rel = (path or "/").lstrip("/")
    return rel + "index.html" if not rel or rel.endswith("/") else rel


@dataclass
class Result:
    text: str
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _region(root: Node) -> Node:
    return regions.main_content(root)


def signature(node: Node, page: str) -> dict:
    inner = page[node.inner_start : node.inner_end]
    return {"tag": node.tag, "id": node.attrs.get("id", ""), "class": node.cls,
            "hash": hashlib.sha256(canonical(inner, PAGE).encode()).hexdigest()}  # fmt: skip


def read(page: str) -> tuple[dict, dict]:
    root = parse(page)
    main = _region(root)
    title = root.find("title")
    doc = {
        "title": title.text() if title else "",
        "description": regions.head_value(root, page, "description"),
        "body": page[main.inner_start : main.inner_end].strip(),
    }
    region = signature(main, page)
    region["whole_body"] = main.tag in ("body", "#document")
    return doc, region


def _same_region(node: Node, saved: dict) -> bool:
    return (node.tag, node.attrs.get("id", ""), node.cls) == (saved.get("tag"), saved.get("id", ""),
                                                              saved.get("class", ""))  # fmt: skip


def apply(page: str, document: dict, region: dict) -> Result:
    root = parse(page)
    main = _region(root)
    if not _same_region(main, region):
        return Result(page, problems=["the text area of the page is not where it was when the page was edited: "
                                      "open it in Content and save it again"])  # fmt: skip
    out = Result(page)
    edits = Edits(page)
    inner = page[main.inner_start : main.inner_end]
    merged = merge(inner, document["body"], PAGE)
    if merged != inner:
        edits.set_inner(main, merged)
    if signature(main, page)["hash"] != region.get("hash"):
        out.notes.append("the restored page changed after it was edited: the edit replaced its text")
    _set_title(edits, root, document["title"])
    _set_description(edits, root, page, document["description"])
    out.text = edits.apply() if edits.spans else page
    return out


def _set_title(edits: Edits, root: Node, title: str) -> None:
    node = root.find("title")
    if node is not None and node.text() != title:
        edits.set_inner(node, html.escape(title, quote=False))
    elif node is None and (head := root.find("head")) is not None:
        edits.insert(head.inner_end, f"<title>{html.escape(title, quote=False)}</title>\n")


def _set_description(edits: Edits, root: Node, page: str, description: str) -> None:
    meta = next((m for m in root.find_all("meta") if m.attrs.get("name", "").lower() == "description"), None)
    if meta is not None:
        if not description:
            edits.remove(meta)
        elif meta.attrs.get("content", "") != description:
            edits.set_attr(meta, "content", description)
    elif description and (head := root.find("head")) is not None:
        edits.insert(head.inner_end, f'<meta name="description" content="{html.escape(description, quote=True)}">\n')
