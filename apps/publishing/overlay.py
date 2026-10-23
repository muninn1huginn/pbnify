"""A site's published posts applied to a build of it: called by every deploy's build (apps.deploy.services.build),
for any kind of site, after the site's own content and before Link Placement (whose links may go into a post).

What it adds: the posts' pages, the hub (paged), the newest posts on the home page, the hub in a menu, every new
URL in the sitemap (one is made if the site has none). Which files it made is kept in
REGISTRY, a dot-file the node never serves; a build that has it was applied already.

A post that cannot be made is left out, never a failed build: the rest of the site still deploys. Why it was
left out is kept in the REGISTRY ("failed"), where the post's check after the deploy reads it (schedule.confirm):
the post fails with that reason and an incident.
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
TEMPLATES = 3  # the best pages a post is tried on, in turn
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
    """The build's file of an address: /x.html is x.html, /x/ is x/index.html."""
    if path.endswith(".html"):
        return path.lstrip("/")
    return path.strip("/") + "/index.html" if path.strip("/") else "index.html"


def url_path(rel: str) -> str:
    return "/" + rel.removesuffix("index.html")


def registry(root: Path) -> dict:
    """{"files": [made], "failed": {post id: why}} of a build (empty when posts were not applied to it)."""
    path = root / REGISTRY
    return json.loads(path.read_text()) if path.is_file() else {}


def posts_made(root: Path) -> set[str]:
    return set(registry(root).get("files", []))


def templates(root: Path) -> list[str]:
    """The site's pages a post is best made from, best first: inner pages with one H1 and the most text (not one a
    placement or a post made), articles before service pages (privacy, terms, contacts)."""
    made = set(placement_pages(root)) | posts_made(root)
    candidates = [f for f in html_files(root) if f not in ("index.html", "404.html") and not f.startswith(".")
                  and f not in made][:TEMPLATE_CANDIDATES]  # fmt: skip
    scored = [(not SERVICE.search(f), markup.template_score(read(root, f)), f) for f in candidates]
    best = sorted((s for s in scored if s[1] > 0), key=lambda x: (not x[0], -x[1], x[2]))
    return [f for _, _, f in best[:TEMPLATES]]


def template_pages(root: Path) -> list[render.Template]:
    """The templates' pages, each with its own address (its relative links and images are relative to it)."""
    return [render.Template(url_path(rel), read(root, rel)) for rel in templates(root)]


def listed(post: Post) -> render.Listed:
    when = post.published_at or post.publish_at
    return render.Listed(post.path, post.title, post.summary, when.date().isoformat(), post.cluster)


def apply_published(site, root: Path) -> Applied:
    out = Applied()
    plan = PublishingPlan.objects.filter(site=site).first()
    posts = list(Post.objects.filter(site=site, status__in=Post.IN_SITE).order_by("-published_at", "-pk"))
    if plan is None or not posts or (root / REGISTRY).is_file():
        return out
    models = template_pages(root)
    failed: dict[int, str] = {}
    if not models:
        failed = {p.pk: "the site has no inner page with a main text to make it from" for p in posts}
        out.notes.append("publishing: the site has no inner page with a main text to make posts from")
        write(root, REGISTRY, json.dumps({"files": [], "failed": failed}))
        return out
    template = models[0]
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
                raise ValueError(f"{post.path} is a page of the site already")
            put(rel, render.post_page_any(models, post, base_url=site.base_url, locale=locale,
                                          related=render.related(everyone, post.path, post.cluster),
                                          related_heading=plan.latest_heading or plan.hub_title))  # fmt: skip
        except (ValueError, OutsideSite) as exc:
            failed[post.pk] = str(exc)[:300]
            out.notes.append(f"publishing: post #{post.pk} ({post.path}) left out: {exc}")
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
    write(root, REGISTRY, json.dumps({"files": sorted(made), "failed": failed}))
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
