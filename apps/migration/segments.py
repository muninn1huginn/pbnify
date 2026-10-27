"""What a translation translates: a page's text as segments, a whole block at a time, and the way back.

A block is an element whose text is all in inline markup (a paragraph with a link and a bold word, a heading, a
list item, a button): it is translated as one sentence, its inline tags as numbered placeholders —
`Read <1>our menu</1> today<2/>` — so the translation can move them where its own word order needs them, and the
tags come back exactly as they were (their attributes untouched). Text sitting among block children is a segment of
its own. The attributes people read (alt, title, aria-label, placeholder), the title, the meta description and Open
Graph / Twitter text, and JSON-LD text are plain segments.

A translation that loses or invents a placeholder is not used: the block keeps its text and is reported untranslated.
Applying is a splice of the original (apps.builder.dom): only translated blocks are rewritten.
"""

import hashlib
import html as htmllib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from apps.builder.dom import Edits, Node, parse

from .transform import LD_URL_KEYS, META_TEXT, TEXT_ATTRS

SKIP = {"script", "style", "noscript", "template", "svg", "textarea", "code", "pre", "kbd", "samp", "var"}
INLINE = {"a", "abbr", "b", "bdi", "bdo", "br", "cite", "data", "dfn", "em", "font", "i", "img", "label", "mark",
          "q", "s", "small", "span", "strong", "sub", "sup", "time", "u", "wbr"}  # fmt: skip
VOID_INLINE = {"br", "img", "wbr"}
LD_TEXT_KEYS = {"name", "description", "headline", "alternativeheadline", "text", "caption", "slogan", "abstract"}
PLACEHOLDER = re.compile(r"<(/?)(\d+)(/?)>")
SPACE = re.compile(r"\s+")
WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)


def key_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def worth(text: str) -> bool:
    """Has a word to translate (not a number, a sign, a placeholder alone)."""
    return bool(WORD.search(PLACEHOLDER.sub(" ", text)))


@dataclass
class Block:
    node: Node
    text: str  # with placeholders
    tags: dict  # placeholder number -> the inline element it stands for


def _no_translate(node: Node) -> bool:
    return node.attrs.get("translate") == "no" or "notranslate" in node.classes()


def _raw_text(src: str, offset: int) -> str:
    end = src.find("<", offset)
    return src[offset : len(src) if end == -1 else end]


def _encode(src: str, node: Node, tags: dict) -> str:
    """The inside of `node`: text as text, inline children as numbered placeholders."""
    items = [(o, "t", htmllib.unescape(_raw_text(src, o))) for o, _ in node.texts]
    items += [(c.start, "e", c) for c in node.children]
    out = []
    for _, kind, value in sorted(items, key=lambda i: i[0]):
        if kind == "t":
            out.append(value)
            continue
        child = value
        n = len(tags) + 1
        tags[n] = child
        if child.tag in VOID_INLINE:
            out.append(f"<{n}/>")
        else:
            out.append(f"<{n}>{_encode(src, child, tags)}</{n}>")
    return "".join(out)


def _is_block(node: Node) -> bool:
    return all(d.tag in INLINE and not _no_translate(d) for d in node.iter() if d is not node)


def blocks(src: str, tree: Node) -> tuple[list[Block], list[tuple[int, str]]]:
    """The page's blocks, and the text nodes left among block children (offset, text)."""
    found, loose = [], []

    def walk(node: Node):
        if node.tag in SKIP or _no_translate(node):
            return
        if node.tag != "#document" and node.tag not in INLINE and _is_block(node) and node.text():
            tags: dict = {}
            text = SPACE.sub(" ", _encode(src, node, tags)).strip()
            if worth(text):
                found.append(Block(node, text, tags))
            return
        for offset, data in node.texts:
            if data.strip() and worth(data):
                loose.append((offset, SPACE.sub(" ", htmllib.unescape(_raw_text(src, offset))).strip()))
        for child in node.children:
            walk(child)

    walk(tree)
    return found, loose


def _attr_texts(tree: Node, metadata: bool) -> list[tuple[Node, str, str]]:
    out = []
    for node in tree.iter():
        if any(a.tag in SKIP or _no_translate(a) for a in (node, *node.ancestors()) if a.tag != "#document"):
            continue
        for name in TEXT_ATTRS:
            if worth(node.attrs.get(name, "")):
                out.append((node, name, node.attrs[name]))
        if metadata and node.tag == "meta" and worth(node.attrs.get("content", "")):
            if META_TEXT.match(node.attrs.get("property") or node.attrs.get("name") or ""):
                out.append((node, "content", node.attrs["content"]))
    return out


def _ld_nodes(tree: Node) -> list[Node]:
    return [n for n in tree.iter() if n.tag == "script" and n.attrs.get("type", "").lower() == "application/ld+json"]


def _ld_walk(value, fn, key=""):
    if isinstance(value, dict):
        return {k: _ld_walk(v, fn, k.lower()) for k, v in value.items()}
    if isinstance(value, list):
        return [_ld_walk(v, fn, key) for v in value]
    if isinstance(value, str) and key in LD_TEXT_KEYS and key not in LD_URL_KEYS:
        return fn(value)
    return value


def page_segments(src: str, *, metadata: bool = True) -> list[str]:
    """Every distinct text of the page to translate, in page order."""
    tree = parse(src)
    found, loose = blocks(src, tree)
    texts = [b.text for b in found] + [t for _, t in loose] + [v for _, _, v in _attr_texts(tree, metadata)]
    if metadata:
        for node in _ld_nodes(tree):
            try:
                _ld_walk(json.loads(src[node.inner_start : node.inner_end]), lambda v: texts.append(v) or v)
            except ValueError:
                pass
    return list(dict.fromkeys(t for t in texts if worth(t)))


def same_placeholders(source: str, translated: str) -> bool:
    """The translation keeps every placeholder once, opening before closing: else it is not used."""

    def marks(text):
        return sorted(m.group(0) for m in PLACEHOLDER.finditer(text))

    if marks(source) != marks(translated):
        return False
    open_ = []
    for m in PLACEHOLDER.finditer(translated):
        closing, n, void = m.group(1), m.group(2), m.group(3)
        if void:
            continue
        if not closing:
            open_.append(n)
        elif not open_ or open_.pop() != n:
            return False
    return not open_


def with_attrs(tag: str, values: dict[str, str]) -> str:
    """A start tag's source with these attributes set (the rest of the tag as it was)."""
    for name, value in values.items():
        pattern = re.compile(rf"""(\s{re.escape(name)}\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
        quoted = htmllib.escape(value, quote=True)
        if pattern.search(tag):
            tag = pattern.sub(lambda m, q=quoted: f'{m.group(1)}"{q}"', tag, count=1)
        else:
            close = len(tag) - (2 if tag.endswith("/>") else 1)
            tag = f'{tag[:close].rstrip()} {name}="{quoted}"{tag[close:]}'
    return tag


def _decode(src: str, translated: str, tags: dict, start_tags: dict) -> str:
    out, pos = [], 0
    for m in PLACEHOLDER.finditer(translated):
        node = tags[int(m.group(2))]
        out.append(htmllib.escape(translated[pos : m.start()], quote=False))
        out.append(f"</{node.tag}>" if m.group(1) else start_tags.get(id(node), src[node.start : node.inner_start]))
        pos = m.end()
    out.append(htmllib.escape(translated[pos:], quote=False))
    return "".join(out)


def usable(block: Block, translated: str | None) -> bool:
    """A translation that keeps the block's placeholders, and only those."""
    if not translated or not same_placeholders(block.text, translated):
        return False
    return all(int(m.group(2)) in block.tags for m in PLACEHOLDER.finditer(translated))


def fragment(markup: str) -> tuple[str, Callable[[str | None], str | None]]:
    """A fragment of inline markup (a rich text field: a link, a bold word) as one segment, and the way back: a
    translation as the fragment again, its tags as they were (None when it does not keep the placeholders)."""
    src = f"<p>{markup}</p>"
    node = parse(src).find("p")
    tags: dict = {}
    block = Block(node, SPACE.sub(" ", _encode(src, node, tags)).strip(), tags)
    return block.text, lambda translated: _decode(src, translated, tags, {}) if usable(block, translated) else None


def apply_translations(src: str, translations: dict[str, str], *, lang: str = "", metadata: bool = True):
    """The page with every segment that has a translation replaced: (html, translated, untranslated). `lang`: the
    page's <html lang> set to it (an absent one added)."""
    tree = parse(src)
    edits = Edits(src)
    done, missing = 0, []
    attrs: dict[int, tuple[Node, dict]] = {}
    for node, name, value in _attr_texts(tree, metadata):
        if new := translations.get(value):
            attrs.setdefault(id(node), (node, {}))[1][name] = new
            done += 1
        else:
            missing.append(value)
    if lang and (root := tree.find("html")) is not None:
        attrs.setdefault(id(root), (root, {}))[1]["lang"] = lang
    start_tags = {k: with_attrs(src[n.start : n.inner_start], v) for k, (n, v) in attrs.items()}
    found, loose = blocks(src, tree)
    for block in found:
        new = translations.get(block.text)
        if usable(block, new):
            edits.set_inner(block.node, _decode(src, new, block.tags, start_tags))
            for node in block.tags.values():  # their start tags are inside the block's new text
                start_tags.pop(id(node), None)
            done += 1
        else:
            missing.append(block.text)
    for offset, text in loose:
        new = translations.get(text)
        if new and not PLACEHOLDER.search(new):
            end = src.find("<", offset)
            edits.replace(offset, len(src) if end == -1 else end, htmllib.escape(new, quote=False))
            done += 1
        else:
            missing.append(text)
    for key, tag in start_tags.items():
        node = attrs[key][0]
        edits.replace(node.start, node.inner_start, tag)
    if metadata:
        for node in _ld_nodes(tree):
            raw = src[node.inner_start : node.inner_end]
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            new = _ld_walk(data, lambda v: translations.get(v, v))
            if new != data:
                pretty = "\n" in raw.strip()  # the source's own layout
                text = json.dumps(new, ensure_ascii=False, indent=2 if pretty else None,
                                  separators=None if pretty else (",", ":"))  # fmt: skip
                edits.replace(node.inner_start, node.inner_end, text.replace("</", "<\\/"))
    return (edits.apply() if edits.spans else src), done, list(dict.fromkeys(missing))
