"""An AI page's blocks as the editor's HTML, and back.

The editor works on HTML; an AI page is typed blocks (apps.aigen: heading, paragraph, list, faq, callout, quote,
cta) that the site builder renders. Blocks with no plain-HTML form are wrapped for the editor only:

    faq      <section data-block="faq"><h2>title</h2><h3>question</h3><p>answer</p>…</section>
             (data-collapse="all" or "one" when the Visual Editor made it collapsible)
    tabs     <section data-block="tabs"><h3>label</h3><p>text</p>…</section> (a tab: its label, its paragraphs)
    link     <p data-block="link" data-rel="nofollow"><a href="https://…">label</a></p>
    icon     <p data-block="icon" data-icon="star" data-size="md">its words</p>
    navigation <section data-block="navigation" data-label="…"><ul><li><a href="/path/">label</a></li>…</ul></section>
    callout  <aside data-block="callout"><p>text</p></aside>
    cta      <p data-block="cta"><a href="/path/">label</a></p>
    image    <figure data-block="image" data-asset="12" data-alt="…"><img …><figcaption>caption</figcaption></figure>
             (the img only shows it in the editor: the asset, alt and caption are what is kept)
    button   <p data-block="button" data-variant="primary"><a href="/path/">label</a></p>
    card     <aside data-block="card" data-href="/path/" data-link="Read more"><h3>heading</h3><p>text</p></aside>
    divider  <hr data-block="divider"> (a line) or <hr data-block="space"> (space)
    table    <table data-block="table" data-header="true" data-caption="…"><tr><th>…</th></tr><tr><td>…</td></tr>
             </table> (its first row of th when it has a header row)

These marks exist between the editor and this module: pages are built from the blocks, never from this HTML.

Inline formatting (bold, italic, links) is kept next to the plain text: "html" (paragraph, callout, quote),
"items_html" (list), "a_html" (an FAQ answer). "text" stays the plain text that QA and SEO read; a block that was
never formatted has no html field at all, so pages Claude wrote are byte for byte what they were.
"""

import html

from apps.builder.dom import Node, parse
from apps.builder.sanitize import AI_BODY, INLINE, clean, text_of

e = html.escape


def _rich(b: dict, key: str = "html") -> str:
    return b[key] if b.get(key) else e(b.get("text") or "")


def to_html(blocks: list[dict]) -> str:
    out = []
    for b in blocks:
        t = b.get("type")
        if t == "heading":
            level = b.get("level") if b.get("level") in (2, 3, 4) else 2
            out.append(f"<h{level}>{e(b.get('text') or '')}</h{level}>")
        elif t == "paragraph":
            if b.get("html"):
                out.append(f"<p>{b['html']}</p>")
            else:
                out += [f"<p>{e(p)}</p>" for p in (b.get("text") or "").split("\n\n") if p.strip()]
        elif t == "list":
            if b.get("text"):
                out.append(f"<p>{e(b['text'])}</p>")
            items, rich = b.get("items") or [], b.get("items_html") or []
            tag = "ol" if b.get("ordered") else "ul"
            lis = "".join(f"<li>{rich[i] if i < len(rich) and rich[i] else e(item)}</li>"
                          for i, item in enumerate(items))  # fmt: skip
            out.append(f"<{tag}>{lis}</{tag}>")
        elif t == "faq":
            inner = f"<h2>{e(b['text'])}</h2>" if b.get("text") else ""
            for qa in b.get("qa") or []:
                answer = qa.get("a_html") or e(qa.get("a") or "")
                inner += f"<h3>{e(qa.get('q') or '')}</h3><p>{answer}</p>"
            fold = f' data-collapse="{e(b["collapse"])}"' if b.get("collapse") else ""
            out.append(f'<section data-block="faq"{fold}>{inner}</section>')
        elif t == "link":
            rel = f' data-rel="{e(b["rel"])}"' if b.get("rel") else ""
            out.append(f'<p data-block="link"{rel}><a href="{e(b.get("href") or "")}">{e(b.get("text") or "")}</a></p>')
        elif t == "icon":
            icon, size = e(b.get("icon") or ""), e(b.get("size") or "md")
            out.append(f'<p data-block="icon" data-icon="{icon}" data-size="{size}">{e(b.get("text") or "")}</p>')
        elif t == "navigation":
            lis = "".join(f'<li><a href="{e(x.get("href") or "")}">{e(x.get("text") or "")}</a></li>'
                          for x in b.get("links") or [])  # fmt: skip
            label = e(b.get("text") or "")
            out.append(f'<section data-block="navigation" data-label="{label}"><ul>{lis}</ul></section>')
        elif t == "tabs":
            inner = "".join(f"<h3>{e(tab.get('label') or '')}</h3>"
                            + "".join(f"<p>{e(p)}</p>" for p in (tab.get("text") or "").split("\n\n") if p.strip())
                            for tab in b.get("tabs") or [])  # fmt: skip
            out.append(f'<section data-block="tabs">{inner}</section>')
        elif t == "callout":
            out.append(f'<aside data-block="callout"><p>{_rich(b)}</p></aside>')
        elif t == "quote":
            out.append(f"<blockquote><p>{_rich(b)}</p></blockquote>")
        elif t == "cta":
            out.append(f'<p data-block="cta"><a href="{e(b.get("href") or "")}">{e(b.get("text") or "")}</a></p>')
        elif t == "image":
            alt, caption = e(b.get("alt") or ""), e(b.get("caption") or "")
            out.append(f'<figure data-block="image" data-asset="{int(b.get("asset") or 0)}" data-alt="{alt}">'
                       f'<img src="/api/ai-generator/media/{int(b.get("asset") or 0)}/file/" alt="{alt}">'
                       + (f"<figcaption>{caption}</figcaption>" if caption else "") + "</figure>")  # fmt: skip
        elif t == "button":
            variant = "secondary" if b.get("variant") == "secondary" else "primary"
            out.append(f'<p data-block="button" data-variant="{variant}"><a href="{e(b.get("href") or "")}">'
                       f'{e(b.get("text") or "")}</a></p>')  # fmt: skip
        elif t == "card":
            inner = (f"<h3>{e(b['heading'])}</h3>" if b.get("heading") else "") + f"<p>{e(b.get('text') or '')}</p>"
            out.append(f'<aside data-block="card" data-href="{e(b.get("href") or "")}" '
                       f'data-link="{e(b.get("link_text") or "")}">{inner}</aside>')  # fmt: skip
        elif t == "divider":
            out.append(f'<hr data-block="{"divider" if b.get("line", True) else "space"}">')
        elif t == "table":
            header, trs = bool(b.get("header")), ""
            for i, row in enumerate(b.get("rows") or []):
                tag = "th" if header and i == 0 else "td"
                trs += "<tr>" + "".join(f"<{tag}>{e(x)}</{tag}>" for x in row) + "</tr>"
            head = ' data-header="true"' if b.get("header") else ""
            out.append(f'<table data-block="table"{head} data-caption="{e(b.get("text") or "")}">{trs}</table>')
        elif t == "section":  # the Visual Editor's container: its blocks inside, the layout stays on the block
            out.append(f'<section data-block="section">{to_html(b.get("children") or [])}</section>')
    return "\n".join(out)


def _inline(page: str, node: Node) -> tuple[str, str]:
    """(plain text, inline html) of an element; the html is empty when it carries no formatting."""
    markup = clean(page[node.inner_start : node.inner_end], INLINE).strip()
    text = text_of(markup)
    return text, markup if "<" in markup else ""


def _with_html(block: dict, key: str, value: str) -> dict:
    if value:
        block[key] = value
    return block


def from_html(body: str) -> list[dict]:
    """The blocks of the editor's HTML (sanitised to the block vocabulary first; anything else is dropped)."""
    page = clean(body, AI_BODY)
    return _parse(page, parse(page).children)


def _parse(page: str, nodes, *, inside: bool = False) -> list[dict]:
    blocks: list[dict] = []
    for node in nodes:
        kind = node.attrs.get("data-block")
        if node.tag in ("h2", "h3", "h4"):
            if text := node.text():
                blocks.append({"type": "heading", "level": int(node.tag[1]), "text": text})
        elif node.tag == "p" and kind == "button":
            link = node.find("a")
            if link is not None and link.attrs.get("href") and link.text():
                variant = "secondary" if node.attrs.get("data-variant") == "secondary" else "primary"
                blocks.append({"type": "button", "text": link.text(), "href": link.attrs["href"], "variant": variant})
        elif node.tag == "aside" and kind == "card":
            heading, para = node.find("h3"), node.find("p")
            card = {"type": "card", "heading": heading.text() if heading is not None else "",
                    "text": para.text() if para is not None else "", "href": node.attrs.get("data-href") or "",
                    "link_text": node.attrs.get("data-link") or ""}  # fmt: skip
            blocks.append(card)
        elif node.tag == "hr" and kind in ("divider", "space"):
            blocks.append({"type": "divider", "line": kind == "divider"})
        elif node.tag == "table" and kind == "table":
            rows = [[c.text() for c in tr.children if c.tag in ("th", "td")] for tr in _rows_of(node)]
            rows = [r for r in rows if r]
            if rows and len({len(r) for r in rows}) == 1:
                blocks.append({"type": "table", "text": node.attrs.get("data-caption") or "", "rows": rows,
                               "header": node.attrs.get("data-header") == "true"})  # fmt: skip
        elif node.tag == "p" and kind == "link":
            link = node.find("a")
            if link is not None and link.attrs.get("href") and link.text():
                blocks.append({"type": "link", "text": link.text(), "href": link.attrs["href"],
                               "rel": node.attrs.get("data-rel") or ""})  # fmt: skip
        elif node.tag == "p" and kind == "icon":
            if node.attrs.get("data-icon"):
                blocks.append({"type": "icon", "icon": node.attrs["data-icon"], "text": node.text(),
                               "size": node.attrs.get("data-size") or "md"})  # fmt: skip
        elif node.tag == "section" and kind == "navigation":
            anchors = [li.find("a") for ul in node.children if ul.tag == "ul" for li in ul.children if li.tag == "li"]
            links = [{"text": a.text(), "href": a.attrs.get("href") or ""} for a in anchors if a and a.text()]
            if links:
                blocks.append({"type": "navigation", "text": node.attrs.get("data-label") or "", "links": links})
        elif node.tag == "p" and kind == "cta":
            link = node.find("a")
            if link is not None and link.attrs.get("href") and link.text():
                blocks.append({"type": "cta", "text": link.text(), "href": link.attrs["href"]})
        elif node.tag == "p":
            text, markup = _inline(page, node)
            if text:
                blocks.append(_with_html({"type": "paragraph", "text": text}, "html", markup))
        elif node.tag in ("ul", "ol"):
            pairs = [_inline(page, li) for li in node.children if li.tag == "li"]
            pairs = [p for p in pairs if p[0]]
            if pairs:
                block = {"type": "list", "text": "", "items": [t for t, _ in pairs]}
                if node.tag == "ol":
                    block["ordered"] = True
                if any(m for _, m in pairs):
                    block["items_html"] = [m for _, m in pairs]
                blocks.append(block)
        elif node.tag == "figure" and kind == "image":
            asset = node.attrs.get("data-asset") or ""
            if asset.isdigit():
                caption = node.find("figcaption")
                blocks.append({"type": "image", "asset": int(asset), "alt": node.attrs.get("data-alt") or "",
                               "caption": caption.text() if caption is not None else ""})  # fmt: skip
        elif node.tag == "section" and kind == "faq":
            blocks.append(_faq(page, node))
        elif node.tag == "section" and kind == "tabs":
            if tabs := _tabs(node):
                blocks.append(tabs)
        elif node.tag == "section" and kind == "section":
            children = _parse(page, node.children, inside=True)
            if inside:  # a section holds no section: its blocks take its place
                blocks += children
            else:
                blocks.append({"type": "section", "children": children})
        elif node.tag == "aside" and kind == "callout" or node.tag == "blockquote":
            p = node.find("p") or node
            text, markup = _inline(page, p)
            if text:
                kind_name = "callout" if node.tag == "aside" else "quote"
                blocks.append(_with_html({"type": kind_name, "text": text}, "html", markup))
    return blocks


def _rows_of(table: Node) -> list[Node]:
    """A table's rows, in or out of its thead / tbody."""
    out = []
    for child in table.children:
        if child.tag == "tr":
            out.append(child)
        elif child.tag in ("thead", "tbody"):
            out += [tr for tr in child.children if tr.tag == "tr"]
    return out


# what the Visual Editor keeps on a block, which the editor's HTML does not carry
VISUAL = ("id", "style", "component", "name")


def carry_visual(old: list[dict], new: list[dict]) -> list[dict]:
    """The blocks read back from the editor's HTML with each one's id and style from the block it was: unchanged
    blocks by their content, edited ones by their place among the changed (a block whose text changed keeps its
    style). A block that has no counterpart (added) has none; one that was removed takes its style with it."""
    from difflib import SequenceMatcher

    def sig(b):
        if b.get("type") == "section":
            return ("section", tuple(sig(c) for c in b.get("children") or []))
        return (b.get("type"), b.get("text"), tuple(b.get("items") or ()), str(b.get("qa") or ""), b.get("asset"),
                b.get("heading"), str(b.get("rows") or ""), str(b.get("tabs") or ""), str(b.get("links") or ""),
                b.get("icon"))  # fmt: skip

    out = [dict(b) for b in new]
    pairs = SequenceMatcher(None, [sig(b) for b in old], [sig(b) for b in new], autojunk=False).get_opcodes()
    for op, i1, i2, j1, j2 in pairs:
        if op not in ("equal", "replace"):
            continue
        for i, j in zip(range(i1, i2), range(j1, j2), strict=False):
            if op == "replace" and old[i].get("type") != new[j].get("type"):
                continue
            out[j].update({k: old[i][k] for k in VISUAL if k in old[i]})
            if new[j].get("type") == "section":  # its children: the same, one level down
                out[j]["children"] = carry_visual(old[i].get("children") or [], new[j].get("children") or [])
    return out


def sections(blocks: list[dict]) -> int:
    return sum(1 for b in blocks if b.get("type") == "section")


def _tabs(node: Node) -> dict | None:
    """Tabs: each heading a tab's label, the paragraphs after it its text. Fewer than two is not tabs (dropped)."""
    tabs: list[dict] = []
    for child in node.children:
        if child.tag in ("h2", "h3", "h4") and child.text():
            tabs.append({"label": child.text()[:60], "text": ""})
        elif child.tag == "p" and tabs and child.text():
            tabs[-1]["text"] = (tabs[-1]["text"] + "\n\n" + child.text()).strip()
    return {"type": "tabs", "tabs": tabs[:6]} if len(tabs) >= 2 else None


def _faq(page: str, node: Node) -> dict:
    block: dict = {"type": "faq", "text": "", "qa": []}
    if node.attrs.get("data-collapse") in ("all", "one"):
        block["collapse"] = node.attrs["data-collapse"]
    answers: list[list[tuple[str, str]]] = []  # per question: (text, html) of its paragraphs
    for child in node.children:
        if child.tag == "h2" and not block["qa"]:
            block["text"] = child.text()
        elif child.tag in ("h3", "h4") and child.text():
            block["qa"].append({"q": child.text(), "a": ""})
            answers.append([])
        elif child.tag == "p" and answers:
            if (part := _inline(page, child))[0]:
                answers[-1].append(part)
    for qa, parts in zip(block["qa"], answers, strict=True):
        qa["a"] = " ".join(t for t, _ in parts)
        if any(m for _, m in parts):
            qa["a_html"] = " ".join(m or e(t) for t, m in parts)
    return block
