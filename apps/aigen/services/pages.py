"""The pages of an AI site changed as pages, not as content: added, copied, given another address, put in or out of
the main menu, archived and restored (the Page Manager).

What a page says stays its revisions' (edit_page); what it is lives here, on its GeneratedPage rows (one per locale)
and, for the main menu, in the blueprint's navigation (a new version of it, the operator's). Every change voids the
approved release: the site changes only with the next one, approved and deployed as any.

Addresses: a page's path comes from its slug (and an article's, from its category's: apps.aigen.builder.page_paths).
A new address is proposed as a redirect old → new when the release that moves it goes live (apps.redirects.auto,
ai_release_live); an archived page that was live may get one at once, as a draft, to the page the operator names.
Links inside the site that point at a moved page are found and, when asked, rewritten in the pages that have them.
"""

import re
import secrets
import string

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from apps.core.models import AuditLog

from ..builder import page_paths
from ..models import GeneratedPage, GenerationRun, SiteBlueprint
from ..runtime import ensure_editable, void_release
from ..validation import RESERVED_SLUGS, check_content, slugify, unique_slugs
from .editorial import edit_page
from .pipeline import next_blueprint_version
from .revisions import new_revision, qa_context, qa_page

# what a new page may be: a standalone page, an article of a category, or one of the footer's pages
NEW_TYPES = ("custom", "article", "about", "contact", "legal")
HREF = re.compile(r'(href=")([^"]*)(")')


# --- paths and links ----------------------------------------------------------------------------------------------
def paths(run: GenerationRun) -> dict[int, str]:
    """{page id: path} over every page of the run (archived ones too: a path is worked out among all of them)."""
    pages = list(run.pages.all())
    by_key = page_paths([{"logical_id": p.logical_id, "locale": p.locale, "page_type": p.page_type,
                          "category_id": p.category_id, "slug": p.slug} for p in pages],
                        run.snapshot["spec"]["primary_locale"])  # fmt: skip
    return {p.pk: by_key[(p.logical_id, p.locale)] for p in pages}


def _local(href: str, host: str) -> str | None:
    """The site's own path a link points at (no query, no fragment), or None for another site, a mail address…"""
    href = (href or "").strip()
    for prefix in (f"https://{host}", f"http://{host}", f"//{host}"):
        if href.lower().startswith(prefix):
            href = href[len(prefix) :] or "/"
    if not href.startswith("/") or href.startswith("//"):
        return None
    path = re.split(r"[?#]", href, maxsplit=1)[0]
    return path if path.endswith("/") or "." in path.rsplit("/", 1)[-1] else path + "/"


def _texts(block: dict):
    """(field, index, html) of every piece of a block that may hold links; a cta's href as ("href", None, href)."""
    if block.get("href"):
        yield "href", None, block["href"]
    if block.get("html"):
        yield "html", None, block["html"]
    for i, x in enumerate(block.get("items_html") or []):
        yield "items_html", i, x
    for i, x in enumerate(block.get("qa") or []):
        if x.get("a_html"):
            yield "qa", i, x["a_html"]
    for child in block.get("children") or []:
        yield from _texts(child)


def links(content: dict, host: str) -> list[str]:
    """The site's own paths a page's content links to."""
    out = []
    for kind, _, value in (t for b in content.get("blocks") or [] for t in _texts(b)):
        found = [value] if kind == "href" else [m.group(2) for m in HREF.finditer(value)]
        out += [p for p in (_local(h, host) for h in found) if p]
    return out


def link_map(run: GenerationRun) -> dict:
    """{"to": {path: [page id linking to it]}, "broken": {page id: [paths of no page]}} over the current revisions
    of the pages that are not archived (an archived page's own links do not count; links to it are broken)."""
    host, where = run.site.domain.name, paths(run)
    live = {where[p.pk] for p in run.pages.filter(archived_at__isnull=True)}
    to, broken = {}, {}
    for page in run.pages.select_related("current_revision").filter(archived_at__isnull=True,
                                                                    current_revision__isnull=False):  # fmt: skip
        for path in set(links(page.current_revision.content, host)):
            to.setdefault(path, []).append(page.pk)
            if path not in live and not _asset(path):
                broken.setdefault(page.pk, []).append(path)
    return {"to": to, "broken": broken}


def _asset(path: str) -> bool:
    return "." in path.rsplit("/", 1)[-1] or path.split("/")[1] in RESERVED_SLUGS


def _rewritten(content: dict, old: str, new: str, host: str) -> tuple[dict, int]:
    """The content with every link to `old` pointing at `new` (its query and fragment kept); how many."""
    n = 0

    def fix_href(value: str) -> str:
        nonlocal n
        if _local(value, host) != old:
            return value
        n += 1
        rest = value[len(re.split(r"[?#]", value, maxsplit=1)[0]) :]
        return new + rest

    def fix_html(value: str) -> str:
        return HREF.sub(lambda m: m.group(1) + fix_href(m.group(2)) + m.group(3), value)

    def fix(block: dict) -> dict:
        b = dict(block)
        if b.get("href"):
            b["href"] = fix_href(b["href"])
        if b.get("html"):
            b["html"] = fix_html(b["html"])
        if b.get("items_html"):
            b["items_html"] = [fix_html(x) for x in b["items_html"]]
        if b.get("qa"):
            b["qa"] = [{**x, "a_html": fix_html(x["a_html"])} if x.get("a_html") else x for x in b["qa"]]
        if b.get("children"):
            b["children"] = [fix(c) for c in b["children"]]
        return b

    return {**content, "blocks": [fix(b) for b in content.get("blocks") or []]}, n


def rewrite_links(run: GenerationRun, old: str, new: str, user) -> int:
    """Every page that links to `old` gets its next revision linking to `new`; returns the pages changed."""
    host, changed = run.site.domain.name, 0
    for page in run.pages.select_related("current_revision").filter(archived_at__isnull=True,
                                                                    current_revision__isnull=False):  # fmt: skip
        content, n = _rewritten(page.current_revision.content, old, new, host)
        if n:
            edit_page(page, content, user, base_revision=page.current_revision_id)
            changed += 1
    return changed


# --- the pages ----------------------------------------------------------------------------------------------------
def _primary(run: GenerationRun) -> str:
    return run.snapshot["spec"]["primary_locale"]


def _taken(run: GenerationRun, locale: str, *, but: GeneratedPage | None = None) -> set[str]:
    slugs = set(run.pages.filter(locale=locale).exclude(pk=getattr(but, "pk", None)).values_list("slug", flat=True))
    return slugs | RESERVED_SLUGS | {loc.lower() for loc in run.locales}


def _logical_id(run: GenerationRun, title: str) -> str:
    taken = set(run.pages.values_list("logical_id", flat=True))
    base = ("p-" + slugify(title, fallback="page"))[:90]
    key, n = base, 1
    while key in taken:
        n += 1
        key = f"{base}-{n}"
    return key


def _audit(run: GenerationRun, user, action: str, **details) -> None:
    AuditLog.record(AuditLog.Kind.CONFIG, run, actor=user, action=action, **details)


def _new(run: GenerationRun, *, title: str, page_type: str, category_id: str, slug: str, content: dict, user,
         note: str) -> GeneratedPage:  # fmt: skip
    """A page of the primary locale with its first revision, checked by QA like any (translations: the AI
    Generator's own, per locale)."""
    locale = _primary(run)
    logical_id = _logical_id(run, title)
    slug = unique_slugs([(logical_id, slug or title)], _taken(run, locale))[logical_id]
    position = (run.pages.aggregate(n=Max("position"))["n"] or 0) + 1
    page = GeneratedPage.objects.create(run=run, site=run.site, logical_id=logical_id, locale=locale,
                                        page_type=page_type, category_id=category_id, slug=slug, title=title[:300],
                                        position=position)  # fmt: skip
    data = {**content, "title": title, "slug": slug}
    problems = check_content(data)
    if problems:
        raise ValidationError(problems)
    new_revision(page, data, author_kind="operator", author=user, note=note)
    page.refresh_from_db()
    qa_page(page, qa_context(run))
    return page


def create(run: GenerationRun, user, *, title: str, page_type: str, category_id: str = "", slug: str = "",
           in_menu: bool = False, blocks: list[dict] | None = None) -> GeneratedPage:  # fmt: skip
    """A new page: a standalone one, an article of one of the site's categories, or a footer page (about, contact,
    legal). It starts as a paragraph to write over, or as `blocks` (a template's, checked by the caller); it is in
    the site with the next release."""
    ensure_editable(run)
    title = " ".join(str(title or "").split())
    if not title:
        raise ValidationError({"title": "A page has a title"})
    if page_type not in NEW_TYPES:
        raise ValidationError({"page_type": f"One of {', '.join(NEW_TYPES)}"})
    categories = set(run.pages.filter(page_type="category").values_list("category_id", flat=True))
    if page_type == "article" and category_id not in categories:
        raise ValidationError({"category_id": "An article belongs to one of the site's categories"})
    content = {"summary": "", "meta_description": "", "claims": [], "media": [],
               "blocks": blocks or [{"type": "paragraph", "text": "Write this page."}]}  # fmt: skip
    with transaction.atomic():
        page = _new(run, title=title, page_type=page_type, category_id=category_id if page_type == "article" else "",
                    slug=slug, content=content, user=user, note="created")  # fmt: skip
        if in_menu:
            _set_menu(run, page.logical_id, True, user)
    void_release(run, f"page {page} created", user)
    _audit(run, user, "aigen_page_created", page=page.pk, logical_id=page.logical_id, type=page_type)
    return page


def fresh_ids(blocks: list[dict]) -> list[dict]:
    """The blocks (a section's too) with new ids: a block's style class is named from its id, site-wide, so a copy
    never shares one with its original."""
    abc = string.ascii_lowercase + string.digits

    def fresh(b: dict) -> dict:
        out = {**b, "id": "b" + "".join(secrets.choice(abc) for _ in range(10))}
        if b.get("children"):
            out["children"] = [fresh(c) for c in b["children"]]
        return out

    return [fresh(b) for b in blocks]


def duplicate(page: GeneratedPage, user) -> GeneratedPage:
    """A copy of the page (its content as it is now, new block ids, a free address), a draft of its own."""
    run = page.run
    ensure_editable(run)
    if page.page_type in ("home", "category"):
        raise ValidationError("The home page and categories are not copied")
    content = page.current_revision.content
    with transaction.atomic():
        copy = _new(run, title=f"{content.get('title') or page.title} (copy)", page_type=page.page_type,
                    category_id=page.category_id, slug=f"{page.slug}-copy",
                    content={**content, "blocks": fresh_ids(content.get("blocks") or [])}, user=user,
                    note=f"copy of {page.logical_id}")  # fmt: skip
    void_release(run, f"page {copy} created as a copy of {page}", user)
    _audit(run, user, "aigen_page_duplicated", page=copy.pk, source=page.pk)
    return copy


def set_slug(page: GeneratedPage, slug: str, user) -> dict:
    """Another address for the page (one locale: each names its own). Links to it in the site's pages are rewritten
    (a build refuses a link to no page); the old address → the new one is proposed as a redirect when the release
    that moves it goes live. An article's address follows its category's: a category's new slug moves its articles
    too."""
    run = page.run
    ensure_editable(run)
    if page.page_type == "home":
        raise ValidationError("The home page's address is the site's")
    if page.archived_at:
        raise ValidationError("The page is archived: restore it first")
    wanted = slugify(str(slug or ""), fallback="")
    if not wanted:
        raise ValidationError({"slug": "Latin letters, digits and hyphens"})
    if wanted in _taken(run, page.locale, but=page):
        raise ValidationError({"slug": f"/{wanted}/ is another page's or the site's own"})
    if wanted == page.slug:
        raise ValidationError({"slug": "That is its address already"})
    before = paths(run)
    with transaction.atomic():
        GeneratedPage.objects.filter(pk=page.pk).update(slug=wanted, updated_at=timezone.now())
        page.refresh_from_db()
        rev = page.current_revision
        if rev and rev.content.get("slug") != wanted:  # a translation's slug is its revision's: it stays this one
            edit_page(page, {**rev.content, "slug": wanted}, user, base_revision=rev.pk)
        after = paths(run)
        moved = {before[pk]: after[pk] for pk in before if before[pk] != after[pk]}
        rewritten = sum(rewrite_links(run, old, new, user) for old, new in moved.items())
    void_release(run, f"page {page} given the address {after[page.pk]}", user)
    _audit(run, user, "aigen_page_slug", page=page.pk, moved=moved, links_rewritten=rewritten)
    return {"moved": moved, "pages_rewritten": rewritten}


def _set_menu(run: GenerationRun, logical_id: str, on: bool, user) -> bool:
    bp = run.blueprint()
    nav = list(bp.data.get("navigation") or [])
    if (logical_id in nav) == on:
        return False
    nav = [*nav, logical_id] if on else [x for x in nav if x != logical_id]
    SiteBlueprint.objects.create(run=run, version=next_blueprint_version(run), data={**bp.data, "navigation": nav},
                                 author_kind="operator", author=user)  # fmt: skip
    return True


def set_in_menu(page: GeneratedPage, on: bool, user) -> bool:
    """The page in the site's main menu or out of it (every locale: the menu is the site's)."""
    run = page.run
    ensure_editable(run)
    if on and page.archived_at:
        raise ValidationError("The page is archived: restore it first")
    with transaction.atomic():
        changed = _set_menu(run, page.logical_id, on, user)
    if changed:
        void_release(run, f"main menu: {page.logical_id} {'in' if on else 'out'}", user)
        _audit(run, user, "aigen_page_menu", logical_id=page.logical_id, on=on)
    return changed


def in_menu(run: GenerationRun) -> set[str]:
    bp = run.blueprint()
    return set(bp.data.get("navigation") or []) if bp else set()


def archive(page: GeneratedPage, user, *, live: bool, redirect_to: str = "") -> dict:
    """The page out of the site (every locale of it) from the next release, its revisions kept. Links to it from
    the site's pages lead to `redirect_to` (a path of the site) instead: without one, a page that is linked to is
    not archived (a build refuses a link to no page). `live`: it is on the site now; then a redirect from its
    address(es) to `redirect_to` is made as a draft."""
    run = page.run
    ensure_editable(run)
    if page.page_type == "home":
        raise ValidationError("The home page is the site's: it is not archived")
    if page.page_type == "category" and run.pages.filter(page_type="article", category_id=page.category_id,
                                                          archived_at__isnull=True).exists():  # fmt: skip
        raise ValidationError("The category has articles: archive or move them first")
    where = paths(run)
    rows = list(run.pages.filter(logical_id=page.logical_id))
    linked = link_map(run)["to"]
    sources = sorted({where[pk] for p in rows for pk in linked.get(where[p.pk], []) if pk not in {r.pk for r in rows}})
    if sources and not redirect_to:
        raise ValidationError(["Pages link to it: say where those links should lead instead", *sources[:20]])
    proposed, rewritten = [], 0
    with transaction.atomic():
        for p in rows:
            if redirect_to and sources:
                rewritten += rewrite_links(run, where[p.pk], redirect_to, user)
        GeneratedPage.objects.filter(pk__in=[p.pk for p in rows]).update(archived_at=timezone.now(),
                                                                          updated_at=timezone.now())  # fmt: skip
        _set_menu(run, page.logical_id, False, user)
        if live and redirect_to:
            from apps.redirects.auto import suggest

            for p in rows:
                why = f"Page Manager: {p.logical_id} ({p.locale}) archived"
                rule = suggest(run.site, where[p.pk], redirect_to, origin="page_archived", description=why, user=user)
                if rule:
                    proposed.append(rule.pk)
    void_release(run, f"page {page.logical_id} archived", user)
    _audit(run, user, "aigen_page_archived", logical_id=page.logical_id, redirects=proposed, links_rewritten=rewritten)
    return {"redirects": proposed, "pages_rewritten": rewritten}


def restore(page: GeneratedPage, user) -> None:
    """An archived page back (every locale of it), in the site from the next release; its address is checked
    again, since another page may have taken it meanwhile."""
    run = page.run
    ensure_editable(run)
    rows = list(run.pages.filter(logical_id=page.logical_id, archived_at__isnull=False))
    if not rows:
        raise ValidationError("The page is not archived")
    with transaction.atomic():
        for p in rows:
            if p.page_type != "home" and p.slug in _taken(run, p.locale, but=p):
                GeneratedPage.objects.filter(pk=p.pk).update(
                    slug=unique_slugs([(p.logical_id, p.slug)], _taken(run, p.locale, but=p))[p.logical_id]
                )
        GeneratedPage.objects.filter(pk__in=[p.pk for p in rows]).update(archived_at=None, updated_at=timezone.now())
    void_release(run, f"page {page.logical_id} restored", user)
    _audit(run, user, "aigen_page_restored", logical_id=page.logical_id)
