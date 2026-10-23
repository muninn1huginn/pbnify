"""A site's published posts applied to a build of it: called by every deploy's build (apps.deploy.services.build),
for any kind of site, after the site's own content and before Link Placement (whose links may go into a post).

What it adds: the posts' pages, the hub (paged), the newest posts on the home page, the hub in a menu, every new
URL in the sitemap (one is made if the site has none). Which files it made is kept in
REGISTRY, a dot-file the node never serves; a build that has it was applied already.

A post that cannot be made is a note, not a problem: the rest of the site still deploys, and the post's live
check reports it (publishing.schedule.verify_live).
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from apps.builder.files import OutsideSite, html_files, inside, read, refresh_manifest, write
from apps.linkplacement import markup
from apps.linkplacement.overlay import page_sitemap, placement_pages
from apps.linkplacement.writing import site_locale

from . import render
from .models import Post, PublishingPlan

REGISTRY = ".publishing.json"
# Service pages: a model for an article only when the site has nothing else
SERVICE = re.compile(r"privacy|policy|terms|cookie|legal|disclaimer|imprint|impressum|contact|about|"
                     r"polityka|umovy|kontakt|datenschutz|agb|mentions|aviso|404", re.I)  # fmt: skip
TEMPLATE_CANDIDATES = 200
SITEMAP = "sitemap.xml"
EMPTY_SITEMAP = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n</urlset>\n'  # noqa: E501
)


@dataclass
class Applied:
    changed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # always empty: see the module's docstring


def file_of(path: str) -> str:
    return path.strip("/") + "/index.html" if path.strip("/") else "index.html"


def posts_made(root: Path) -> set[str]:
    path = root / REGISTRY
    return set(json.loads(path.read_text()).get("files", [])) if path.is_file() else set()


def template_file(root: Path) -> str | None:
    """The site's page a post is best made from: an inner page with one H1 and the most text (not one a placement
    or a post made), an article rather than a service page (privacy, terms, contacts) when the site has one."""
    made = set(placement_pages(root)) | posts_made(root)
    candidates = [f for f in html_files(root) if f not in ("index.html", "404.html") and not f.startswith(".")
                  and f not in made][:TEMPLATE_CANDIDATES]  # fmt: skip
    scored = [(not SERVICE.search(f), markup.template_score(read(root, f)), f) for f in candidates]
    best = sorted((s for s in scored if s[1] > 0), key=lambda x: (not x[0], -x[1], x[2]))
    return best[0][2] if best else None


def listed(post: Post) -> render.Listed:
    when = post.published_at or post.publish_at
    return render.Listed(post.path, post.title, post.summary, when.date().isoformat())


def apply_published(site, root: Path) -> Applied:
    out = Applied()
    plan = PublishingPlan.objects.filter(site=site).first()
    posts = list(Post.objects.filter(site=site, status=Post.Status.PUBLISHED).order_by("-published_at", "-pk"))
    if plan is None or not posts or (root / REGISTRY).is_file():
        return out
    template_rel = template_file(root)
    if template_rel is None:
        out.notes.append("publishing: the site has no inner page with a main text to make posts from")
        return out
    template = read(root, template_rel)
    locale = site_locale(site)
    made: list[str] = []
    everyone = [listed(p) for p in posts]

    def put(rel: str, text: str) -> None:
        write(root, rel, text)
        made.append(rel)

    for post in posts:
        rel = file_of(post.path)
        try:
            if inside(root, rel).exists():
                out.notes.append(f"publishing: {post.path} is a page of the site already: post #{post.pk} left out")
                continue
            related = [p for p in everyone if p.path != post.path][: render.RELATED]
            put(rel, render.post_page(template, post, base_url=site.base_url, locale=locale, related=related,
                                      related_heading=plan.latest_heading or plan.hub_title))  # fmt: skip
        except (ValueError, OutsideSite) as exc:
            out.notes.append(f"publishing: post #{post.pk} ({post.path}) not made: {exc}")
    shown = [p for p in everyone if file_of(p.path) in made]
    hub = plan.hub_path
    if shown and hub:
        for path, page in render.hub_pages(template, shown, hub=hub, title=plan.hub_title, base_url=site.base_url,
                                           locale=locale).items():  # fmt: skip
            if inside(root, file_of(path)).exists():
                out.notes.append(f"publishing: {path} is a page of the site already: the hub is not made there")
                continue
            put(file_of(path), page)
        _link_hub(root, plan, shown, out)
    if shown:
        _sitemap(root, site, [(p.path, p.date) for p in shown] + ([(hub, shown[0].date)] if hub else []), out)
    write(root, REGISTRY, json.dumps({"files": sorted(made)}))
    out.changed += made
    refresh_manifest(root, out.changed)
    return out


def _link_hub(root: Path, plan: PublishingPlan, shown: list[render.Listed], out: Applied) -> None:
    """The newest posts on the home page and the hub in the site's menu."""
    if plan.home_latest and (root / "index.html").is_file():
        page = read(root, "index.html")
        heading = (plan.latest_heading or plan.hub_title) if plan.home_heading else ""
        new = render.home_with_latest(page, shown[: plan.home_latest], style=plan.home_style, heading=heading,
                                      hub=plan.hub_path, hub_title=plan.hub_title,
                                      hub_link=plan.home_hub_link or plan.nav == PublishingPlan.Nav.NONE)  # fmt: skip
        write(root, "index.html", new)
        out.changed.append("index.html")
    if plan.nav == PublishingPlan.Nav.NONE:
        return
    missing = 0
    for rel in html_files(root):
        if rel == "404.html":
            continue
        page = read(root, rel)
        new = markup.menu_link(page, plan.hub_path, plan.hub_title, plan.nav)
        if new is None:
            missing += 1
        elif new != page:
            write(root, rel, new)
            out.changed.append(rel)
    if missing:
        out.notes.append(f"publishing: {missing} page(s) have no {plan.nav} to link the articles from")


def _sitemap(root: Path, site, entries: list[tuple[str, str]], out: Applied) -> None:
    """Every new URL in the site's sitemap of pages; a site without one gets one, named in robots.txt."""
    host = site.domain.name
    rel = page_sitemap(root, host)
    if rel is None:
        rel = SITEMAP if not (root / SITEMAP).exists() else "sitemap-articles.xml"
        write(root, rel, EMPTY_SITEMAP)
        robots = root / "robots.txt"
        text = robots.read_text(errors="replace") if robots.is_file() else "User-agent: *\nAllow: /\n"
        write(root, "robots.txt", text.rstrip("\n") + f"\n\nSitemap: {site.base_url}/{rel}\n")
        out.changed.append("robots.txt")
    xml = read(root, rel)
    for path, day in entries:
        xml = markup.sitemap_with(xml, site.base_url.rstrip("/") + path, day or date.today().isoformat())
    write(root, rel, xml)
    out.changed.append(rel)
