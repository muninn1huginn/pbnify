"""Published edits of a restored site, applied to a build of it: the deploy's (published revisions) and the
editor's preview (the drafts).

The build is changed through apps.builder.files (files replaced, the manifest kept true). Nothing marks what was
edited: which pages carry an edit is known here, from the database, never from the page.
"""

from dataclasses import dataclass, field
from pathlib import Path

from apps.builder.files import OutsideSite, inside, read, refresh_manifest, write

from . import images, restored
from .models import ContentPage


@dataclass
class Applied:
    changed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def apply_page(text: str, revision) -> restored.Result:
    return restored.apply(text, revision.document, revision.region)


def apply_published(site, root: Path) -> Applied:
    """Every published edit of the site, into its build (called by apps.deploy.services.build), with the library
    images it shows (apps.cms.images), then the site's own CSS (apps.cms.sitecss), linked from every page."""
    from . import sitecss

    out, shown = Applied(), []
    pages = (ContentPage.objects.filter(site=site, published_revision__isnull=False)
             .select_related("published_revision").order_by("path"))  # fmt: skip
    for page in pages:
        rel = restored.file_of(page.path)
        try:
            exists = inside(root, rel).is_file()
        except OutsideSite:
            exists = False
        if not exists:
            out.problems.append(f"content edit of {page.path}: the page is no longer in the restored site")
            continue
        text = read(root, rel)
        result = apply_page(text, page.published_revision)
        result.text, used, problems = images.localized(site, rel, result.text)
        result.problems += problems
        out.notes += [f"content edit of {page.path}: {n}" for n in result.notes]
        out.problems += [f"content edit of {page.path}: {p}" for p in result.problems]
        if not result.problems and result.text != text:
            write(root, rel, result.text)
            out.changed.append(rel)
            shown += used
    written, problems = images.copy(root, shown)
    out.changed += written
    out.problems += problems
    refresh_manifest(root, out.changed)
    css = sitecss.apply(site, root)
    out.changed = sorted(set(out.changed) | set(css.changed))
    out.problems += css.problems
    return out


def draft_of(site, rel: str):
    """The revision the editor's preview shows for a page: its draft or what is published (None: as restored)."""
    page = (ContentPage.objects.filter(site=site, path=restored.url_path(rel))
            .select_related("current_revision").first())  # fmt: skip
    return page.current_revision if page else None
