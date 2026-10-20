"""Turn raw archived files into a clean static site (spec 5.6) and measure its quality.

URL rewriting follows wmd-straw url_rewrite.rb (StrawberryMaster & contributors, MIT), extended to:
produce paths relative to the current file, fix or drop broken internal links, strip trackers/ads,
forms and dead scripts, normalise every page to UTF-8, generate directory indexes, sitemap and robots.
"""

import posixpath
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from .ids import local_relpath
from .requisites import WAYBACK_PREFIX
from .scope import Scope

TRACKERS = re.compile(
    r"google-analytics\.com|googletagmanager\.com|gtag\(|\bga\(|_gaq|urchin\.js|adsbygoogle|googlesyndication|"
    r"doubleclick\.net|mc\.yandex|metrika|yandex\.ru/watch|connect\.facebook\.net|fbevents|fbq\(|hotjar|"
    r"statcounter|histats|liveinternet|top\.mail\.ru|top100\.ru|quantserve|scorecardresearch|addthis|sharethis|"
    r"clicky\.com|woopra|mixpanel|chartbeat|criteo|taboola|outbrain|adnxs|amazon-adsystem|adform",
    re.I,
)
ARCHIVE_LEFTOVER = re.compile(r"web\.archive\.org|archive\.org/web|wombat\.js|__wm\.|_wb_wombat|wm-ipp", re.I)
URL_ATTRS = ("href", "src", "data-src", "data-url", "poster", "background")
CSS_URL = re.compile(r"url\(\s*(['\"]?)([^'\")]+)\1\s*\)", re.I)
META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([\w-]+)""", re.I)
STYLE_BLOCK = re.compile(r"(<style[^>]*>)(.*?)(</style>)", re.I | re.S)
META_CHARSET_TAG = re.compile(r"<meta[^>]+(?:charset\s*=|http-equiv\s*=\s*[\"']?content-type)[^>]*>", re.I)
HEAD_OPEN = re.compile(r"<head[^>]*>", re.I)
ASSET_TAGS = {"img", "script", "link", "source", "video", "audio", "iframe", "embed", "input"}


@dataclass
class Report:
    pages: int = 0
    internal_links: int = 0
    broken_links_fixed: int = 0
    broken_links_removed: int = 0
    missing_assets_removed: int = 0
    trackers_removed: int = 0
    forms_removed: int = 0
    dead_scripts_removed: int = 0
    external_links: int = 0
    generated_indexes: list[str] = field(default_factory=list)
    leftovers: list[str] = field(default_factory=list)


def decode_html(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    match = META_CHARSET.search(data[:4096])
    for enc in ([match.group(1).decode("ascii", "ignore")] if match else []) + ["cp1251", "cp1252"]:
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


class Rewriter:
    def __init__(self, root: Path, scope: Scope, report: Report):
        self.root = root
        self.scope = scope
        self.report = report

    def exists(self, rel: str) -> bool:
        p = self.root / rel
        return p.is_file() or (p / "index.html").is_file()

    def resolve(self, url: str, page_url: str) -> tuple[str, str] | None:
        """Archived/absolute/relative URL -> (local relpath, fragment) for same-site URLs, else None."""
        url = url.strip()
        if not url or url.startswith(("#", "data:", "mailto:", "tel:", "javascript:")):
            return None
        url = WAYBACK_PREFIX.sub("", url)
        absolute = urljoin(page_url, url)
        if not self.scope.in_site(absolute):
            return None
        fragment = urlsplit(absolute).fragment
        return local_relpath(self.scope.file_id(absolute.split("#")[0])), fragment

    @staticmethod
    def relative(from_rel: str, to_rel: str, fragment: str = "") -> str:
        start = posixpath.dirname(from_rel) or "."
        target = to_rel
        pretty = target.endswith("index.html")
        if pretty:
            target = target[: -len("index.html")] or "."
        rel = posixpath.relpath(target, start)
        if pretty:
            rel = "./" if rel == "." else rel.rstrip("/") + "/"
        return rel + (f"#{fragment}" if fragment else "")

    def nearest_existing(self, rel: str) -> str | None:
        """Closest existing ancestor page, but never the homepage (a link to '/' would mislead)."""
        parts = rel.split("/")[:-1]
        while len(parts) > 1:
            parts.pop()
            candidate = "/".join(parts) + "/index.html"
            if (self.root / candidate).is_file():
                return candidate
        return None


def _remove_all(nodes, unwrap=()) -> None:
    """Unwrap links first (their children survive), then remove top-most doomed nodes only."""
    doomed_ids = {n.mem_id for n in nodes}
    for node in reversed(list(unwrap)):
        if node.mem_id not in doomed_ids:
            node.unwrap()
    for node in nodes:
        node.decompose()


def process_html(path: Path, rel: str, page_url: str, rw: Rewriter) -> None:
    report = rw.report
    tree = LexborHTMLParser(decode_html(path.read_bytes()))
    doomed = []
    for node in tree.css("script"):
        src = node.attributes.get("src") or ""
        text = node.text() or ""
        if ARCHIVE_LEFTOVER.search(src) or ARCHIVE_LEFTOVER.search(text):
            doomed.append(node)
        elif TRACKERS.search(src) or TRACKERS.search(text):
            doomed.append(node)
            report.trackers_removed += 1
        elif src and not rw.resolve(src, page_url):
            doomed.append(node)  # third-party script from a dead era: not reproducible, possibly unsafe
            report.dead_scripts_removed += 1
    for node in tree.css("noscript, iframe, img, link"):
        attrs = " ".join(v or "" for v in node.attributes.values())
        if TRACKERS.search(attrs) or ARCHIVE_LEFTOVER.search(attrs):
            doomed.append(node)
            report.trackers_removed += 1
    for node in tree.css("form"):
        doomed.append(node)
        report.forms_removed += 1
    doomed += tree.css('[id^="wm-"], [id^="donato"]')
    if tree.root is not None:
        doomed += [n for n in tree.root.traverse(include_text=False)
                   if n.tag == "-comment" and ARCHIVE_LEFTOVER.search(n.html or "")]  # fmt: skip
    _remove_all(_dedupe(doomed))

    doomed, unwrap = [], []
    for node in tree.css("*"):
        for attr in URL_ATTRS:
            value = node.attributes.get(attr)
            if not value:
                continue
            resolved = rw.resolve(value, page_url)
            if resolved is None:
                if attr == "href" and value.startswith("http"):
                    report.external_links += 1
                continue
            target, fragment = resolved
            if node.tag == "a":
                report.internal_links += 1
            if rw.exists(target):
                node.attrs[attr] = rw.relative(rel, target, fragment)
            elif node.tag == "a":
                fallback = rw.nearest_existing(target)
                if fallback:
                    node.attrs[attr] = rw.relative(rel, fallback)
                    report.broken_links_fixed += 1
                else:
                    unwrap.append(node)
                    report.broken_links_removed += 1
            elif node.tag in ASSET_TAGS:
                doomed.append(node)
                report.missing_assets_removed += 1
            else:
                node.attrs[attr] = rw.relative(rel, target, fragment)
        if node.attributes.get("srcset") is not None:
            del node.attrs["srcset"]  # src is already rewritten; srcset candidates are rarely all archived
        style = node.attributes.get("style")
        if style and "url(" in style:
            node.attrs["style"] = rewrite_css(style, rel, page_url, rw)
    _remove_all(_dedupe(doomed), unwrap)

    html = tree.html or ""
    html = STYLE_BLOCK.sub(lambda m: m.group(1) + rewrite_css(m.group(2), rel, page_url, rw) + m.group(3), html)
    html = META_CHARSET_TAG.sub("", html)
    html = HEAD_OPEN.sub(lambda m: m.group(0) + '<meta charset="utf-8">', html, count=1)
    html = WAYBACK_PREFIX.sub("", html)
    path.write_text(html, encoding="utf-8")
    report.pages += 1


def _dedupe(nodes):
    """Unique nodes, minus those inside another doomed node (removing the ancestor removes them)."""
    ids = {n.mem_id for n in nodes}
    out, seen = [], set()
    for n in nodes:
        if n.mem_id in seen:
            continue
        seen.add(n.mem_id)
        parent, inside = n.parent, False
        while parent is not None:
            if parent.mem_id in ids:
                inside = True
                break
            parent = parent.parent
        if not inside:
            out.append(n)
    return out


def rewrite_css(css: str, rel: str, base_url: str, rw: Rewriter) -> str:
    def repl(m):
        resolved = rw.resolve(m.group(2), base_url)
        if resolved is None:
            return m.group(0)
        target, _ = resolved
        if not rw.exists(target):
            rw.report.missing_assets_removed += 1
            return "url()"
        return f'url("{rw.relative(rel, target)}")'

    return CSS_URL.sub(repl, css)


def process_site(raw: Path, out: Path, scope: Scope, page_urls: dict[str, str], domain: str) -> Report:
    """raw -> out. page_urls maps output relpath -> original URL (for resolving relative links)."""
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(raw, out)
    report = Report()
    rw = Rewriter(out, scope, report)
    for path in sorted(out.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(out).as_posix()
        page_url = page_urls.get(rel, f"http://{scope.host}/{rel}")
        suffix = path.suffix.lower()
        if suffix in (".html", ".htm") or (rel.endswith("/index.html")) or rel == "index.html":
            process_html(path, rel, page_url, rw)
        elif suffix == ".css":
            path.write_text(rewrite_css(decode_html(path.read_bytes()), rel, page_url, rw), encoding="utf-8")
        elif suffix == ".js":
            path.write_text(WAYBACK_PREFIX.sub("", decode_html(path.read_bytes())), encoding="utf-8")

    generate_directory_indexes(out, report)
    write_meta_files(out, domain)
    for path in out.rglob("*"):
        if path.is_file() and path.suffix.lower() in (".html", ".htm", ".css", ".js"):
            if ARCHIVE_LEFTOVER.search(path.read_text(encoding="utf-8", errors="ignore")):
                report.leftovers.append(path.relative_to(out).as_posix())
    return report


def generate_directory_indexes(out: Path, report: Report) -> None:
    for directory in sorted(p for p in out.rglob("*") if p.is_dir()):
        if (directory / "index.html").exists():
            continue
        pages = sorted(
            p for p in directory.iterdir()
            if (p.is_file() and p.suffix in (".html", ".htm")) or (p / "index.html").is_file()
        )  # fmt: skip
        if not pages:
            continue
        items = "".join(f'<li><a href="{p.name}{"/" if p.is_dir() else ""}">{_page_title(p)}</a></li>' for p in pages)
        title = directory.name.replace("-", " ").replace("_", " ").capitalize()
        (directory / "index.html").write_text(
            f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>'
            f"<body><h1>{title}</h1><ul>{items}</ul></body></html>",
            encoding="utf-8",
        )
        report.generated_indexes.append(directory.relative_to(out).as_posix())


def _page_title(p: Path) -> str:
    f = p / "index.html" if p.is_dir() else p
    node = LexborHTMLParser(f.read_text(encoding="utf-8", errors="ignore")).css_first("title")
    return (node.text(strip=True) if node else "") or p.stem


def write_meta_files(out: Path, domain: str) -> None:
    pages = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.html") if p.name != "404.html")
    locs = []
    for rel in pages:
        path = rel[: -len("index.html")] if rel.endswith("index.html") else rel
        locs.append(f"  <url><loc>https://{domain}/{path}</loc></url>")
    (out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(locs) + "\n</urlset>\n",
        encoding="utf-8",
    )  # fmt: skip
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: https://{domain}/sitemap.xml\n")
    if not (out / "404.html").exists():
        (out / "404.html").write_text(
            '<!doctype html><html><head><meta charset="utf-8"><title>404</title></head>'
            '<body><h1>404</h1><p><a href="/">↩</a></p></body></html>',
            encoding="utf-8",
        )
