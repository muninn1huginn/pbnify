"""Checks of a preview build before its revision goes to review. A blocker keeps the revision from being approved.

- the link: once, with its anchor, rel and (for a paid link) the reader's label;
- the layout: every page that existed differs from the site without the placement by exactly one inserted piece,
  and that piece is the placement's own (its block, its menu link, its sitemap entry), so the stylesheets, the
  head, the header, the footer and the rest of the document are what they were; a new page keeps its template's
  stylesheets, viewport, header and footer;
- the menu: the new page is linked once from each menu, and no other item there has its name;
- the page did not link to the acceptor already (unless the operator confirmed it);
- every internal link of a changed page still resolves.
"""

from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

from apps.builder import regions
from apps.builder.dom import Node, parse
from apps.builder.files import read
from apps.core.links import broken_links

from . import markup
from .pages import normal_url

MAX_FILES = 200


def _add(out: list, code: str, ok: bool, detail: str = "", severity: str = "blocker") -> None:
    out.append({"code": code, "ok": bool(ok), "severity": severity, "detail": detail})


def _broken(root: Path, rel: str) -> set[str]:
    if not (root / rel).is_file():
        return set()
    return {href for _, _, href in broken_links(root, root / rel, LexborHTMLParser(read(root, rel)))}


def one_insertion(before: str, after: str) -> str | None:
    """The piece `after` adds to `before` if that is the only difference, else None."""
    if len(after) < len(before):
        return None
    prefix = 0
    limit = len(before)
    while prefix < limit and before[prefix] == after[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit - prefix and before[-1 - suffix] == after[-1 - suffix]:
        suffix += 1
    if prefix + suffix != len(before):
        return None
    size = len(after) - len(before)
    if not size:
        return ""
    # Where the piece starts is ambiguous when its last characters repeat what precedes it ("<b></b>" + "<i>x</i>"
    # shares "<"): slide it left to start at a tag, as it was written.
    start = prefix
    while start > 0 and after[start - 1] == after[start - 1 + size] and after[start] != "<":
        start -= 1
    return after[start : start + size]


def stylesheets(tree: Node) -> list[str]:
    return [n.attrs.get("href", "") for n in tree.find_all("link") if "stylesheet" in n.attrs.get("rel", "").lower()]


def viewport(tree: Node) -> str:
    return next((n.attrs.get("content", "") for n in tree.find_all("meta") if n.attrs.get("name") == "viewport"), "")


def _link_checks(out: list, tree: Node, change: dict) -> None:
    links = [a for a in tree.find_all("a") if a.attrs.get("href") == change["url"]]
    _add(out, "link_once", len(links) == 1, f"{len(links)} link(s) to the acceptor")
    anchored = [a for a in links if a.text() == change["anchor"]]
    _add(out, "anchor", len(anchored) == 1, f"anchor “{change['anchor']}”")
    wanted = set(change["rel"].split())
    rel_ok = bool(links) and all(set(a.attrs.get("rel", "").split()) == wanted for a in links)
    _add(out, "rel", rel_ok, f'rel="{change["rel"]}"' if change["rel"] else "no rel (an editorial link)")
    if change.get("label"):
        _add(out, "disclosure", change["label"] in tree.text(), f"label “{change['label']}” shown")


def _layout_checks(out: list, root: Path, base: Path, change: dict, pid: int, changed: list[str]) -> None:
    ours = ["<loc>"] + ([markup.link_html(change)] if change["kind"] == "insert" else []) + (
        [f'href="{change["path"]}"'] if change.get("path") else [])  # fmt: skip
    rewritten = []
    for rel in sorted(set(changed))[:MAX_FILES]:
        if not (base / rel).is_file() or rel.endswith(".json"):
            continue  # a new file, or the build's manifest
        piece = one_insertion(read(base, rel), read(root, rel))
        if piece is None or not any(mark in piece for mark in ours):
            rewritten.append(rel)
    detail = (
        "changed beyond the placement's own piece: " + ", ".join(rewritten[:5])
        if rewritten
        else "every page differs only by the placement's own piece: head, styles, header and footer kept"
    )
    _add(out, "minimal_change", not rewritten, detail)
    if change["kind"] != "new_page":
        return
    page = parse(read(root, change["path"].strip("/") + "/index.html"))
    template = parse(read(base, change["template_file"]))
    same_css = stylesheets(page) == stylesheets(template) and viewport(page) == viewport(template)
    _add(out, "layout", same_css, "the template's stylesheets and viewport" if same_css else "stylesheets differ")
    for where in ("header", "footer"):
        mine, theirs = markup.region(page, where), markup.region(template, where)
        if theirs is None:
            continue
        before = read(base, change["template_file"])[theirs.start : theirs.end]
        after = read(root, change["path"].strip("/") + "/index.html")[mine.start : mine.end] if mine else ""
        piece = one_insertion(before, after)
        _add(out, f"{where}_kept", piece == "" or (piece is not None and f'href="{change["path"]}"' in piece),
             f"the site's own {where}")  # fmt: skip


def _menu_checks(out: list, root: Path, change: dict, changed: list[str]) -> None:
    where = change.get("nav", "none")
    if where == "none":
        return
    twice, same_name, linked = [], [], 0
    for rel in sorted({c for c in changed if c.endswith(".html")})[:MAX_FILES]:
        area = markup.region(parse(read(root, rel)), where)
        if area is None:
            continue
        links = area.find_all("a")
        ours = [a for a in links if a.attrs.get("href") == change["path"]]
        linked += bool(ours)
        if len(ours) > 1:
            twice.append(rel)
        if any(a.text().casefold() == change["nav_label"].casefold() and a.attrs.get("href") != change["path"]
               for a in links):  # fmt: skip
            same_name.append(rel)
    home = parse(read(root, "index.html")) if (root / "index.html").is_file() else None
    area = markup.region(home, where) if home is not None else None
    on_home = area is not None and any(a.attrs.get("href") == change["path"] for a in area.find_all("a"))
    _add(out, "navigation", on_home, f"in the home page's {where} ({linked} page(s))", severity="warning")
    _add(out, "menu_duplicates", not twice, ", ".join(twice[:5]) or "linked once per menu")
    _add(out, "menu_names", not same_name, f"another item is called “{change['nav_label']}”: {', '.join(same_name[:3])}"
         if same_name else "no other item with this name", severity="warning")  # fmt: skip


def preview_checks(root: Path, base: Path, change: dict, pid: int, changed: list[str], base_url: str,
                   *, duplicate_confirmed: bool = False) -> list[dict]:  # fmt: skip
    """The checks of the preview `root`; `base` is the same build without the change (what a link already did
    there, or a link already broken there, is not this placement's)."""
    out: list[dict] = []
    rel = change["file"] if change["kind"] == "insert" else change["path"].strip("/") + "/index.html"
    try:
        page = read(root, rel)
    except OSError:
        _add(out, "page", False, f"{rel} is missing from the build")
        return out
    tree = parse(page)
    _link_checks(out, tree, change)
    if change["kind"] == "insert":
        blocks = markup.placement_blocks(tree, change)
        _add(out, "block", len(blocks) == 1, f"{len(blocks)} block(s) inserted")
        main = regions.main_content(tree)
        _add(out, "in_main_text", bool(blocks) and main.contains(blocks[0]), "inside the main text", severity="warning")
        before = parse(read(base, rel))
        target = normal_url(change["url"])
        already = [a.text() for a in before.find_all("a") if normal_url(a.attrs.get("href", "")) == target]
        _add(out, "already_linked", not already or duplicate_confirmed,
             f"the page already links to the acceptor (“{already[0]}”)" + (": confirmed" if duplicate_confirmed else "")
             if already else "the page did not link to the acceptor")  # fmt: skip
    else:
        h1s = tree.find_all("h1")
        _add(out, "h1", len(h1s) == 1 and h1s[0].text() == change["title"], f"{len(h1s)} H1")
        title = tree.find("title")
        _add(out, "title", title is not None and title.text() == change["title"], "<title>")
        description = regions.head_value(tree, page, "description")
        _add(out, "meta_description", description == change["meta_description"], "meta description",
             severity="warning")  # fmt: skip
        canonical = next((n.attrs.get("href") for n in tree.find_all("link")
                          if n.attrs.get("rel", "").lower() == "canonical"), None)  # fmt: skip
        url = base_url.rstrip("/") + change["path"]
        _add(out, "canonical", canonical in (None, url), f"canonical {canonical or 'none'}")
        in_sitemap = any(url in read(root, f) for f in changed if f.endswith(".xml"))
        _add(out, "sitemap", in_sitemap, "listed in the sitemap", severity="warning")
        _menu_checks(out, root, change, changed)
    _layout_checks(out, root, base, change, pid, changed)
    broken = []
    for f in sorted({c for c in changed if c.endswith(".html")})[:MAX_FILES]:
        broken += [f"{f}: {href}" for href in sorted(_broken(root, f) - _broken(base, f))]
    _add(out, "internal_links", not broken, "; ".join(broken[:5]) or "every internal link resolves")
    return out
