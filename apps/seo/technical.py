"""Technical SEO of a built site, file by file, before anyone approves it.

Errors are defects a release must not ship with (no title or H1, a canonical pointing elsewhere, a broken
internal link, hreflang without a way back, a page missing from the sitemap, noindex on a page meant to be found,
invalid JSON-LD, robots.txt closing the site); they go into the release's problems and block its approval.
Warnings are worth a look (lengths, alt text, several H1s, skipped heading levels).
"""

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

TITLE_MAX, META = 70, (50, 160)


def url_path(href: str, base_url: str, here: str) -> str | None:
    """The site path an href points to, or None for another site, a mail link or an anchor."""
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
        return None
    absolute = urljoin(base_url.rstrip("/") + here, href)
    parts, base = urlsplit(absolute), urlsplit(base_url)
    if parts.netloc and parts.netloc != base.netloc:
        return None
    return parts.path or "/"


def exists(root: Path, path: str) -> bool:
    rel = path.lstrip("/")
    return (root / rel).is_file() or (root / rel / "index.html").is_file()


def page_path(rel: str) -> str:
    return "/" + rel.removesuffix("index.html") if rel.endswith("index.html") else "/" + rel


def audit(root: Path, base_url: str) -> dict:
    root = Path(root)
    errors, warnings = [], []
    pages = sorted(str(p.relative_to(root)) for p in root.rglob("*.html") if p.name != "404.html")
    robots = root / "robots.txt"
    robots_text = robots.read_text(encoding="utf-8") if robots.is_file() else ""
    named = re.search(r"(?im)^sitemap:\s*(\S+)", robots_text)
    sitemap_file = root / urlsplit(named.group(1)).path.lstrip("/") if named else root / "sitemap.xml"
    if not sitemap_file.is_file():
        sitemap_file = None
    in_sitemap = set()
    if sitemap_file is None:
        errors.append("the sitemap named in robots.txt (or sitemap.xml) is missing")
    else:
        for loc in re.findall(r"<loc>([^<]+)</loc>", sitemap_file.read_text(encoding="utf-8")):
            path = urlsplit(loc.strip()).path or "/"
            in_sitemap.add(path)
            if not exists(root, path):
                errors.append(f"sitemap.xml lists {path}, which does not exist")
    if not robots.is_file():
        errors.append("robots.txt: missing")
    else:
        text = robots_text
        groups = re.split(r"(?im)^user-agent:", text)
        for group in groups[1:]:
            agent = group.splitlines()[0].strip()
            if agent == "*" and re.search(r"(?im)^disallow:\s*/\s*$", group):
                errors.append("robots.txt closes the whole site to every crawler")
        if not re.search(r"(?im)^sitemap:\s*\S+", text):
            warnings.append("robots.txt does not name the sitemap")

    alternates_of: dict[str, set[tuple[str, str]]] = {}
    for rel in pages:
        here = page_path(rel)
        tree = LexborHTMLParser((root / rel).read_text(encoding="utf-8"))
        where = here

        title = tree.css_first("title")
        title = title.text().strip() if title else ""
        if not title:
            errors.append(f"{where}: no <title>")
        elif len(title) > TITLE_MAX:
            warnings.append(f"{where}: title is {len(title)} characters (up to {TITLE_MAX})")
        meta = tree.css_first('meta[name="description"]')
        meta = (meta.attributes.get("content") or "").strip() if meta else ""
        if not meta:
            errors.append(f"{where}: no meta description")
        elif not META[0] <= len(meta) <= META[1]:
            warnings.append(f"{where}: meta description is {len(meta)} characters ({META[0]}–{META[1]})")

        levels = [int(h.tag[1]) for h in tree.css("h1, h2, h3, h4, h5, h6")]
        if levels.count(1) == 0:
            errors.append(f"{where}: no H1")
        elif levels.count(1) > 1:
            warnings.append(f"{where}: {levels.count(1)} H1 headings")
        if any(b - a > 1 for a, b in zip(levels, levels[1:], strict=False)):
            warnings.append(f"{where}: headings skip a level")

        canonical = tree.css_first('link[rel="canonical"]')
        href = canonical.attributes.get("href") if canonical else None
        if not href:
            errors.append(f"{where}: no canonical")
        elif url_path(href, base_url, here) != here or not href.startswith(base_url.rstrip("/")):
            errors.append(f"{where}: canonical points to {href}")

        robots_meta = " ".join((m.attributes.get("content") or "").lower() for m in tree.css('meta[name="robots"]'))
        if "noindex" in robots_meta:
            errors.append(f"{where}: noindex")

        alts = set()
        for link in tree.css('link[rel="alternate"][hreflang]'):
            target = url_path(link.attributes.get("href") or "", base_url, here)
            alts.add((link.attributes.get("hreflang") or "", target or ""))
            if target is None or not exists(root, target):
                errors.append(f"{where}: hreflang {link.attributes.get('hreflang')} points to a missing page")
        alternates_of[here] = alts

        for img in tree.css("img"):
            if not (img.attributes.get("alt") or "").strip():
                warnings.append(f"{where}: an image without alt text ({img.attributes.get('src')})")
        for a in tree.css("a[href]"):
            target = url_path(a.attributes.get("href") or "", base_url, here)
            if target is not None and not exists(root, target):
                errors.append(f"{where}: broken link to {target}")

        for script in tree.css('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.text())
            except ValueError:
                errors.append(f"{where}: invalid JSON-LD")
                continue
            if not isinstance(data, dict) or "@context" not in data:
                errors.append(f"{where}: JSON-LD without @context")

        if sitemap_file is not None and here not in in_sitemap:
            errors.append(f"{where}: not in the sitemap")

    for here, alts in alternates_of.items():
        for lang, target in alts:
            if lang == "x-default" or target == here or target not in alternates_of:
                continue
            if not any(t == here for _, t in alternates_of[target]):
                errors.append(f"{here}: hreflang {lang} → {target} has no link back")

    return {"pages": len(pages), "errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}
