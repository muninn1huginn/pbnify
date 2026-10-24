"""Redirects proposed when an address of a site changes: always drafts, never live before an operator deploys
them, and only from an address the site really had (a page of a release it served, an address Wayback found).

- AI Generator: a release that moves a page (a slug or its category changed) proposes old → new for each page
  that moved, when the release goes live (apps.aigen.services.release.on_activated calls ai_release_live);
- Wayback: a page the archive had with a query (/page.php?id=3) is served at a name of its own
  (/page__q<digest>.php/, apps.wayback.ids); wayback_addresses() proposes the old address → the page, the query
  dropped;
- any other module: suggest(site, old, new, origin=...).
"""

import logging
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError

from apps.aigen.builder import page_paths
from apps.wayback.ids import local_relpath
from apps.wayback.models import WaybackFile

from .models import RedirectRule
from .services import save_rule
from .urls import InvalidUrl, canonical_query, parse_source

log = logging.getLogger(__name__)
Q = RedirectRule.Query


def suggest(site, old: str, new: str, *, origin: str, description: str = "", policy: str = Q.PRESERVE,
            user=None) -> RedirectRule | None:  # fmt: skip
    """A draft 301 from an address the site had to where it is now; None when there is nothing to propose (the
    same address, or a rule for it already)."""
    try:
        source = parse_source(old, site.domain.name)
    except InvalidUrl:
        return None
    if RedirectRule.objects.filter(site=site, source_path=source.path, source_query=source.query).exists():
        return None
    if source.path == new.split("?")[0] and not source.query:
        return None
    try:
        return save_rule(site, {"source": old, "destination_url": new, "query_policy": policy, "origin": origin,
                                "description": description[:500]}, user)  # fmt: skip
    except ValidationError:
        return None


def ai_release_live(site, previous, release) -> int:
    """A release went live in place of `previous`: each page whose address changed proposes old → new. Called
    from the deploy that put it live: a proposal that cannot be made is logged, never a failed deploy."""
    if previous is None or previous.pk == release.pk:
        return 0
    try:
        return _moved(site, previous, release)
    except Exception:  # noqa: BLE001 - see the docstring
        log.exception("redirect proposals for %s's release %s", site, release.pk)
        return 0


def _moved(site, previous, release) -> int:
    from apps.aigen.services.release import build_input  # aigen calls this module from there: imported late

    def paths(rel) -> dict:
        data = build_input(rel.run, rel.manifest, rel.created_at.date().isoformat())
        return page_paths(data["pages"], data["primary_locale"])

    before, after = paths(previous), paths(release)
    made = 0
    for key, old in before.items():
        new = after.get(key)
        if new and new != old:
            made += bool(suggest(site, old, new, origin="ai_rename",
                                 description=f"AI Generator: {key[0]} ({key[1]}) moved"))  # fmt: skip
    return made


def wayback_addresses(site, user=None) -> int:
    """Pages the archive had at an address with a query, served now under a name of their own: old → new."""
    plan = getattr(site, "wayback_plan", None)
    if plan is None:
        return 0
    made = 0
    files = WaybackFile.objects.filter(plan=plan, status=WaybackFile.Status.SAVED, file_id__contains="__q")
    for f in files.only("file_id", "original_url").iterator():
        parts = urlsplit(f.original_url)
        if not parts.query or (parts.hostname or "").removeprefix("www.") != site.domain.name.removeprefix("www."):
            continue
        rel = local_relpath(f.file_id)
        new = "/" + rel.removesuffix("index.html")
        old = f"{parts.path or '/'}?{canonical_query(parts.query)}"
        made += bool(suggest(site, old, new, origin="wayback", policy=Q.DROP, user=user,
                             description="Wayback: the archive's address with its query"))  # fmt: skip
    return made
