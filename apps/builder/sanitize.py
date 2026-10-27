"""HTML from people, reduced to what a policy allows: the markup the Content editor saves, the inline formatting
of AI page blocks. Nothing is passed through: the output is written here, tag by tag, from what was parsed.

    clean(html, PAGE)     the text of a restored page (classes, ids, tables, images kept; scripts, forms gone)
    clean(html, INLINE)   inline formatting only: bold, italic, links, line breaks
    text_of(html)         the visible text, whitespace collapsed

Dropped with their content: scripts, styles, frames, forms and the like. Unknown tags are unwrapped (their text
stays). Event handlers, javascript: and data: URLs (bar small inline images) never survive, and no attribute
may carry a mark of the platform or of the editor (ProseMirror classes, a table's resize widths): a public page
never shows how it was made.
"""

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from .icons import ICONS

VOID = {"br", "hr", "img", "wbr"}
DROP = {"script", "style", "iframe", "frame", "frameset", "object", "embed", "applet", "form", "input", "button",
        "select", "option", "textarea", "noscript", "template", "svg", "math", "link", "meta", "base", "head",
        "title", "audio", "video", "source", "track", "canvas", "map", "area", "dialog"}  # fmt: skip
URL_ATTRS = {"href", "src", "cite"}
SAFE_SCHEMES = ("http:", "https:", "mailto:", "tel:")
DATA_IMAGE = re.compile(r"^data:image/(png|gif|jpe?g|webp);base64,[a-z0-9+/=\s]+$", re.I)
UNSAFE_STYLE = re.compile(r"url\s*\(|expression\s*\(|javascript:|behavior\s*:|@import|-moz-binding", re.I)
PLATFORM = re.compile(r"pbnify|data-lp", re.I)
# What an editor leaves in its HTML (ProseMirror view classes, a table's resize widths): never part of a page.
EDITOR_CLASS = re.compile(r"^(prosemirror|tiptap|selectedcell|column-resize|resize-cursor)", re.I)
EDITOR_STYLE = re.compile(r"^\s*min-width:\s*\d+px;?\s*$", re.I)
SPACE = re.compile(r"\s+")
TEXT_BREAKS = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "blockquote",
               "section", "article", "aside", "figure", "figcaption", "dt", "dd", "pre", "hr", "table"}  # fmt: skip


@dataclass(frozen=True)
class Policy:
    tags: dict[str, frozenset[str]]  # tag → its own allowed attributes
    global_attrs: frozenset[str] = frozenset()
    rename: dict[str, str] = field(default_factory=dict)  # b → strong
    data_attrs: bool = False  # data-* (lazy images of restored sites); never data-lp*
    attr_values: dict[str, frozenset[str]] = field(default_factory=dict)  # "tag.attribute" → the only values


def _tags(spec: dict[str, str]) -> dict[str, frozenset[str]]:
    return {tag: frozenset(attrs.split()) for tag, attrs in spec.items()}


_HEADINGS = {f"h{n}": "" for n in range(1, 7)}
PAGE = Policy(
    tags=_tags({
        "a": "href title rel target name", "abbr": "", "b": "", "blockquote": "cite", "br": "", "caption": "",
        "cite": "", "code": "", "dd": "", "del": "", "div": "", "dl": "", "dt": "", "em": "", "figcaption": "",
        "figure": "", "hr": "", "i": "", "img": "src alt width height loading", "ins": "", "kbd": "", "li": "",
        "mark": "", "ol": "start type reversed", "p": "", "pre": "", "q": "cite", "s": "", "section": "",
        "article": "", "aside": "", "small": "", "span": "", "strong": "", "sub": "", "sup": "",
        "table": "border cellpadding cellspacing width", "tbody": "", "td": "colspan rowspan valign width",
        "tfoot": "", "th": "colspan rowspan scope valign width", "thead": "", "tr": "", "u": "", "ul": "",
        **_HEADINGS,
    }),
    global_attrs=frozenset({"class", "id", "style", "title", "lang", "dir", "align"}),
    data_attrs=True,
)  # fmt: skip

INLINE = Policy(
    tags=_tags({"strong": "", "em": "", "a": "href", "br": ""}),
    rename={"b": "strong", "i": "em"},
)

# The body of an AI page as the editor sends it: the block vocabulary (apps.cms.blocks) and inline formatting.
AI_BODY = Policy(
    tags=_tags({
        "h2": "", "h3": "", "h4": "", "p": "data-block data-variant data-rel data-icon data-size", "ul": "", "ol": "",
        "li": "", "blockquote": "", "section": "data-block data-collapse data-label",
        "aside": "data-block data-href data-link", "strong": "", "em": "", "a": "href", "br": "",
        "figure": "data-block data-asset data-alt", "img": "src alt", "figcaption": "",
        "hr": "data-block", "table": "data-block data-caption data-header", "thead": "", "tbody": "", "tr": "",
        "th": "", "td": "",
    }),
    rename={"b": "strong", "i": "em", "h1": "h2", "h5": "h4", "h6": "h4"},
    attr_values={"p.data-block": frozenset({"cta", "button", "link", "icon"}),
                 "section.data-block": frozenset({"faq", "section", "tabs", "navigation"}),
                 "p.data-rel": frozenset({"nofollow", "sponsored", "ugc"}), "p.data-icon": frozenset(ICONS),
                 "p.data-size": frozenset({"sm", "md", "lg"}),
                 "aside.data-block": frozenset({"callout", "card"}), "figure.data-block": frozenset({"image"}),
                 "hr.data-block": frozenset({"divider", "space"}), "table.data-block": frozenset({"table"}),
                 "p.data-variant": frozenset({"primary", "secondary"}), "table.data-header": frozenset({"true"}),
                 "section.data-collapse": frozenset({"all", "one"})},
)  # fmt: skip


def safe_url(value: str, *, image: bool = False) -> bool:
    """A link or image address a page may carry: http(s), mail, phone, or a path of the site itself."""
    url = SPACE.sub("", value or "")  # "java\tscript:" is javascript: to a browser
    lowered = url.lower()
    if not url:
        return False
    if image and DATA_IMAGE.match(value.strip()):
        return True
    scheme = re.match(r"^([a-z][a-z0-9+.-]*):", lowered)
    return scheme is None or lowered.startswith(SAFE_SCHEMES)


class _Cleaner(HTMLParser):
    def __init__(self, policy: Policy):
        super().__init__(convert_charrefs=True)
        self.policy = policy
        self.out: list[str] = []
        self.open: list[str] = []  # tags written and not yet closed
        self.dropping: list[str] = []  # a dropped element we are inside, with its nested namesakes

    def _attrs(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        p, kept = self.policy, []
        allowed = p.tags.get(tag, frozenset()) | p.global_attrs
        for name, value in attrs:
            name, value = name.lower(), value or ""
            if name.startswith("on") or PLATFORM.search(name) or PLATFORM.search(value):
                continue
            if name not in allowed and not (p.data_attrs and name.startswith("data-")):
                continue
            if (only := p.attr_values.get(f"{tag}.{name}")) is not None and value not in only:
                continue
            if name in URL_ATTRS and not safe_url(value, image=tag == "img"):
                continue
            if name == "style" and UNSAFE_STYLE.search(value):
                continue
            if name == "target" and value not in ("_blank", "_self"):
                continue
            if name == "class":
                value = " ".join(c for c in value.split() if not EDITOR_CLASS.match(c))
                if not value:
                    continue
            if name == "style" and EDITOR_STYLE.match(value):
                continue
            kept.append(f' {name}="{html.escape(value, quote=True)}"')
        return "".join(kept)

    def handle_starttag(self, tag, attrs):
        if self.dropping:
            if tag == self.dropping[-1] and tag not in VOID:
                self.dropping.append(tag)
            return
        if tag in DROP:
            if tag not in VOID and tag not in ("meta", "link", "base", "source", "track", "area", "input"):
                self.dropping.append(tag)
            return
        tag = self.policy.rename.get(tag, tag)
        if tag not in self.policy.tags:
            return  # unwrapped: its children are still read
        if tag == "img" and not any(n == "src" and safe_url(v or "", image=True) for n, v in attrs):
            return  # an image without a usable address is nothing
        self.out.append(f"<{tag}{self._attrs(tag, attrs)}>")
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        tag = self.policy.rename.get(tag, tag)
        if tag not in VOID and self.open and self.open[-1] == tag:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.dropping:
            if tag == self.dropping[-1]:
                self.dropping.pop()
            return
        tag = self.policy.rename.get(tag, tag)
        if tag in VOID or tag not in self.open:
            return  # a stray end tag closes nothing
        while self.open:
            last = self.open.pop()
            self.out.append(f"</{last}>")
            if last == tag:
                break

    def handle_data(self, data):
        if not self.dropping:
            self.out.append(html.escape(data, quote=False).replace("\u00a0", "&nbsp;"))  # as pages write it

    def result(self) -> str:
        self.close()
        while self.open:
            self.out.append(f"</{self.open.pop()}>")
        return "".join(self.out)


def clean(markup: str, policy: Policy) -> str:
    cleaner = _Cleaner(policy)
    cleaner.feed(markup or "")
    return cleaner.result()


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template"):
            self.skip += 1
        elif tag in TEXT_BREAKS:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template"):
            self.skip = max(0, self.skip - 1)
        elif tag in TEXT_BREAKS:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def text_of(markup: str) -> str:
    parser = _Text()
    parser.feed(markup or "")
    parser.close()
    return SPACE.sub(" ", "".join(parser.parts)).strip()
