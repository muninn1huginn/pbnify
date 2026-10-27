"""A restored or migrated site's own CSS: one stylesheet the operator writes in Content, added to every page after
the page's own styles, so a site of <font> and bgcolor gets a modern look without its markup being touched.

The restored archive is never written: the CSS is revisions here (models.SiteStylesheet), the published one is added
to every build of the site (apply, called with the content edits by apps.cms.overlay) and the draft to the Content
preview (inline). Nothing but what check() writes reaches a page:

    rules       selector { property: value; … }, and @media (…) { rules } one level deep
    properties  a list of presentational ones (PROPERTIES): no content, no behaviour
    values      words, numbers, colours, strings and a few functions (FUNCTIONS): no url(), so nothing is loaded
                from anywhere, no escapes, no expression()

The file has a name of the kind sites use (NAMES, chosen by the domain, never one the site has already) and its
link a version, so a new CSS is a new URL for caches. Nothing in it says which platform built the site.
"""

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.builder.files import html_files, read, refresh_manifest, write

CSS_MAX = 50_000
HISTORY_KEPT = 20
NAMES = ("custom.css", "site.css", "extra.css", "overrides.css", "theme.css", "local.css", "main2.css")
PROPERTIES = frozenset("""
color background background-color background-image background-position background-repeat background-size
background-attachment font font-family font-size font-weight font-style font-variant line-height letter-spacing
word-spacing text-align text-decoration text-decoration-color text-decoration-thickness text-underline-offset
text-transform text-indent text-shadow text-wrap white-space word-break overflow-wrap hyphens vertical-align
margin margin-top margin-right margin-bottom margin-left padding padding-top padding-right padding-bottom padding-left
border border-top border-right border-bottom border-left border-width border-style border-color border-radius
border-top-left-radius border-top-right-radius border-bottom-left-radius border-bottom-right-radius border-collapse
border-spacing outline outline-offset box-shadow box-sizing opacity width min-width max-width height min-height
max-height display float clear overflow overflow-x overflow-y position top right bottom left z-index list-style
list-style-type list-style-position flex flex-direction flex-wrap flex-flow flex-grow flex-shrink flex-basis
justify-content align-items align-self align-content gap row-gap column-gap order grid-template-columns
grid-template-rows grid-column grid-row table-layout caption-side cursor visibility object-fit aspect-ratio
transition accent-color scroll-margin-top
""".split())  # fmt: skip
FUNCTIONS = frozenset({"rgb", "rgba", "hsl", "hsla", "calc", "var", "min", "max", "clamp", "linear-gradient",
                       "radial-gradient", "repeat", "minmax"})  # fmt: skip
COMMENT = re.compile(r"/\*.*?\*/", re.S)
SELECTOR = re.compile(r"\A[\w\s.#>+~:*,()\[\]=\"'^$|-]{1,500}\Z")
MEDIA = re.compile(r"\A@media\s+([\w\s():,.-]{1,200})\Z", re.I)
VALUE = re.compile(r"\A[\w\s#%.,()'\"!/+*-]{1,500}\Z")
FUNCTION = re.compile(r"([a-zA-Z-]+)\(")
PROPERTY = re.compile(r"\A-?[a-z][a-z-]*\Z")


class CssProblems(ValidationError):
    pass


@dataclass
class _Parsed:
    out: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _block(text: str, i: int) -> tuple[str, int]:
    """The text inside the braces opened just before i, and the position after its closing brace (one level)."""
    end = text.find("}", i)
    if end < 0:
        raise CssProblems("a { without its }")
    if "{" in text[i:end]:
        raise CssProblems("a rule inside a rule (only @media holds rules)")
    return text[i:end], end + 1


def _declarations(body: str, where: str, p: _Parsed) -> str:
    out = []
    for part in body.split(";"):
        if not part.strip():
            continue
        name, colon, value = part.partition(":")
        name, value = name.strip().lower(), " ".join(value.split())
        if not colon or not PROPERTY.match(name):
            p.problems.append(f"{where}: {part.strip()[:60]!r} is not property: value")
        elif name not in PROPERTIES:
            p.problems.append(f"{where}: {name} is not a property this CSS may set")
        elif bad := [f for f in FUNCTION.findall(value) if f.lower() not in FUNCTIONS]:
            p.problems.append(f"{where}: {name}: {bad[0]}() is not allowed (no url(), nothing loaded)")
        elif not VALUE.match(value):
            p.problems.append(f"{where}: {name}: {value[:60]!r} has characters a value may not have")
        elif value.count("(") != value.count(")") or value.count('"') % 2 or value.count("'") % 2:
            p.problems.append(f"{where}: {name}: unbalanced brackets or quotes")
        else:
            out.append(f"{name}:{value}")
    return ";".join(out)


def _rules(text: str, p: _Parsed, *, inside_media: bool = False) -> list[str]:
    out, i = [], 0
    while True:
        start = text.find("{", i)
        if start < 0:
            if text[i:].strip():
                p.problems.append(f"{text[i:].strip()[:60]!r}: text outside a rule")
            return out
        prelude = " ".join(text[i:start].split())
        if "}" in prelude:
            raise CssProblems("a } without its {")
        if prelude.startswith("@"):
            m = MEDIA.match(prelude)
            if not m or inside_media:
                p.problems.append(f"{prelude[:60]!r}: only @media, one level deep")
            close = _matching(text, start)
            inner = _rules(text[start + 1 : close], p, inside_media=True) if m and not inside_media else []
            if inner:
                out.append(f"@media {' '.join(m.group(1).split())}{{\n" + "\n".join(inner) + "\n}")
            i = close + 1
            continue
        body, i = _block(text, start + 1)
        if not SELECTOR.match(prelude):
            p.problems.append(f"{prelude[:60]!r}: not a selector this CSS may have")
            continue
        decl = _declarations(body, prelude[:40], p)
        if decl:
            out.append(f"{prelude}{{{decl}}}")


def _matching(text: str, start: int) -> int:
    depth = 0
    for j in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return j
    raise CssProblems("a { without its }")


def check(css: str) -> tuple[str, list[str]]:
    """(the CSS as it will be written, what is wrong with it). Anything wrong: nothing of it is kept."""
    if not isinstance(css, str):
        return "", ["The CSS is text"]
    if len(css) > CSS_MAX:
        return "", [f"Up to {CSS_MAX} characters"]
    text = COMMENT.sub(" ", css)
    if "\\" in text or "<" in text:
        return "", ["No escapes (\\) or <: write the characters themselves"]
    p = _Parsed()
    try:
        p.out = _rules(text, p)
    except CssProblems as exc:
        return "", list(exc.messages)
    return ("\n".join(p.out) + "\n" if p.out else ""), p.problems


# --- on a build -------------------------------------------------------------------------------------------------
HEAD_END = re.compile(r"</head\s*>", re.I)
BODY = re.compile(r"<body\b", re.I)


def file_name(site, root: Path) -> str:
    """The stylesheet's name in this site: one of NAMES, by the domain, that the site does not have already."""
    start = int(hashlib.sha256(site.domain.name.encode()).hexdigest(), 16) % len(NAMES)
    for k in range(len(NAMES)):
        name = NAMES[(start + k) % len(NAMES)]
        if not (root / name).exists():
            return name
    return f"site-{hashlib.sha256(site.domain.name.encode()).hexdigest()[:6]}.css"


def with_link(text: str, tag: str) -> str:
    """The page with the tag at the end of its head (after its own styles, so it wins), or before its body."""
    heads = list(HEAD_END.finditer(text))
    if heads:
        at = heads[-1].start()
    elif m := BODY.search(text):
        at = m.start()
    else:
        return text
    return text[:at] + tag + "\n" + text[at:]


@dataclass
class Applied:
    changed: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def apply(site, root: Path) -> Applied:
    """The published CSS into a build: its file written, linked from every page."""
    out = Applied()
    sheet = _sheet(site)
    revision = sheet.published_revision if sheet else None
    if revision is None or not revision.css.strip():
        return out
    css, problems = check(revision.css)
    if problems:  # written by check() itself: only a change of the rules since can make it fail
        out.problems.append(f"site CSS: {problems[0]}")
        return out
    name = file_name(site, root)
    write(root, name, css)
    out.changed.append(name)
    tag = f'<link rel="stylesheet" href="/{name}?v={revision.content_hash[:8]}">'
    for rel in html_files(root):
        text = read(root, rel)
        linked = with_link(text, tag)
        if linked != text:
            write(root, rel, linked)
            out.changed.append(rel)
    refresh_manifest(root, out.changed)
    return out


def inline(site, text: str) -> str:
    """A page of the Content preview with the draft CSS in it (a <style>: the preview has no file of it)."""
    sheet = _sheet(site)
    revision = sheet.current_revision if sheet else None
    if revision is None or not revision.css.strip():
        return text
    return with_link(text, f"<style>\n{revision.css}</style>")


# --- the editor's ---------------------------------------------------------------------------------------------
def _sheet(site):  # None: the site has no CSS yet
    from .models import SiteStylesheet

    return SiteStylesheet.objects.filter(site=site).select_related("current_revision", "published_revision").first()


def _row(rev) -> dict:
    return {"id": rev.pk, "number": rev.number, "author": getattr(rev.author, "username", None) or "system",
            "note": rev.note, "created_at": rev.created_at, "content_hash": rev.content_hash}  # fmt: skip


def state(site) -> dict:
    sheet = _sheet(site)
    current = sheet.current_revision if sheet else None
    published = sheet.published_revision if sheet else None
    revisions = list(sheet.revisions.select_related("author")[:HISTORY_KEPT]) if sheet else []
    return {
        "css": current.css if current else "",
        "revision": current.pk if current else None,
        "published_revision": published.pk if published else None,
        "status": "none" if sheet is None or current is None else "draft" if sheet.has_draft else "published",
        "published_at": sheet.published_at if sheet else None,
        "revisions": [{**_row(r), "css": r.css} for r in revisions],
        "properties": sorted(PROPERTIES),
    }


def _new(sheet, css: str, user, note: str):
    from .models import StylesheetRevision

    number = (sheet.revisions.aggregate(n=Max("number"))["n"] or 0) + 1
    rev = StylesheetRevision.objects.create(sheet=sheet, number=number, css=css, author=user, note=note[:255])
    sheet.current_revision = rev
    sheet.save(update_fields=["current_revision", "updated_at"])
    keep = {sheet.published_revision_id, rev.pk}
    old = sheet.revisions.exclude(pk__in=keep).order_by("-number")[HISTORY_KEPT:]
    sheet.revisions.filter(pk__in=[r.pk for r in old]).delete()
    return rev


def save(site, css: str, user, *, base: int | None, note: str = "") -> dict:
    """A new draft of the CSS, checked: refused whole with its problems."""
    from .models import SiteStylesheet

    written, problems = check(css)
    if problems:
        raise ValidationError(problems[:20])
    with transaction.atomic():
        sheet, _ = SiteStylesheet.objects.select_for_update().get_or_create(site=site)
        if base != sheet.current_revision_id:
            raise ValidationError("The CSS changed since you opened it (another editor or tab): reload it")
        if sheet.current_revision is None or sheet.current_revision.css != written:
            _new(sheet, written, user, note)
    return state(site)


def restore(site, revision: int, user) -> dict:
    from .models import SiteStylesheet

    with transaction.atomic():
        sheet = SiteStylesheet.objects.select_for_update().filter(site=site).first()
        old = sheet.revisions.filter(pk=revision).first() if sheet else None
        if old is None:
            raise ValidationError("No such revision of this site's CSS")
        _new(sheet, old.css, user, f"Restored r{old.number}")
    return state(site)


def publish(site, user, *, can_publish: bool) -> dict:
    """The draft becomes what the site carries; a site on line is rebuilt with it (as published content edits)."""
    from apps.core.jobs import create_job
    from apps.core.models import AuditLog
    from apps.core.tasks import enqueue_job
    from apps.linkplacement.donors import busy_job

    from .models import SiteStylesheet

    if not can_publish:
        raise PermissionDenied("You may not publish edits")
    if busy := busy_job(site):
        raise ValidationError(f"Job #{busy.pk} ({busy.job_type}) is changing the site: publish when it is done")
    with transaction.atomic():
        sheet = SiteStylesheet.objects.select_for_update().filter(site=site).first()
        if sheet is None or not sheet.has_draft:
            raise ValidationError("Nothing to publish: the CSS has no draft")
        sheet.published_revision_id, sheet.published_at = sheet.current_revision_id, timezone.now()
        sheet.save(update_fields=["published_revision", "published_at", "updated_at"])
    job = None
    if site.server_id and site.current_release:
        job = create_job("redeploy_site", site, user=user)
        enqueue_job(job, queue="deploy")
    AuditLog.record(AuditLog.Kind.CONFIG, site, actor=user, action="site_css_published",
                    revision=sheet.published_revision_id, job=job.pk if job else None)  # fmt: skip
    return {**state(site), "job": job.pk if job else None}
