"""One editor, two kinds of site. A content source is where a site's pages live and how an edit reaches the site:

    restored (Wayback)   the restored archive on disk + ContentRevision edits applied to each build
    AI                   the AI Generator's pages and their revisions, published as an approved release

Everything above this module (the API, the editor) talks to a ContentSource and never to either kind directly.
"""

from dataclasses import dataclass, field
from typing import Protocol

from django.core.exceptions import ValidationError

from apps.sites.models import Site

STATUSES = ("original", "draft", "published", "unpublished")


@dataclass(frozen=True)
class Capabilities:
    kind: str
    nodes: tuple[str, ...]  # what the visual editor may make (toolbar and schema)
    fields: tuple[str, ...] = ()  # page fields besides title, description and body
    html_mode: bool = False  # the body may be edited as HTML
    revert: bool = False  # back to the page as it was before any edit
    discard: bool = False  # drop the draft, keep what is published
    approval: str = ""  # what publishing asks for, in words
    notes: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return {"kind": self.kind, "nodes": list(self.nodes), "fields": list(self.fields), "html_mode": self.html_mode,
                "revert": self.revert, "discard": self.discard, "approval": self.approval,
                "notes": list(self.notes)}  # fmt: skip


class ContentSource(Protocol):
    site: Site
    capabilities: Capabilities

    def pages(self, *, q: str = "", status: str = "", offset: int = 0, limit: int = 50) -> tuple[list[dict], int]: ...
    def open(self, path: str) -> dict: ...
    def save(self, path: str, data: dict, user, *, base: int | None, note: str = "") -> dict: ...
    def restore(self, path: str, revision: int, user) -> dict: ...
    def revisions(self, path: str) -> list[dict]: ...
    def publish(self, paths: list[str], user) -> dict: ...
    def discard(self, path: str, user) -> dict: ...
    def revert(self, path: str, user) -> dict: ...
    def can_publish(self, user) -> bool: ...
    def preview_url(self) -> str | None: ...
    # the site as preview_url() shows it, with one page as `document` instead (a proposal not saved yet); `edit`
    # names it (apps.aieditor.EditRun), for a preview that reads it when served
    def preview_document(self, path: str, document: dict, *, edit: int) -> str | None: ...
    # the document as a save() would store it (checked, normalised): what a proposal is compared and applied as
    def normalized(self, data: dict) -> dict: ...
    # why this document could not become the page in a build (empty: it can), asked before it is proposed
    def build_problems(self, path: str, document: dict) -> list[str]: ...


class NoContent(ValidationError):
    """The site has nothing to edit yet (not restored, not generated)."""


def source_for(site: Site) -> ContentSource:
    from apps.aigen.services import has_generator

    if site.kind == Site.Kind.HREFLANG:
        raise NoContent("An hreflang copy repeats its main site: edit the main site, the copy follows on its deploy")
    if site.kind == Site.Kind.WAYBACK:
        from .wayback import RestoredSource

        return RestoredSource(site)
    if site.kind == Site.Kind.MIGRATED:
        from .wayback import MigratedSource

        return MigratedSource(site)
    if has_generator(site):
        from .ai import AiSource

        return AiSource(site)
    raise NoContent("This site's pages are made by the template: there is no content to edit")
