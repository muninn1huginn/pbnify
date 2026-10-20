"""Builds a static site from Site + BrandProfile + categories + articles.

Output: BUILD_ROOT/<domain>/<release>/ with index.html per directory, robots.txt, sitemap.xml,
favicon, and manifest.json. Every build is a new immutable release directory, which makes deploy
rollback a matter of switching a symlink.
"""

import hashlib
import html
import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from django.conf import settings
from django.utils import timezone
from jinja2 import Environment, FileSystemLoader, select_autoescape

from apps.sites.models import Article, Site, SiteCategory

from .i18n import NICHE_LABELS, STARTER_CATEGORIES, STRINGS, lang


@dataclass
class BuildResult:
    release: str
    path: Path
    files: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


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


def _favicon(brand) -> str:
    letter = html.escape((brand.brand_name or "?")[0].upper())
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f'<rect width="64" height="64" rx="14" fill="{brand.primary_color}"/>'
        f'<text x="32" y="44" font-size="36" text-anchor="middle" fill="{brand.secondary_color}" '
        f'font-family="Georgia,serif">{letter}</text></svg>'
    )


def build_site(site: Site, release: str | None = None) -> BuildResult:
    brand = site.brand
    code = lang(brand.locale)
    t = STRINGS[code]
    ensure_starter_categories(site)
    release = release or timezone.now().strftime("%Y%m%d%H%M%S%f")
    out = settings.BUILD_ROOT / site.domain.name / release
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
    nav = brand.navigation or [{"label": c.name, "href": f"/{c.slug}/"} for c in categories]
    common = {
        "brand": brand,
        "t": t,
        "nav": nav,
        "year": date.today().year,
        "has_contacts": has_contacts,
        "base_url": site.base_url,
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
    render("page.html", "about/index.html", page={"title": t["about"], "body_html": "".join(about_parts)})
    render("page.html", "privacy/index.html", page={"title": t["privacy"], "body_html": t["privacy_body"]})
    if has_contacts:
        rows = "".join(
            f"<p><strong>{html.escape(k)}:</strong> {html.escape(str(v))}</p>" for k, v in brand.contacts.items()
        )
        render("page.html", "contacts/index.html", page={"title": t["contacts"], "body_html": rows})
    render("page.html", "404.html", page={"title": "404", "body_html": f'<p><a href="/">{brand.brand_name}</a></p>'})

    files["assets/style.css"] = env.get_template("style.css").render(brand=brand)
    files["favicon.svg"] = _favicon(brand)
    files["robots.txt"] = f"User-agent: *\nAllow: /\n\nSitemap: {site.base_url}/sitemap.xml\n"
    urls = [p.removesuffix("index.html") for p in files if p.endswith("index.html")]
    files["sitemap.xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{site.base_url}/{u}</loc></url>\n" for u in sorted(urls))
        + "</urlset>\n"
    )

    for rel, content in files.items():
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    manifest = {rel: hashlib.sha256(c.encode()).hexdigest() for rel, c in sorted(files.items())}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    result = BuildResult(release=release, path=out, files=sorted(files))
    result.problems = validate_build(out)
    return result


HREF_RE = re.compile(r'(?:href|src)="([^"]+)"')


GENERATED_REQUIRED = ("index.html", "about/index.html", "privacy/index.html", "robots.txt", "sitemap.xml")
WAYBACK_REQUIRED = ("index.html", "robots.txt", "sitemap.xml")


def build_wayback(site: Site, release: str | None = None) -> BuildResult:
    """Release from a restored archive. Publishing requires verified rights and passed quality review."""
    from apps.wayback.services import require_rights

    plan = site.wayback_plan
    require_rights(plan)
    if not plan.quality_ok or not plan.output_dir:
        raise ValueError("Відновлений сайт не пройшов перевірку якості або ще не оброблений")
    release = release or timezone.now().strftime("%Y%m%d%H%M%S%f")
    out = settings.BUILD_ROOT / site.domain.name / release
    shutil.copytree(plan.output_dir, out)
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    manifest = {rel: hashlib.sha256((out / rel).read_bytes()).hexdigest() for rel in files}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return BuildResult(release=release, path=out, files=files, problems=validate_build(out, WAYBACK_REQUIRED))


def validate_build(root: Path, required: tuple[str, ...] = GENERATED_REQUIRED) -> list[str]:
    """Pre-publish checks that need no network: internal links resolve, no archive.org leftovers."""
    problems = []
    for page in root.rglob("*.html"):
        text = page.read_text(encoding="utf-8", errors="replace")
        if "web.archive.org" in text or "archive.org/web" in text:
            problems.append(f"{page.relative_to(root)}: залишки archive.org")
        for href in HREF_RE.findall(text):
            if re.match(r"^([a-z][a-z0-9+.-]*:|//|#)", href, re.I):
                continue  # external, data:, mailto:, anchors
            path = href.split("#")[0].split("?")[0]
            if not path:
                continue
            base = root if path.startswith("/") else page.parent
            target = (base / path.lstrip("/")).resolve()
            if not (target.is_file() or (target / "index.html").is_file()):
                problems.append(f"{page.relative_to(root)}: бите внутрішнє посилання {href}")
    for name in required:
        if not (root / name).is_file():
            problems.append(f"відсутній {name}")
    return problems
