"""A page's text as the engine reads and changes it, through the site's content source (apps.cms.sources): the
same revisions, the same check that nobody saved the page meanwhile, the same publishing as the Content editor.

    HtmlAdapter     restored and migrated sites: the page's text region (one piece), saved as a ContentRevision;
                    apps.cms.html.merge keeps every block the link is not in byte for byte
    BlocksAdapter   AI sites: each text of a block (a paragraph, a list item, an FAQ answer, a quote, a callout) is
                    a piece of inline markup; the link goes into that field only, so the blocks keep their ids,
                    styles, components and order, and the edit is an operator revision with its QA
                    (aigen.edit_page)

A site without a content source (a template site), and pages its source does not have (posts, pages made by Link
Placement), are read and proposed for, never changed.
"""

import copy
import html
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError

from apps.builder.sanitize import INLINE, clean, text_of
from apps.cms.sources import NoContent, source_for
from apps.sites.models import Site

from .insert import Unsafe

MAX_PAGES = 100_000


@dataclass
class PageText:
    path: str
    base: int | None  # the revision it was read at (None: a restored page as restored)
    pieces: list[tuple[str, str]]  # (id, inline or region HTML)
    status: str  # the source's: original, draft, published, unpublished
    data: dict = field(default_factory=dict)  # what the adapter needs to write it back


class HtmlAdapter:
    kind = "html"

    def __init__(self, source):
        self.source = source
        self.site = source.site

    def statuses(self) -> dict[str, str]:
        rows, _ = self.source.pages(limit=MAX_PAGES)
        return {r["path"]: r["status"] for r in rows}

    def open(self, path: str) -> PageText:
        page = self.source.open(path)
        base = page["revision"]["id"] if page["revision"] else None
        return PageText(path, base, [("body", page["document"]["body"])], page["status"],
                        {"document": page["document"]})  # fmt: skip

    def current(self, path: str) -> int | None:
        page = self.source.open(path)
        return page["revision"]["id"] if page["revision"] else None

    def document(self, text: PageText, pieces: dict[str, str]) -> dict:
        return {**text.data["document"], "body": pieces.get("body", text.data["document"]["body"])}

    def write(self, text: PageText, pieces: dict[str, str], user, note: str) -> int | None:
        saved = self.source.save(text.path, self.document(text, pieces), user, base=text.base, note=note)
        return saved["revision"]["id"] if saved["revision"] else None

    def restore(self, path: str, revision: int | None, user) -> int | None:
        page = self.source.revert(path, user) if revision is None else self.source.restore(path, revision, user)
        return page["revision"]["id"] if page["revision"] else None

    def build_problems(self, text: PageText, pieces: dict[str, str]) -> list[str]:
        return self.source.build_problems(text.path, self.document(text, pieces))


# the blocks whose text may take a link, and the field it is kept in
RICH = {"paragraph": "html", "quote": "html", "callout": "html"}


def _pieces(blocks: list[dict], prefix: str = ""):
    for i, b in enumerate(blocks):
        here, t = f"{prefix}{i}", b.get("type")
        if t == "section":
            yield from _pieces(b.get("children") or [], f"{here}/children/")
        elif t in RICH:
            if b.get("html"):
                yield f"{here}/html", b["html"]
            elif (b.get("text") or "").strip() and "\n\n" not in b["text"].strip():  # several paragraphs: not one
                yield f"{here}/html", clean(html.escape(b["text"], quote=False), INLINE)
        elif t == "list":
            rich = b.get("items_html") or []
            for j, item in enumerate(b.get("items") or []):
                value = rich[j] if j < len(rich) and rich[j] else clean(html.escape(item, quote=False), INLINE)
                yield f"{here}/items_html/{j}", value
        elif t == "faq":
            for j, qa in enumerate(b.get("qa") or []):
                value = qa.get("a_html") or clean(html.escape(qa.get("a") or "", quote=False), INLINE)
                if value:
                    yield f"{here}/qa/{j}", value


def _put(blocks: list[dict], piece: str, value: str) -> None:
    parts = piece.split("/")
    b = blocks[int(parts[0])]
    while parts[1] == "children":
        b, parts = b["children"][int(parts[2])], parts[2:]
    if parts[1] == "html":
        b["html"] = value
    elif parts[1] == "items_html":
        items = b.get("items") or []
        rich = list(b.get("items_html") or [])
        rich += [""] * (len(items) - len(rich))
        rich[int(parts[2])] = value
        b["items_html"] = rich
    elif parts[1] == "qa":
        b["qa"][int(parts[2])] = {**b["qa"][int(parts[2])], "a_html": value}


class BlocksAdapter:
    kind = "blocks"

    def __init__(self, source):
        self.source = source
        self.site = source.site
        self._rows: list[dict] | None = None
        self._pages = None

    def _generated(self, path: str):
        """The page at a path, from one listing of the site's pages (read again after a write)."""
        if self._pages is None:
            self._pages = self.source.generated_pages()
        if path not in self._pages:
            raise ValidationError(f"{path} is not a written page of this site")
        return self._pages[path]

    def _listed(self) -> list[dict]:
        if self._rows is None:
            self._rows = self.source.pages(limit=MAX_PAGES)[0]
        return self._rows

    def statuses(self) -> dict[str, str]:
        return {r["path"]: r["status"] for r in self._listed()}

    def page_types(self) -> dict[str, str]:
        return {r["path"]: r.get("page_type", "") for r in self._listed()}

    def keywords(self) -> dict[str, list[str]]:
        """Each page's SEO keywords (apps.seo.PageSeo), by path."""
        from apps.seo.models import PageSeo

        pages = self.source.generated_pages()
        seo = {s.page_id: s.keywords for s in PageSeo.objects.filter(page__in=pages.values())}
        return {path: [k["keyword"] for k in seo.get(p.pk) or [] if k.get("keyword")] for path, p in pages.items()}

    def open(self, path: str) -> PageText:
        page = self._generated(path)
        content = page.current_revision.content
        return PageText(path, page.current_revision_id, list(_pieces(content.get("blocks") or [])),
                        self.statuses().get(path, ""), {"page": page, "content": content})  # fmt: skip

    def current(self, path: str) -> int | None:
        return self.source.generated(path).current_revision_id  # asked fresh: what the page is now

    def content(self, text: PageText, pieces: dict[str, str]) -> dict:
        content = copy.deepcopy(text.data["content"])
        old = dict(text.pieces)
        for piece, value in pieces.items():
            cleaned = clean(value, INLINE)
            if " ".join(text_of(cleaned).split()) != " ".join(text_of(old[piece]).split()):
                raise Unsafe("the block's text would change")
            _put(content["blocks"], piece, cleaned)
        return content

    def write(self, text: PageText, pieces: dict[str, str], user, note: str) -> int | None:
        from apps.aigen.services import edit_page

        self._rows = self._pages = None
        return edit_page(text.data["page"], self.content(text, pieces), user, base_revision=text.base).pk

    def restore(self, path: str, revision: int | None, user) -> int | None:
        if revision is None:
            raise ValidationError("An AI page has no state before its first revision")
        self._rows = self._pages = None
        self.source.restore(path, revision, user)
        return self.current(path)

    def build_problems(self, text: PageText, pieces: dict[str, str]) -> list[str]:
        from apps.aigen.validation import check_content

        try:
            return check_content(self.content(text, pieces))
        except Unsafe as exc:
            return [str(exc)]


def adapter_for(site: Site):
    """The site's adapter, None when its pages cannot be changed (no content source)."""
    try:
        source = source_for(site)
    except NoContent:
        return None
    return BlocksAdapter(source) if source.capabilities.kind == "ai" else HtmlAdapter(source)
