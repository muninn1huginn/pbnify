"""What a built page is made of, and the edits a placement makes to it.

Every function takes and returns page text: the analysis tells Claude (and the operator) where the main text is
and how it divides into sections; the edits add a disclosed block after a section, build a new page from one of
the site's own pages, add a menu link, add a sitemap entry. All of them splice (dom.Edits), so the rest of the
page stays byte for byte, and every string that came from Claude or an operator is escaped here.
"""

import html
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .dom import Edits, Node, attr, class_attr, parse

SKIP = {"nav", "header", "footer", "aside", "form", "script", "style", "noscript", "template", "svg"}
BLOCK_TAGS = {"p", "ul", "ol", "table", "blockquote", "figure", "dl", "pre"}
EXCERPT = 600
CHROME = re.compile(
    r"crumb|byline|trail|kicker|post-meta|\bmeta\b|share|social|comment|related|newsletter|"
    r"cookie|consent|banner|sidebar|popup|menu|pagination|tags\b",
    re.I,
)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


@dataclass
class Section:
    id: str
    heading: Node | None
    blocks: list[Node] = field(default_factory=list)

    def text(self) -> str:
        return " ".join(b.text() for b in self.blocks)

    def as_dict(self) -> dict:
        text = self.text()
        return {
            "id": self.id,
            "heading": self.heading.text() if self.heading else "",
            "level": int(self.heading.tag[1]) if self.heading else 0,
            "words": len(text.split()),
            "excerpt": text[:EXCERPT],
        }


def _chrome(node: Node) -> bool:
    """Page furniture, not text: breadcrumbs, bylines, share buttons and the like (by class or id). A text wrapper
    can carry such a class too ("entry-content share-enabled"): furniture holds no headings and one paragraph
    at most."""
    if not CHROME.search(f"{node.cls} {node.attrs.get('id', '')}"):
        return False
    inside = node.find_all("h1", "h2", "h3", "h4", "p")
    return not any(n.tag != "p" for n in inside) and len(inside) <= 1


def _skipped(node: Node, stop: Node) -> bool:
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
        if p.parent is not None and not _skipped(p, main):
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


def _inside_block(node: Node, main: Node) -> bool:
    for a in node.ancestors():
        if a is main:
            return False
        if a.tag in BLOCK_TAGS:
            return True
    return False


def sections(main: Node) -> list[Section]:
    """The main text split at its H2s (or H3s on a page without H2), with the blocks of each part."""
    headings = [h for h in main.find_all("h2") if not _skipped(h, main)]
    split_at = "h2" if headings else "h3"
    out = [Section("intro", None)]
    for node in main.iter():
        if node is main or _skipped(node, main):
            continue
        if node.tag == split_at:
            out.append(Section(f"section-{len(out)}", node))
        elif node.tag in BLOCK_TAGS and not _inside_block(node, main):  # a <p> in a <blockquote> is the quote's
            out[-1].blocks.append(node)
    return [s for s in out if s.blocks or s.heading is not None]


def head_value(root: Node, page: str, name: str) -> str:
    for meta in root.find_all("meta"):
        if meta.attrs.get("name", "").lower() == name or meta.attrs.get("property", "").lower() == name:
            return meta.attrs.get("content", "")
    return ""


def analyze(page: str) -> dict:
    """What Claude and the operator are told about a page."""
    root = parse(page)
    main = main_content(root)
    title = root.find("title")
    h1 = root.find("h1")
    htm = root.find("html")
    return {
        "title": title.text() if title else "",
        "h1": h1.text() if h1 else "",
        "lang": htm.attrs.get("lang", "") if htm else "",
        "description": head_value(root, page, "description"),
        "words": main.words(),
        "sections": [s.as_dict() for s in sections(main)],
    }


# --- the disclosed block -------------------------------------------------------------------------------------


def linked(text: str, anchor: str, url: str, rel: str, a_class: str = "") -> str:
    """The text, escaped, with its first occurrence of the anchor made the link. The anchor must be there."""
    at = text.find(anchor)
    if not anchor or at == -1:
        raise ValueError("The text does not contain the anchor")
    rel_attr = f' rel="{attr(rel)}"' if rel else ""  # an editorial link carries none
    link = f'<a{class_attr(a_class)} href="{attr(url)}"{rel_attr}>{html.escape(anchor)}</a>'
    return html.escape(text[:at]) + link + html.escape(text[at + len(anchor) :])


def disclosure(change: dict) -> str:
    """The reader-facing label of a paid link (nothing for an editorial one)."""
    if not change.get("label"):
        return ""
    label_class = (change.get("classes") or {}).get("label", "")
    return f"<p{class_attr(label_class)}><small>{html.escape(change['label'])}</small></p>"


# What a paragraph of the site is made of, copied for ours: presentational attributes only (never an id, a name,
# a data-* or an on* handler), and the inline wrappers that carry its font (<font face>, <span class>...).
SHAPE_ATTRS = {"class", "align", "style", "dir", "lang", "face", "size", "color"}
INLINE_WRAPPERS = {"font", "span", "em", "i", "b", "strong", "small", "big", "u", "tt"}


@dataclass(frozen=True)
class Shape:
    attrs: tuple[tuple[str, str], ...] = ()  # the <p>'s own
    wrappers: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()  # (tag, attrs), outermost first


def _kept(attrs: dict) -> tuple[tuple[str, str], ...]:
    return tuple((k, v) for k, v in attrs.items() if k in SHAPE_ATTRS and v is not None)


def shape_of(p: Node | None) -> Shape:
    """A paragraph's form, for a new one to look like it: its attributes, and the inline wrapper that holds most of
    its text (a 2003 page sets its font with <font face=Arial> in every paragraph; a template, with a class)."""
    if p is None:
        return Shape()
    wrappers = []
    node, total = p, len(p.text()) or 1
    while node.children and node.children[0].tag in INLINE_WRAPPERS and len(node.children[0].text()) * 2 >= total:
        node = node.children[0]
        wrappers.append((node.tag, _kept(node.attrs)))
    return Shape(_kept(p.attrs), tuple(wrappers))


def _open(tag: str, attrs: tuple[tuple[str, str], ...]) -> str:
    return f"<{tag}" + "".join(f' {k}="{attr(v)}"' for k, v in attrs) + ">"


def placement_block(change: dict, shape: Shape | None = None) -> str:
    """The paragraph a placement inserts (a paid link's label first), in the form of the site's own paragraph next
    to it: the same tag, attributes and inline wrappers, so nothing sets it apart from the text around it. No
    marker, no wrapper of its own: it is recognised by its link and anchor (placement_blocks)."""
    if shape is None:  # no paragraph of the site's to follow: the class the analysis saw in the section
        cls = (change.get("classes") or {}).get("p", "")
        shape = Shape((("class", cls),) if cls else ())
    body = linked(change["text"], change["anchor"], change["url"], change["rel"])
    for tag, attrs in reversed(shape.wrappers):
        body = f"{_open(tag, attrs)}{body}</{tag}>"
    return f"{disclosure(change)}{_open('p', shape.attrs)}{body}</p>"


def link_html(change: dict) -> str:
    """The placement's link exactly as written in its paragraph."""
    return linked(change["anchor"], change["anchor"], change["url"], change["rel"])


def placement_blocks(root: Node, change: dict) -> list[Node]:
    """The paragraphs of this placement in a page: the block around each link to its URL with its anchor."""
    out = []
    for a in root.find_all("a"):
        if a.attrs.get("href") != change["url"] or a.text() != change["anchor"]:
            continue
        block = next((n for n in a.ancestors() if n.tag in BLOCK_TAGS or n.tag in ("li", "div", "td")), None)
        if block is not None and all(block is not b for b in out):
            out.append(block)
    return out


def place(main: Node, section: dict) -> tuple[int, str, Node | None]:
    """(offset, how it was found, the paragraph it follows) where the block goes: after the section's last block.
    The section is found by its heading first (a rebuild may renumber sections), then by id; else the end of the
    main text. The paragraph is the one whose form the block takes."""
    found = sections(main)
    wanted = norm(section.get("heading") or "")
    match = next((s for s in found if wanted and s.heading is not None and norm(s.heading.text()) == wanted), None)
    how = "heading"
    if match is None:
        match = next((s for s in found if s.id == section.get("id")), None)
        how = "id"
    if match is None or section.get("id") == "end":
        at, how, blocks = main.inner_end, "end", [b for s in found for b in s.blocks]
    else:
        last = match.blocks[-1] if match.blocks else match.heading
        at, blocks = last.end, match.blocks
    paragraphs = [b for b in blocks if b.tag == "p"] or [p for p in main.find_all("p") if p.end <= at]
    return at, how, (paragraphs[-1] if paragraphs else None)


def classes_near(main: Node, section: dict) -> dict:
    """The site's own classes for the block: its neighbouring paragraph's."""
    found = sections(main)
    match = next((s for s in found if s.id == section.get("id")), None) or (found[0] if found else None)
    paragraphs = [b for b in (match.blocks if match else []) if b.tag == "p"]
    return {"p": paragraphs[-1].cls if paragraphs else ""}


def insert_block(page: str, change: dict) -> tuple[str, str]:
    """(new page, how the place was found). Already placed (the block is there as built: once inserted it is the
    paragraph its form is taken from, so the same block comes out): the page as it is."""
    root = parse(page)
    main = main_content(root)
    at, how, neighbour = place(main, change.get("section") or {})
    block = placement_block(change, shape_of(neighbour) if neighbour is not None else None)
    if block in page:
        return page, "present"
    edits = Edits(page)
    edits.insert(at, block)
    return edits.apply(), how


# --- a new page from one of the site's own ---------------------------------------------------------------


def template_score(page: str) -> int:
    """How good a model this page is for a new article: one H1 and a long run of paragraphs."""
    root = parse(page)
    metas = root.find_all("meta")
    if any("noindex" in n.attrs.get("content", "").lower() for n in metas):
        return 0
    main = main_content(root)
    p_words = sum(p.words() for p in prose(main).children if p.tag == "p")
    return p_words + (200 if len(root.find_all("h1")) == 1 else 0)


def render_blocks(blocks: list[dict], classes: dict, change: dict) -> str:
    """Typed blocks → HTML with the template's classes. The anchor becomes the link in the first paragraph
    that has it."""
    out, linked_once = [], False
    for b in blocks:
        kind = b["type"]
        if kind == "heading":
            level = min(4, max(2, int(b.get("level") or 2)))
            out.append(f"<h{level}{class_attr(classes.get(f'h{level}', ''))}>{html.escape(b['text'])}</h{level}>")
        elif kind == "list":
            items = "".join(f"<li>{html.escape(i)}</li>" for i in b.get("items") or [])
            out.append(f"<ul{class_attr(classes.get('ul', ''))}>{items}</ul>")
        else:
            text = b["text"]
            if not linked_once and change["anchor"] in text:
                inner = linked(text, change["anchor"], change["url"], change["rel"])
                linked_once = True
            else:
                inner = html.escape(text)
            out.append(f"<p{class_attr(classes.get('p', ''))}>{inner}</p>")
    return "\n".join(out)


def template_classes(container: Node) -> dict:
    out = {}
    for tag in ("p", "h2", "h3", "h4", "ul"):
        first = next((n for n in container.children if n.tag == tag), None)
        out[tag] = first.cls if first is not None else ""
    return out


def _path_to(main: Node, node: Node) -> list[Node]:
    return [a for a in reversed(list(node.ancestors())) if main.contains(a) and a is not main] + [node]


def new_page(template: str, change: dict, base_url: str) -> str:
    """The template page with its main text replaced by the new one: same head, header, footer, stylesheets.

    In <main> only the H1 and the text's container are kept (the template's byline, breadcrumbs and the like
    describe another page); the head gets the new title, description and URLs, and loses what only fitted the
    template (structured data, translations)."""
    root = parse(template)
    main = main_content(root)
    if main.tag in ("body", "#document"):
        raise ValueError("The template page has no main text area to replace")
    container = prose(main)
    h1 = root.find("h1")
    h1_in_main = h1 is not None and main.contains(h1)
    h1_in_text = h1 is not None and container is not main and container.contains(h1)
    title = html.escape(change["title"])
    # What stays in <main>: the path down to the text's container and the one down to the H1 (when the H1 is
    # not inside the text, which is rewritten whole); every other element along those paths goes.
    keep = (_path_to(main, container) if container is not main else []) + (
        _path_to(main, h1) if h1_in_main and not h1_in_text else []
    )
    keep_ids = {id(n) for n in keep}
    removed: dict[int, Node] = {}
    for node in keep:
        for sibling in node.parent.children:
            if id(sibling) not in keep_ids and not any(sibling.contains(k) for k in keep):
                removed[id(sibling)] = sibling
    edits = Edits(template)
    for node in removed.values():
        edits.remove(node)
    body = f"{disclosure(change)}\n{render_blocks(change['blocks'], template_classes(container), change)}"
    if container is main and h1_in_main:  # the text sits in <main> next to the H1: it follows the H1
        edits.insert(keep[0].end, f"\n{body}\n")
        edits.set_inner(h1, title)
    elif h1_in_text:
        edits.set_inner(container, f"\n<h1{class_attr(h1.cls)}>{title}</h1>\n{body}\n")
    else:
        if h1 is not None:
            edits.set_inner(h1, title)
        lead = "" if h1 is not None else f"<h1>{title}</h1>\n"
        edits.set_inner(container, f"\n{lead}{body}\n")
    url = base_url.rstrip("/") + change["path"]
    head = root.find("head")
    if head is not None:
        _rewrite_head(edits, head, change, url)
    return edits.apply()


def _rewrite_head(edits: Edits, head: Node, change: dict, url: str) -> None:
    title = head.find("title")
    if title is not None:
        edits.set_inner(title, html.escape(change["title"]))
    has_description = False
    for node in head.children:
        name = node.attrs.get("name", "").lower()
        prop = node.attrs.get("property", "").lower()
        rel = node.attrs.get("rel", "").lower()
        if node.tag == "meta" and name == "description":
            has_description = True
            edits.set_attr(node, "content", change["meta_description"])
        elif node.tag == "meta" and prop in ("og:title", "twitter:title"):
            edits.set_attr(node, "content", change["title"])
        elif node.tag == "meta" and prop in ("og:description", "twitter:description"):
            edits.set_attr(node, "content", change["meta_description"])
        elif node.tag == "meta" and prop == "og:url":
            edits.set_attr(node, "content", url)
        elif node.tag == "meta" and prop in ("og:type",):
            edits.set_attr(node, "content", "article")
        elif node.tag == "meta" and prop in ("og:image", "article:published_time", "article:modified_time"):
            edits.remove(node)
        elif node.tag == "link" and rel == "canonical":
            edits.set_attr(node, "href", url)
        elif node.tag == "link" and rel == "alternate" and node.attrs.get("hreflang"):
            edits.remove(node)
        elif node.tag == "script" and node.attrs.get("type", "").lower() == "application/ld+json":
            edits.remove(node)
    if not has_description and title is not None:
        edits.insert(title.end, f'\n<meta name="description" content="{attr(change["meta_description"])}">')


# --- menus and the sitemap -------------------------------------------------------------------------------


def region(root: Node, where: str) -> Node | None:
    """The footer (or header): the element itself, else the one whose class or id says so."""
    found = root.find(where)
    if found is not None:
        return found
    for node in root.iter():
        if where in (node.attrs.get("id", "") + " " + node.cls).lower() and node.tag in ("div", "section", "nav"):
            return node
    return None


def menu_link(page: str, href: str, label: str, where: str) -> str | None:
    """The page with a link to `href` in its footer (or header) menu, written like the links already there.
    None when the page has no such place; the page as it is when the link is there already."""
    root = parse(page)
    area = region(root, where)
    if area is None:
        return None
    if any(a.attrs.get("href") == href for a in area.find_all("a")):
        return page
    edits = Edits(page)
    lists = [ul for ul in area.find_all("ul", "ol") if any(li.find("a") for li in ul.children if li.tag == "li")]
    if lists:
        menu = lists[-1]
        item = next(li for li in reversed(menu.children) if li.tag == "li" and li.find("a"))
        a = item.find("a")
        edits.insert(menu.inner_end, f'<li{class_attr(item.cls)}><a{class_attr(a.cls)} href="{attr(href)}">'
                                      f"{html.escape(label)}</a></li>")  # fmt: skip
        return edits.apply()
    holders = [n for n in [area, *area.find_all("nav", "p", "div")] if any(c.tag == "a" for c in n.children)]
    if holders:
        navs = [n for n in holders if n.tag == "nav"]  # the menu, not the logo's link
        holder = (navs or holders)[-1 if where == "footer" else 0]
        links = [c for c in holder.children if c.tag == "a"]
        last = links[-1]
        separator = ""
        if len(links) > 1:
            between = page[links[-2].end : last.start]
            separator = between if len(between) <= 12 and "<" not in between else " "
        edits.insert(last.end, f'{separator}<a{class_attr(last.cls)} href="{attr(href)}">{html.escape(label)}</a>')
        return edits.apply()
    edits.insert(area.inner_end, f'<p><a href="{attr(href)}">{html.escape(label)}</a></p>')
    return edits.apply()


def sitemap_with(xml: str, loc: str, lastmod: str) -> str:
    """The sitemap with the URL added (once)."""
    if f"<loc>{html.escape(loc)}</loc>" in xml:
        return xml
    close = xml.rfind("</urlset>")
    if close == -1:
        raise ValueError("Not a sitemap of pages (no </urlset>)")
    entry = f"<url><loc>{html.escape(loc)}</loc><lastmod>{lastmod}</lastmod></url>\n"
    return xml[:close] + entry + xml[close:]


def sitemap_paths(robots: str, host: str) -> list[str]:
    """The sitemaps robots.txt names on the site's own host, as paths."""
    out = []
    for line in robots.splitlines():
        if line.lower().startswith("sitemap:"):
            url = urlsplit(line.split(":", 1)[1].strip())
            if url.hostname in (host, f"www.{host}") and url.path:
                out.append(url.path.lstrip("/"))
    return out


def child_sitemaps(xml: str, host: str) -> list[str]:
    """The page sitemaps a sitemap index lists (on the site's own host), as paths."""
    out = []
    for loc in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", xml):
        url = urlsplit(html.unescape(loc))
        if url.hostname in (host, f"www.{host}") and url.path:
            out.append(url.path.lstrip("/"))
    return out
