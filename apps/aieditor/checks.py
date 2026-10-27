"""Quality gates of a proposal, before anyone may apply it (docs/AI_SITE_EDITOR_IMPLEMENTATION_PLAN.md, section 4).

    blocker   the page would be refused or broken: Apply is not offered
    warning   the reviewer should look: facts or contacts gone or new, links gone, headings changed
    info      what a search result would show badly, how much changed

The checks read the text, never trust it: a figure Claude added that the operator did not give is a warning, since
the editor never adds facts on its own.
"""

import re

from django.core.exceptions import ValidationError

from apps.builder.dom import parse
from apps.builder.sanitize import text_of
from apps.cms.document import seo_notes

# Facts a page states that an edit must not lose or invent: e-mail addresses, web addresses, phone numbers,
# prices and other figures of two digits or more (a year, an amount, a percentage).
FACTS = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"  # e-mail
    r"|https?://[^\s<>\"']+"  # web address
    r"|\+?\d[\d ()-]{7,}\d"  # phone
    r"|\d+(?:[.,]\d+)*\s?%?",  # figure
    re.U,
)


def _facts(text: str) -> set[str]:
    return {" ".join(m.group(0).split()).rstrip(".,") for m in FACTS.finditer(text) if len(m.group(0).strip()) >= 2}


def _links(body: str) -> set[str]:
    return {a.attrs.get("href", "") for a in parse(body).find_all("a") if a.attrs.get("href")}


IMAGES = re.compile(r'<figure[^>]*\bdata-block="image"[^>]*\bdata-asset="(\d+)"')


def _images(body: str) -> list[str]:
    return sorted(IMAGES.findall(body or ""))


def _headings(body: str, tag: str) -> int:
    return len(parse(body).find_all(tag))


def _row(level: str, message: str) -> dict:
    return {"level": level, "message": message}


def gate(base: dict, proposed: dict, *, normalize, prompt: str, ai_warnings: list[str]) -> tuple[dict, list[dict]]:
    """(the proposal as a save would store it, the checks). `normalize`: the content source's (it raises what a save
    would refuse)."""
    out: list[dict] = []
    try:
        proposed = normalize(proposed)
    except ValidationError as exc:
        return proposed, [_row("blocker", m) for m in exc.messages]
    if proposed == normalize(base):
        out.append(_row("blocker", "The proposal changes nothing a reader would see"))

    old_text = " ".join([base.get("title", ""), base.get("description", ""), text_of(base.get("body", ""))])
    new_text = " ".join([proposed["title"], proposed["description"], text_of(proposed["body"])])
    asked = _facts(prompt)
    gone = sorted(_facts(old_text) - _facts(new_text) - asked)
    came = sorted(_facts(new_text) - _facts(old_text) - asked)
    if gone:
        out.append(_row("warning", f"Facts or contacts of the page are gone: {', '.join(gone[:12])}"))
    if came:
        out.append(_row("warning", f"New figures or contacts nobody gave: check them: {', '.join(came[:12])}"))

    links_gone = sorted(_links(base.get("body", "")) - _links(proposed["body"]))
    links_new = sorted(_links(proposed["body"]) - _links(base.get("body", "")))
    if links_gone:
        out.append(_row("warning", f"Links taken out: {', '.join(links_gone[:12])}"))
    if links_new:
        out.append(_row("warning", f"New links: {', '.join(links_new[:12])}"))
    # images are chosen from the site's library by a person, never by the AI (it may keep or take one out)
    images_before, images_after = _images(base.get("body", "")), _images(proposed["body"])
    if set(images_after) - set(images_before) or len(images_after) > len(images_before):
        out.append(_row("blocker", "The proposal adds or replaces an image: images are chosen from the site's "
                                   "library in the Visual Editor, not by the AI"))  # fmt: skip
    elif len(images_after) < len(images_before):
        out.append(_row("warning", f"{len(images_before) - len(images_after)} image(s) taken out"))
    h1_before, h1_after = _headings(base.get("body", ""), "h1"), _headings(proposed["body"], "h1")
    if h1_before and not h1_after:
        out.append(_row("warning", "The page's main heading (h1) is gone"))
    if h1_after > 1 and h1_after > h1_before:
        out.append(_row("warning", f"The page has {h1_after} main headings (h1)"))

    out += [_row("warning", f"Claude: {w}") for w in ai_warnings]
    out += [_row("info", n) for n in seo_notes(proposed)]
    return proposed, out
