"""Builds a static site from Site + BrandProfile + categories + articles.

Output: BUILD_ROOT/<domain>/<release>/ with index.html per directory, robots.txt, a sitemap, a favicon
and .manifest.json (hidden: Caddy never serves dot-files). Paths, markup and wording follow the site's
look (see look.py). Every build is a new immutable release directory, which makes deploy rollback a
matter of switching a symlink.
"""

import hashlib
import html
import json
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from jinja2 import Environment, FileSystemLoader, select_autoescape
from selectolax.lexbor import LexborHTMLParser

from apps.core.links import broken_links
from apps.domains.models import domain_dir
from apps.sites.models import Article, Site, SiteCategory
from apps.wayback.postprocess import write_meta_files

from .i18n import NICHE_LABELS, STARTER_CATEGORIES, lang, strings
from .look import Look


@dataclass
class BuildResult:
    release: str
    path: Path
    files: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    source: str = ""  # what it was made from, when that is another site's release (an hreflang copy)


def ensure_starter_categories(site: Site) -> None:
    if site.categories.exists():
        return
    brand = site.brand
    table = STARTER_CATEGORIES[lang(brand.locale)]
    for i, (name, slug) in enumerate(table.get(brand.cosmetic_niche, table["_default"])):
        SiteCategory.objects.get_or_create(site=site, slug=slug, defaults={"name": name, "order": i})


def _template_dir(site: Site) -> Path:
    name = site.template.path if site.template else "editorial-classic"
    return settings.SITE_TEMPLATES_DIR / name


def build_site(site: Site, release: str | None = None) -> BuildResult:
    brand = site.brand
    code = lang(brand.locale)
    look = Look.for_site(site)
    style = look.brand_style(brand)
    t = strings(code, look.seed)
    ensure_starter_categories(site)
    release = release or timezone.now().strftime("%Y%m%d%H%M%S%f")
    out = domain_dir(settings.BUILD_ROOT, site.domain.name) / release
    out.mkdir(parents=True, exist_ok=True)

    env = Environment(loader=FileSystemLoader(_template_dir(site)), autoescape=select_autoescape(["html"]))
    categories = list(site.categories.order_by("order"))
    publishable = (
        site.articles.filter(status__in=[Article.Status.APPROVED, Article.Status.PUBLISHED])
        .select_related("category")
        .order_by("-published_at", "title")
    )
    articles = [
        {
            "title": a.title,
            "slug": a.slug,
            "summary": a.summary,
            "body_html": a.body_html,
            "author_name": a.author_name,
            "published": a.published_at.date().isoformat() if a.published_at else "",
            "category_slug": a.category.slug if a.category else "articles",
            "category_name": a.category.name if a.category else "",
        }
        for a in publishable
    ]
    has_contacts = bool(brand.contacts)
    slugs = look.slugs
    nav = brand.navigation or [{"label": c.name, "href": f"/{c.slug}/"} for c in categories]
    common = {
        "brand": brand,
        "t": t,
        "nav": nav,
        "year": date.today().year,
        "has_contacts": has_contacts,
        "base_url": site.base_url,
        "look": look,
        "copyright": look.copyright_line(brand.brand_name, date.today().year, site.created_at.year),
    }
    files: dict[str, str] = {}

    def render(tpl: str, path: str, **ctx):
        files[path] = env.get_template(tpl).render(page_path="/" + path.removesuffix("index.html"), **common, **ctx)

    render("index.html", "index.html", categories=categories, articles=articles)
    for c in categories:
        items = [a for a in articles if a["category_slug"] == c.slug]
        render("category.html", f"{c.slug}/index.html", category=c, items=items)
    for a in articles:
        render("article.html", f"{a['category_slug']}/{a['slug']}/index.html", article=a)

    niche = NICHE_LABELS[code].get(brand.cosmetic_niche, brand.cosmetic_niche)
    about_parts = [
        f"<p>{html.escape(brand.positioning)}</p>"
        if brand.positioning
        else f"<p>{html.escape(t['about_fallback'].format(brand=brand.brand_name, niche=niche))}</p>"
    ]
    # Only verified business facts are rendered; nothing is invented.
    about_parts += [f"<p>{html.escape(str(fact))}</p>" for fact in brand.verified_business_facts]
    render("page.html", f"{slugs['about']}/index.html", page={"title": t["about"], "body_html": "".join(about_parts)})
    render("page.html", f"{slugs['privacy']}/index.html", page={"title": t["privacy"], "body_html": t["privacy_body"]})
    if has_contacts:
        rows = "".join(
            f"<p><strong>{html.escape(k)}:</strong> {html.escape(str(v))}</p>" for k, v in brand.contacts.items()
        )
        render("page.html", f"{slugs['contacts']}/index.html", page={"title": t["contacts"], "body_html": rows})
    home = f'<p><a href="/">{html.escape(t["home"])}</a></p>'
    render("page.html", "404.html", page={"title": t["not_found"], "body_html": home})

    files[look.css_path] = env.get_template("style.css").render(brand=brand, look=look, s=style)
    files[look.favicon_path] = look.favicon_svg((brand.brand_name or "?")[0].upper(), style["primary"],
                                                style["background"])  # fmt: skip
    files["robots.txt"] = look.robots_txt(site.base_url)
    dates = {f"{a['category_slug']}/{a['slug']}/": a["published"] for a in articles}
    newest = max(dates.values(), default="")
    urls = sorted(p.removesuffix("index.html") for p in files if p.endswith("index.html"))
    files[look.sitemap_path] = look.sitemap_xml(site.base_url, [(u, dates.get(u) or newest) for u in urls])

    for rel, content in files.items():
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    manifest = {rel: hashlib.sha256(c.encode()).hexdigest() for rel, c in sorted(files.items())}
    (out / MANIFEST).write_text(json.dumps(manifest, indent=1))
    result = BuildResult(release=release, path=out, files=sorted(files))
    required = ("index.html", f"{slugs['about']}/index.html", f"{slugs['privacy']}/index.html", "robots.txt",
                look.sitemap_path)  # fmt: skip
    result.problems = validate_build(out, required)
    return result


MANIFEST = ".manifest.json"
GENERATED_REQUIRED = ("index.html", "about/index.html", "privacy/index.html", "robots.txt", "sitemap.xml")
WAYBACK_REQUIRED = ("index.html", "robots.txt")


def build_wayback(site: Site, release: str | None = None) -> BuildResult:
    """Release from a restored archive. Publishing requires a passed quality review."""
    plan = site.wayback_plan
    if not plan.quality_ok or not plan.output_dir:
        raise ValueError("Restored site has not passed quality review or is not processed yet")
    release = release or timezone.now().strftime("%Y%m%d%H%M%S%f")
    out = domain_dir(settings.BUILD_ROOT, site.domain.name) / release
    shutil.copytree(plan.output_path, out)
    look = Look.for_site(site)
    write_meta_files(out, site.domain.name, look)
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    manifest = {rel: hashlib.sha256((out / rel).read_bytes()).hexdigest() for rel in files}
    (out / MANIFEST).write_text(json.dumps(manifest, indent=1))
    problems = validate_build(out, (*WAYBACK_REQUIRED, look.sitemap_path))
    return BuildResult(release=release, path=out, files=files, problems=problems)


def build_migrated(site: Site, release: str | None = None) -> BuildResult:
    """Release from a migrated site: the approved artifact exactly (checked against its checksum): the build the
    preview showed and the admin approved, never a newer one (apps.migration)."""
    from apps.migration.build import verified

    job = getattr(site, "migration", None)
    if job is None or not job.approved_hash:
        raise ValueError("The migrated site has no approved build: import it and approve the result first")
    release = release or timezone.now().strftime("%Y%m%d%H%M%S%f")
    out = domain_dir(settings.BUILD_ROOT, site.domain.name) / release
    shutil.copytree(verified(job, job.approved_hash), out)  # as approved: its sitemap and robots are in it
    look = Look.for_site(site)
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    manifest = {rel: hashlib.sha256((out / rel).read_bytes()).hexdigest() for rel in files}
    (out / MANIFEST).write_text(json.dumps(manifest, indent=1))
    problems = validate_build(out, (*WAYBACK_REQUIRED, look.sitemap_path))
    return BuildResult(release=release, path=out, files=files, problems=problems)


def validate_build(root: Path, required: tuple[str, ...] = GENERATED_REQUIRED) -> list[str]:
    """Pre-publish checks that need no network: internal links resolve, no archive.org leftovers."""
    problems = []
    for page in root.rglob("*.html"):
        text = page.read_text(encoding="utf-8", errors="replace")
        if "web.archive.org" in text or "archive.org/web" in text:
            problems.append(f"{page.relative_to(root)}: archive.org leftovers")
        for _, _, href in broken_links(root, page, LexborHTMLParser(text)):
            problems.append(f"{page.relative_to(root)}: broken internal link {href}")
    for name in required:
        if not (root / name).is_file():
            problems.append(f"missing {name}")
    return problems
