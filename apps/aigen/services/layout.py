"""The translation of a designed page: one made in the Visual Editor (its sections and elements, their styles, its
components and images, formatted text) translated text by text, so the page in the other language is the same page.

A page the AI Generator wrote (plain blocks) is translated whole, as Claude writes a page (prompting.page_request:
it may follow its own keywords). A designed page would lose all that, so Claude gets only its texts, as segments,
under the contract and the prompt of a site's translation (apps.migration.translate: the "migration_translate"
prompt, formatting as numbered placeholders, a slug as a slug): every block, style, image and component stays the
source's, with new ids (a block's style class is named from its id), and only the words change. A text Claude left
out, or whose placeholders it lost, stays in the source language and is said in the revision's note.

A segment's id names the source revision and the prompt version it was asked with (r<rev>-v<version>-s<n>): the
answer is put back on that revision (an answer from a batch may come after the source changed).
"""

import json
import re

from django.conf import settings

from apps.builder.blockstyle import CONTAINER
from apps.builder.sanitize import text_of

from .. import prompts
from ..models import GeneratedPage, GenerationRun, PageRevision, PromptVersion
from ..providers import Request
from ..validation import BLOCK_TYPES

PURPOSE = "migration_translate"  # the segment contract's prompt (apps.migration.prompts)
SEGMENT_ID = re.compile(r"\Ar(\d+)-v(\d+)-s(\d+)\Z")
_LOST = {"style", "component", "name", "children", "html", "items_html", "collapse"}  # what a whole translation drops


def designed(content: dict) -> bool:
    """Whether a translation of the whole page would lose something of how it is made."""
    from apps.builder.blockstyle import walk

    return any(b.get("type") not in BLOCK_TYPES or _LOST & set(b) or any("a_html" in x for x in b.get("qa") or [])
               for b in walk(content.get("blocks") or []))  # fmt: skip


# --- the texts of a page --------------------------------------------------------------------------------------
def _spots(content: dict):
    """(path, kind) of every text of the page, in reading order: kind "text", "html" (inline markup, its plain twin
    beside it) or "slug". A path is a tuple of keys and indexes into the content."""
    for key in ("title", "summary", "meta_description"):
        if content.get(key):
            yield (key,), "text"
    if content.get("slug"):
        yield ("slug",), "slug"
    for i, m in enumerate(content.get("media") or []):
        for key in ("alt", "caption"):
            if m.get(key):
                yield ("media", i, key), "text"
    yield from _block_spots(content.get("blocks") or [], ("blocks",))
    for i, c in enumerate(content.get("claims") or []):
        if isinstance(c, dict) and c.get("claim"):
            yield ("claims", i, "claim"), "text"


def _rich(b: dict, at: tuple, plain: str, rich: str):
    if b.get(rich):
        yield (*at, rich), "html"
    elif b.get(plain):
        yield (*at, plain), "text"


def _block_spots(blocks: list[dict], at: tuple):
    for i, b in enumerate(blocks):
        here = (*at, i)
        if b.get("type") == CONTAINER:
            yield from _block_spots(b.get("children") or [], (*here, "children"))
            continue
        yield from _rich(b, here, "text", "html")
        for key in ("heading", "link_text", "alt", "caption"):
            if b.get(key):
                yield (*here, key), "text"
        rich = b.get("items_html") or []
        for j, item in enumerate(b.get("items") or []):
            if j < len(rich) and rich[j]:
                yield (*here, "items_html", j), "html"
            elif item:
                yield (*here, "items", j), "text"
        for j, x in enumerate(b.get("qa") or []):
            yield (*here, "qa", j, "q"), "text"
            yield from _rich(x, (*here, "qa", j), "a", "a_html")
        for r, row in enumerate(b.get("rows") or []):
            for c, cell in enumerate(row):
                if cell:
                    yield (*here, "rows", r, c), "text"
        for j, tab in enumerate(b.get("tabs") or []):
            yield (*here, "tabs", j, "label"), "text"
            if tab.get("text"):
                yield (*here, "tabs", j, "text"), "text"
        for j in range(len(b.get("links") or [])):
            yield (*here, "links", j, "text"), "text"


def words(content: dict) -> int:
    """How many words the page has to translate."""
    return sum(len(text_of(str(_get(content, path))).split()) for path, _ in _spots(content))


def _get(content, path):
    for key in path:
        content = content[key]
    return content


def _set(content, path, value) -> None:
    for key in path[:-1]:
        content = content[key]
    content[path[-1]] = value


TWIN = {"html": "text", "items_html": "items", "a_html": "a"}  # a rich field and the plain text beside it


def segments(content: dict, revision: int, version: int) -> list[dict]:
    """The page's texts as the segment contract's items: {id, kind, text}; formatting as placeholders."""
    from apps.migration.segments import fragment

    out = []
    for n, (path, kind) in enumerate(_spots(content)):
        text = _get(content, path)
        if kind == "html":
            text = fragment(text)[0]
            kind = "text"
        out.append({"id": f"r{revision}-v{version}-s{n}", "kind": kind, "text": text})
    return out


# --- asking and putting back ----------------------------------------------------------------------------------
def request(run: GenerationRun, page: GeneratedPage, source: PageRevision) -> Request:
    from apps.migration.translate import prompt_version

    version = prompt_version(PURPOSE)
    items = segments(source.content, source.pk, version.pk)
    values = {"source_lang": run.snapshot["spec"]["primary_locale"], "target_lang": page.locale,
              "site": run.site.domain.name, "glossary": f"- {run.snapshot['spec']['brand_name']} (keep as it is)",
              "segments": json.dumps(items, ensure_ascii=False)}  # fmt: skip
    return Request(kind=PURPOSE, model=run.snapshot["model"], system=prompts.fill(version.system, values),
                   prompt=prompts.fill(version.template, values), schema=_schema(),
                   max_tokens=settings.AIGEN_MAX_TOKENS, context={"lang": page.locale, "items": items})  # fmt: skip


def _schema() -> dict:
    from apps.migration.translate import SCHEMA

    return SCHEMA


def answered(data) -> bool:
    """Whether an answer is a designed page's texts (not a whole page)."""
    return isinstance(data, dict) and isinstance(data.get("segments"), list) and "blocks" not in data


def content_of(data: dict) -> tuple[dict | None, PromptVersion | None, list[str]]:
    """The answer put back on the source revision it was asked on: (content, the prompt version, texts left in the
    source language). (None, None, why) when the answer names no revision of ours."""
    from apps.migration.segments import fragment
    from apps.migration.translate import checked

    from .pages import fresh_ids

    answers, ids = {}, None
    for row in data["segments"]:
        m = SEGMENT_ID.match(str(row.get("id"))) if isinstance(row, dict) else None
        if m and (ids is None or m.group(1, 2) == ids):
            ids = m.group(1, 2)
            answers[int(m.group(3))] = row.get("text")
    revision = PageRevision.objects.filter(pk=int(ids[0])).first() if ids else None
    if revision is None:
        return None, None, ["The answer names no page revision to translate"]
    content = json.loads(json.dumps(revision.content))  # a copy to write the translation into
    missing = []
    for n, (path, kind) in enumerate(_spots(revision.content)):
        source = _get(revision.content, path)
        if kind == "html":
            text, back = fragment(source)
            new = back(checked("text", text, answers.get(n)))
        else:
            text, new = source, checked(kind, source, answers.get(n))
        if new is None:
            missing.append(text[:80])
            continue
        _set(content, path, new)
        if kind == "html":  # the plain text beside a rich field
            twin = (*path[:-1], TWIN[path[-1]]) if path[-1] in TWIN else (*path[:-2], TWIN[path[-2]], path[-1])
            _set(content, twin, text_of(new))
    content["blocks"] = fresh_ids(content.get("blocks") or [])
    return content, PromptVersion.objects.filter(pk=int(ids[1])).first(), missing
