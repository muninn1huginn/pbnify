"""An HTML tree that remembers where each element is in the source, and edits made as splices of that source.

Re-serialising a parsed page rewrites all of it (attribute quotes, entities, whitespace): a restored archive
would come back different everywhere and the diff would hide the one block that was added. Here a page is only
read through the parser; an edit replaces a span of the original text, so everything else stays byte for byte.

The tree is forgiving the way browsers are where it matters for finding content: void elements have no end,
an unclosed <p> or <li> ends where the next block starts, and a stray end tag closes what it matches.
"""

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
RAW = {"script", "style", "template", "noscript", "svg", "textarea", "title"}
BLOCKS = {"address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset", "figure", "footer",
          "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "main", "nav", "ol", "p", "pre", "section",
          "table", "ul"}  # fmt: skip
CLOSED_BY_BLOCK = {"p"}
SIBLING_CLOSES = {"li": {"li"}, "dt": {"dt", "dd"}, "dd": {"dt", "dd"}, "tr": {"tr"}, "td": {"td", "th", "tr"},
                  "th": {"td", "th", "tr"}, "option": {"option"}}  # fmt: skip
SPACE = re.compile(r"\s+")


@dataclass(eq=False)
class Node:
    tag: str
    attrs: dict[str, str]
    start: int  # the "<" of the start tag
    inner_start: int  # just after the start tag's ">"
    inner_end: int = -1  # the "<" of the end tag (or where the element ended)
    end: int = -1  # just after the end tag
    parent: "Node | None" = None
    children: list["Node"] = field(default_factory=list)
    texts: list[tuple[int, str]] = field(default_factory=list)  # (offset, text) directly inside
    _text: str | None = field(default=None, repr=False)  # the tree never changes once parsed

    def __repr__(self):
        return f"<{self.tag} {self.start}:{self.end}>"

    @property
    def cls(self) -> str:
        return self.attrs.get("class", "")

    def classes(self) -> set[str]:
        return set(self.cls.split())

    def iter(self):
        """This element and every element inside it, in document order."""
        yield self
        for child in self.children:
            yield from child.iter()

    def find_all(self, *tags: str) -> list["Node"]:
        return [n for n in self.iter() if n.tag in tags and n is not self]

    def find(self, *tags: str) -> "Node | None":
        return next(iter(self.find_all(*tags)), None)

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def contains(self, other: "Node") -> bool:
        return other is self or self in other.ancestors()

    def text(self) -> str:
        """Visible text, whitespace collapsed (script, style and the like left out)."""
        if self._text is None:
            self._text = self._collect()
        return self._text

    def _collect(self) -> str:
        if self.tag in RAW and self.tag != "title":
            return ""
        parts: list[tuple[int, str]] = list(self.texts)
        for child in self.children:
            t = child.text()
            if t:
                parts.append((child.start, t))
        parts.sort(key=lambda p: p[0])
        return SPACE.sub(" ", " ".join(p[1] for p in parts)).strip()

    def words(self) -> int:
        return len(self.text().split())

    def source(self, page: str) -> str:
        return page[self.start : self.end]


class _Builder(HTMLParser):
    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.src = text
        self.line_starts = [0] + [m.end() for m in re.finditer(r"\n", text)]
        self.root = Node("#document", {}, 0, 0)
        self.stack = [self.root]

    def at(self) -> int:
        line, col = self.getpos()
        return self.line_starts[line - 1] + col

    def _close(self, node: Node, at: int, end: int) -> None:
        while self.stack[-1] is not node:
            dangling = self.stack.pop()
            dangling.inner_end = dangling.end = at
        self.stack.pop()
        node.inner_end, node.end = at, end

    def handle_starttag(self, tag, attrs):
        at = self.at()
        raw = self.get_starttag_text() or ""
        top = self.stack[-1]
        if top.tag in CLOSED_BY_BLOCK and tag in BLOCKS:
            self._close(top, at, at)
        elif tag in SIBLING_CLOSES.get(self.stack[-1].tag, ()):
            self._close(self.stack[-1], at, at)
        parent = self.stack[-1]
        node = Node(tag, {k: v or "" for k, v in attrs}, at, at + len(raw), parent=parent)
        parent.children.append(node)
        if tag in VOID or raw.endswith("/>"):
            node.inner_end = node.end = at + len(raw)
        else:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        at = self.at()
        raw = self.get_starttag_text() or ""
        parent = self.stack[-1]
        node = Node(tag, {k: v or "" for k, v in attrs}, at, at + len(raw), at + len(raw), at + len(raw), parent)
        parent.children.append(node)

    def handle_endtag(self, tag):
        at = self.at()
        close = self.src.find(">", at)
        end = close + 1 if close != -1 else len(self.src)
        for node in reversed(self.stack[1:]):
            if node.tag == tag:
                self._close(node, at, end)
                return
        # a stray end tag closes nothing

    def handle_data(self, data):
        if data.strip():
            self.stack[-1].texts.append((self.at(), data))

    def finish(self) -> Node:
        self.close()
        while len(self.stack) > 1:
            node = self.stack.pop()
            node.inner_end = node.end = len(self.src)
        self.root.inner_end = self.root.end = len(self.src)
        return self.root


def parse(text: str) -> Node:
    builder = _Builder(text)
    builder.feed(text)
    return builder.finish()


class Edits:
    """Splices of one source text, applied together. Spans may not overlap (an insert is an empty span)."""

    def __init__(self, text: str):
        self.text = text
        self.spans: list[tuple[int, int, str]] = []

    def replace(self, start: int, end: int, new: str) -> None:
        for s, e, _ in self.spans:
            if start < e and s < end:
                raise ValueError(f"Overlapping edits at {start}:{end} and {s}:{e}")
        self.spans.append((start, end, new))

    def insert(self, at: int, new: str) -> None:
        self.spans.append((at, at, new))

    def remove(self, node: Node) -> None:
        self.replace(node.start, node.end, "")

    def set_inner(self, node: Node, new: str) -> None:
        self.replace(node.inner_start, node.inner_end, new)

    def set_attr(self, node: Node, name: str, value: str) -> None:
        """Rewrite the start tag with this attribute set (the rest of the tag as it was)."""
        tag = self.text[node.start : node.inner_start]
        quoted = html.escape(value, quote=True)
        pattern = re.compile(rf"""(\s{re.escape(name)}\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
        if pattern.search(tag):
            new = pattern.sub(lambda m: f'{m.group(1)}"{quoted}"', tag, count=1)
        else:
            close = len(tag) - (2 if tag.endswith("/>") else 1)
            new = f'{tag[:close].rstrip()} {name}="{quoted}"{tag[close:]}'
        self.replace(node.start, node.inner_start, new)

    def apply(self) -> str:
        out, pos = [], 0
        for start, end, new in sorted(self.spans, key=lambda s: (s[0], s[1])):
            out.append(self.text[pos:start])
            out.append(new)
            pos = end
        out.append(self.text[pos:])
        return "".join(out)


def attr(value: str) -> str:
    return html.escape(value, quote=True)


def class_attr(value: str) -> str:
    return f' class="{attr(value)}"' if value else ""
