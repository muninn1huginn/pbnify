"""An AI page's blocks as the editor's HTML, and back.

The editor works on HTML; an AI page is typed blocks (apps.aigen: heading, paragraph, list, faq, callout, quote,
cta) that the site builder renders. Blocks with no plain-HTML form are wrapped for the editor only:

    faq      <section data-block="faq"><h2>title</h2><h3>question</h3><p>answer</p>…</section>
    callout  <aside data-block="callout"><p>text</p></aside>
    cta      <p data-block="cta"><a href="/path/">label</a></p>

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
            out.append(f'<section data-block="faq">{inner}</section>')
        elif t == "callout":
            out.append(f'<aside data-block="callout"><p>{_rich(b)}</p></aside>')
        elif t == "quote":
            out.append(f"<blockquote><p>{_rich(b)}</p></blockquote>")
        elif t == "cta":
            out.append(f'<p data-block="cta"><a href="{e(b.get("href") or "")}">{e(b.get("text") or "")}</a></p>')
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
    root = parse(page)
    blocks: list[dict] = []
    for node in root.children:
        kind = node.attrs.get("data-block")
        if node.tag in ("h2", "h3", "h4"):
            if text := node.text():
                blocks.append({"type": "heading", "level": int(node.tag[1]), "text": text})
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
        elif node.tag == "section" and kind == "faq":
            blocks.append(_faq(page, node))
        elif node.tag == "aside" and kind == "callout" or node.tag == "blockquote":
            p = node.find("p") or node
            text, markup = _inline(page, p)
            if text:
                kind_name = "callout" if node.tag == "aside" else "quote"
                blocks.append(_with_html({"type": kind_name, "text": text}, "html", markup))
    return blocks


def _faq(page: str, node: Node) -> dict:
    block: dict = {"type": "faq", "text": "", "qa": []}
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
