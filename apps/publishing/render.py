"""The pages a plan adds to a built site, all made from the site's own pages so nothing sets them apart:

- each post from the site's best article page (its head, header, footer, stylesheets; the main text replaced,
  linkplacement.markup.new_page), with its links to the site's pages, its date, structured data and a few
  other posts;
- the hub (the articles section, paged) from the same page, listing the posts newest first;
- the newest posts listed at the end of the home page's main text.

Every string from Claude or an operator is escaped. Links go in through placeholders of private-use characters
(which escaping keeps and plain text never has: answers.clean drops them), replaced after the page is made.
"""

import html
import json
import re
from dataclasses import dataclass

from apps.builder.dom import Edits, attr, class_attr, parse
from apps.builder.regions import main_content, prose
from apps.linkplacement import markup

PLACEHOLDER = "{}"
NO_ANCHOR = ""  # new_page links the anchor it finds: one that never occurs links nothing
HUB_PAGE_SIZE = 20
RELATED = 3


@dataclass(frozen=True)
class Listed:
    """A post as other pages list it."""

    path: str
    title: str
    summary: str
    date: str  # ISO
    cluster: str = ""


def related(posts: list[Listed], path: str, cluster: str) -> list[Listed]:
    """Other posts for a post's "more" list: its cluster's first (newest first), then the newest."""
    others = [p for p in posts if p.path != path]
    same = [p for p in others if cluster and p.cluster == cluster]
    return (same + [p for p in others if p not in same])[:RELATED]


class Links:
    """Placeholders for the links of one page and the markup that replaces them."""

    def __init__(self):
        self.markup: dict[str, str] = {}

    def add(self, html_text: str) -> str:
        key = PLACEHOLDER.format(len(self.markup))
        self.markup[key] = html_text
        return key

    def link(self, href: str, text: str) -> str:
        return self.add(link(href, text))

    def fill(self, page: str) -> str:
        for key, value in self.markup.items():
            page = page.replace(key, value)
        return page


def date_label(iso: str, locale: str) -> str:
    y, m, d = iso[:10].split("-")
    return f"{m}/{d}/{y}" if locale.lower().startswith("en") else f"{d}.{m}.{y}"


def _with_links(blocks: list[dict], links: list[dict], placeholders: Links) -> list[dict]:
    """The blocks with each link's anchor (its first occurrence in a paragraph) replaced by a placeholder."""
    out = [dict(b) for b in blocks]
    for link in links:
        for b in out:
            if b["type"] == "paragraph" and link["anchor"] in b["text"]:
                b["text"] = b["text"].replace(link["anchor"], placeholders.link(link["path"], link["anchor"]), 1)
                break
    return out


def _page(template: str, *, path: str, title: str, description: str, blocks: list[dict], base_url: str) -> str:
    change = {"title": title, "meta_description": description, "path": path, "blocks": blocks,
              "anchor": NO_ANCHOR, "url": "", "rel": ""}  # fmt: skip
    return markup.new_page(template, change, base_url)


def _head_script(page: str, data: dict) -> str:
    """The page with a JSON-LD script at the end of its head."""
    head = parse(page).find("head")
    if head is None:
        return page
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    edits = Edits(page)
    edits.insert(head.inner_end, f'<script type="application/ld+json">{payload}</script>\n')
    return edits.apply()


def post_page(template: str, post, *, base_url: str, locale: str, related: list[Listed], related_heading: str) -> str:
    links = Links()
    published = (post.published_at or post.publish_at).date().isoformat()
    time = links.add(f'<time datetime="{published}">{html.escape(date_label(published, locale))}</time>')
    blocks = [{"type": "paragraph", "level": 0, "text": time, "items": []}]
    blocks += _with_links(post.blocks, post.links, links)
    if related:
        blocks.append({"type": "heading", "level": 2, "text": related_heading, "items": []})
        blocks.append({"type": "list", "level": 0, "text": "", "items": [links.link(r.path, r.title) for r in related]})
    page = links.fill(_page(template, path=post.path, title=post.title, description=post.meta_description,
                            blocks=blocks, base_url=base_url))  # fmt: skip
    url = base_url.rstrip("/") + post.path
    return _head_script(page, {
        "@context": "https://schema.org", "@type": "Article", "headline": post.title,
        "description": post.meta_description, "datePublished": published, "dateModified": published,
        "mainEntityOfPage": url, "inLanguage": locale,
    })  # fmt: skip


def post_page_any(templates: list[str], post, **kwargs) -> str:
    """The post made from the first of the site's pages it can be made from (ValueError: none)."""
    error = ValueError("no page of the site to make it from")
    for template in templates:
        try:
            return post_page(template, post, **kwargs)
        except ValueError as exc:
            error = exc
    raise error


def hub_path_of(hub: str, number: int) -> str:
    return hub if number == 1 else f"{hub}{number}/"


def hub_pages(template: str, posts: list[Listed], *, hub: str, title: str, base_url: str, locale: str) -> dict:
    """{path: page} of the articles section, HUB_PAGE_SIZE posts a page, newest first."""
    chunks = [posts[i : i + HUB_PAGE_SIZE] for i in range(0, len(posts), HUB_PAGE_SIZE)] or [[]]
    out = {}
    for number, chunk in enumerate(chunks, 1):
        links = Links()
        blocks = []
        for p in chunk:
            blocks.append({"type": "heading", "level": 2, "text": links.link(p.path, p.title), "items": []})
            text = f"{links.add(html.escape(date_label(p.date, locale)))} — {p.summary}" if p.summary else ""
            if text:
                blocks.append({"type": "paragraph", "level": 0, "text": text, "items": []})
        if len(chunks) > 1:
            pager = " ".join(
                links.link(hub_path_of(hub, n), str(n)) if n != number else str(n) for n in range(1, len(chunks) + 1)
            )
            blocks.append({"type": "paragraph", "level": 0, "text": pager, "items": []})
        path = hub_path_of(hub, number)
        heading = title if number == 1 else f"{title} — {number}"
        description = " ".join(p.title for p in chunk)[:155] or title
        out[path] = links.fill(_page(template, path=path, title=heading, description=description, blocks=blocks,
                                     base_url=base_url))  # fmt: skip
    return out


def link(href: str, text: str) -> str:
    return f'<a href="{attr(href)}">{html.escape(text)}</a>'


def home_with_latest(page: str, posts: list[Listed], *, style: str, heading: str, hub: str, hub_title: str,
                     hub_link: bool) -> str:  # fmt: skip
    """The home page with its newest posts at the end of its main text, in its own classes: as a list, a paragraph
    for each (title and summary) or the newest one in a paragraph; with or without a heading and the section."""
    root = parse(page)
    container = prose(main_content(root))
    classes = markup.template_classes(container)
    p_open = f"<p{class_attr(classes.get('p', ''))}>"
    parts = [f"<h2{class_attr(classes.get('h2', ''))}>{html.escape(heading)}</h2>"] if heading else []
    if style == "list":
        items = [f"<li>{link(p.path, p.title)}</li>" for p in posts]
        if hub_link:
            items.append(f"<li>{link(hub, hub_title)}</li>")
        parts.append(f"<ul{class_attr(classes.get('ul', ''))}>{''.join(items)}</ul>")
    else:
        if style == "single":
            p = posts[0]
            parts.append(f"{p_open}{html.escape(p.summary)} {link(p.path, p.title)}</p>")
        else:
            parts += [f"{p_open}{link(p.path, p.title)} — {html.escape(p.summary)}</p>" for p in posts]
        if hub_link:
            parts.append(f"{p_open}{link(hub, hub_title)}</p>")
    edits = Edits(page)
    edits.insert(container.inner_end, "\n" + "\n".join(parts) + "\n")
    return edits.apply()


def strip_private(text: str) -> str:
    return re.sub("[-]", "", text)
