"""What is on a donor's page now: does it exist, and which links does it carry. From the live site, as a visitor
gets it (verify.SiteFetcher), so a link added by hand or by an older release counts too.

On it stand the smart page detection (an address that is not a page is offered as a new page, never made
without the operator saying so) and the duplicate detection (the same placement twice, or a page that already
links to the acceptor, needs the operator's confirmation).
"""

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from apps.builder.dom import parse

from .models import Placement
from .safety import UnsafeUrl, donor_path

PATH = re.compile(r"^/(?:[a-z0-9]+(?:-[a-z0-9]+)*/)+$")
T = Placement.Type
S = Placement.Status


def normal_url(url: str) -> str:
    """For comparing links: no scheme, no www., no trailing slash, the query kept."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().removeprefix("www.")
    path = parts.path.rstrip("/")
    return f"{host}{path}" + (f"?{parts.query}" if parts.query else "")


@dataclass
class Page:
    path: str
    status: int | None
    title: str = ""
    links: list[dict] = field(default_factory=list)  # {"url": normal, "anchor", "placement": id or None}
    error: str = ""

    @property
    def exists(self) -> bool:
        return self.status == 200


class Pages:
    """The live pages of one site, each fetched once."""

    def __init__(self, site):
        from .verify import SiteFetcher

        self.site = site
        self.fetcher = SiteFetcher(site)
        self.seen: dict[str, Page] = {}
        self._ours: dict[tuple[str, str], int] | None = None

    def placement_of(self, url: str, anchor: str) -> int | None:
        """Which of this site's live placements made a link (its acceptor URL and anchor): pages carry no marker
        of the platform, so the link is matched against the placements' own records."""
        if self._ours is None:
            live = Placement.objects.filter(donor_site=self.site, in_site=True).select_related("acceptor")
            self._ours = {(normal_url(p.acceptor.target_url), p.anchor_text.strip().casefold()): p.pk for p in live}
        return self._ours.get((url, anchor.strip().casefold()))

    def close(self):
        self.fetcher.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def get(self, path: str) -> Page:
        if path not in self.seen:
            got = self.fetcher.get(path)
            page = Page(path, got.status, error=got.error)
            if got.status == 200:
                tree = parse(got.text)
                title = tree.find("title")
                page.title = title.text() if title else ""
                for a in tree.find_all("a"):
                    href = a.attrs.get("href")
                    if not href:
                        continue
                    url = normal_url(urljoin(f"https://{self.site.domain.name}{path}", href))
                    page.links.append({"url": url, "anchor": a.text(), "placement": self.placement_of(url, a.text())})
            self.seen[path] = page
        return self.seen[path]


def topic_from(path: str) -> str:
    last = [p for p in path.strip("/").split("/") if p]
    return re.sub(r"[-_]+", " ", last[-1]).strip().capitalize() if last else ""


def page_check(site, url: str, pages: Pages | None = None) -> dict:
    """Smart page detection for an address on the donor: what is there, and what to do about it."""
    path = donor_path(site.domain.name, url)
    own = pages is None
    pages = pages or Pages(site)
    try:
        page = pages.get(path)
    finally:
        if own:
            pages.close()
    if page.exists:
        return {
            "path": path,
            "exists": True,
            "title": page.title,
            "suggest": "existing_page" if path != "/" else "homepage",
        }
    out = {"path": path, "exists": False, "status": page.status, "error": page.error, "suggest": "new_page",
           "topic": topic_from(path)}  # fmt: skip
    if not PATH.match(path):
        out["suggest"], out["detail"] = "", "Not an address a new page can take (lowercase letters, digits, hyphens)"
    return out


def target_path(placement: Placement) -> str | None:
    """The page the placement is about: "/", the existing page's path, the new page's asked-for path (None: a new
    page whose address comes from its title)."""
    if placement.placement_type == T.HOMEPAGE:
        return "/"
    if placement.placement_type == T.EXISTING_PAGE:
        try:
            return donor_path(placement.donor_site.domain.name, placement.source_page_url)
        except UnsafeUrl:
            return None
    return placement.new_page_path or None


def _same_page(a: Placement, b: Placement) -> bool:
    pa, pb = target_path(a), target_path(b)
    if pa or pb:
        return pa == pb or (b.page_path and pa == b.page_path)
    return a.new_page_topic.strip().casefold() == b.new_page_topic.strip().casefold()


def duplicates(placement: Placement, pages: Pages | None = None) -> list[dict]:
    """Why the placement may be a duplicate: {"blocking": bool, "reason", "placement": id?}. A blocking one needs
    the operator's confirmation; the others are for information."""
    others = (
        Placement.objects.filter(donor_site=placement.donor_site, acceptor=placement.acceptor)
        .exclude(pk=placement.pk)
        .exclude(status=S.ROLLED_BACK, in_site=False)
        .select_related("donor_site__domain")
    )
    anchor = placement.anchor_text.strip().casefold()
    out = []

    def found(blocking: bool, pk: int | None, reason: str) -> None:
        out.append({"blocking": blocking, "placement": pk, "reason": reason})

    for other in others:
        same_page = _same_page(placement, other)
        same_anchor = other.anchor_text.strip().casefold() == anchor
        if same_page and same_anchor and other.placement_type == placement.placement_type:
            found(True, other.pk, f"#{other.pk} ({other.get_status_display().lower()}) has the same acceptor, anchor "
                                  "and page")  # fmt: skip
        elif same_page and (other.in_site or other.status in (S.READY_FOR_REVIEW, S.APPROVED, S.DEPLOYING)):
            found(True, other.pk, f"#{other.pk} already links this page to the acceptor (“{other.anchor_text}”)")
        elif other.in_site:
            found(False, other.pk, f"#{other.pk} links to the acceptor from {other.page_path or 'another page'}")
    path = target_path(placement)
    if path is not None:
        own = pages is None
        pages = pages or Pages(placement.donor_site)
        try:
            page = pages.get(path)
        finally:
            if own:
                pages.close()
        target = normal_url(placement.acceptor.target_url)
        known = {d["placement"] for d in out}
        for link in page.links:
            theirs = link["placement"]  # None: a link no placement made (by hand, an older release...)
            own = theirs is not None and theirs == placement.pk
            if link["url"] == target and not own and (theirs is None or theirs not in known):
                whose = f" (placement #{theirs})" if theirs else ""
                found(True, theirs, f"{path} already links to the acceptor with “{link['anchor']}”{whose}")
    return out
