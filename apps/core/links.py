"""Internal links of a static site on disk.

One resolver for both the Wayback clean-up (which removes broken links) and the pre-publish build check
(which refuses them), so the two can never disagree about what "broken" means. Links are read with the
HTML parser: hrefs inside comments or script strings are not links a visitor can follow.
"""

import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote

from selectolax.lexbor import LexborHTMLParser, LexborNode

LINK_ATTRS = ("href", "src", "data-src", "poster")
NOT_LOCAL = re.compile(r"^([a-z][a-z0-9+.-]*:|//|#)", re.I)  # external, data:, mailto:, javascript:, anchors


def local_target(root: Path, page: Path, href: str) -> Path | None:
    """The file an internal link points to, or None for external links, anchors and empty values."""
    href = href.strip()
    if not href or NOT_LOCAL.match(href):
        return None
    path = unquote(href.split("#", 1)[0].split("?", 1)[0])
    if not path:
        return None
    base = root if path.startswith("/") else page.parent
    return (base / path.lstrip("/")).resolve()


def exists(target: Path) -> bool:
    return target.is_file() or (target / "index.html").is_file()


def broken_links(root: Path, page: Path, tree: LexborHTMLParser) -> Iterator[tuple[LexborNode, str, str]]:
    """(node, attribute, value) for every internal link on the page whose target does not exist."""
    seen = set()
    for node in tree.css(",".join(f"[{a}]" for a in LINK_ATTRS)):
        if node.mem_id in seen:  # lexbor returns an element once per selector it matches
            continue
        seen.add(node.mem_id)
        for attr in LINK_ATTRS:
            value = node.attributes.get(attr)
            if value is None:
                continue
            target = local_target(root, page, value)
            if target is not None and not exists(target):
                yield node, attr, value
