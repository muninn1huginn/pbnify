"""Where the text of a built page is: the main content region, without the page furniture around it.

Shared by everything that reads or edits a site's own pages (Link Placement, the Content editor): one idea of
"the page's text" for the whole platform.
"""

import re

from .dom import Node

SKIP = {"nav", "header", "footer", "aside", "form", "script", "style", "noscript", "template", "svg"}
BLOCK_TAGS = {"p", "ul", "ol", "table", "blockquote", "figure", "dl", "pre"}
CHROME = re.compile(
    r"crumb|byline|trail|kicker|post-meta|\bmeta\b|share|social|comment|related|newsletter|"
    r"cookie|consent|banner|sidebar|popup|menu|pagination|tags\b",
    re.I,
)


def _chrome(node: Node) -> bool:
    """Page furniture, not text: breadcrumbs, bylines, share buttons and the like (by class or id). A text wrapper
    can carry such a class too ("entry-content share-enabled"): furniture holds no headings and one paragraph
    at most."""
    if not CHROME.search(f"{node.cls} {node.attrs.get('id', '')}"):
        return False
    inside = node.find_all("h1", "h2", "h3", "h4", "p")
    return not any(n.tag != "p" for n in inside) and len(inside) <= 1


def skipped(node: Node, stop: Node) -> bool:
    if node.tag in BLOCK_TAGS and _chrome(node):
        return True
    for a in node.ancestors():
        if a is stop:
            return False
        if a.tag in SKIP or _chrome(a):  # SKIP has aside: a placement's own block is never the site's text
            return True
    return False


def prose(main: Node) -> Node:
    """The element that holds most of the main text directly: its paragraphs' parent."""
    words: dict[int, tuple[Node, int]] = {}
    for p in main.find_all("p"):
        if p.parent is not None and not skipped(p, main):
            node, n = words.get(id(p.parent), (p.parent, 0))
            words[id(p.parent)] = (node, n + p.words())
    return max(words.values(), key=lambda x: x[1])[0] if words else main


def main_content(root: Node) -> Node:
    """<main> (the largest), else the <article> or role="main" with the most text, else the text's container."""
    body = root.find("body") or root
    for found in (
        [n for n in body.find_all("main")],
        [n for n in body.find_all("article", "div", "section") if n.attrs.get("role") == "main"],
        [n for n in body.find_all("article") if not any(a.tag == "article" for a in n.ancestors())],
    ):
        if found:
            return max(found, key=lambda n: n.words())
    container = prose(body)
    return container if container is not body else body


def head_value(root: Node, page: str, name: str) -> str:
    for meta in root.find_all("meta"):
        if meta.attrs.get("name", "").lower() == name or meta.attrs.get("property", "").lower() == name:
            return meta.attrs.get("content", "")
    return ""
