"""Turn raw archived files into a clean, self-contained static site (spec 5.6) and measure it.

URL rewriting follows wmd-straw url_rewrite.rb (StrawberryMaster & contributors, MIT), extended to:
produce paths relative to the current file, fix or drop broken internal links, normalise pages to UTF-8,
generate directory indexes, sitemap and robots.

Third-party policy (see sanitize.py): analytics/trackers/ads are removed wherever they hide; library
CDN files are served locally from the archive; every other resource that a browser would fetch from
another host is removed; outbound hyperlinks follow the plan's policy (remove / nofollow / keep). A
final audit lists anything external that is left; the quality check sends such sites to review.
"""

import posixpath
import re
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from apps.builder.look import Look
from apps.core.links import broken_links
from apps.deploy.caddy import BLOCKED_FILES

from .classify import classify_html, dead_page
from .ids import local_relpath
from .malware import clamav_scan, hidden_spam_links, leaves_site, outdated_library, script_threat
from .requisites import WAYBACK_PREFIX
from .sanitize import (
    CSS_URL,
    DROP_LINK_RELS,
    TRACKERS,
    VERIFICATION_META,
    audit_css,
    audit_html,
    css_url,
    host_of,
    injects_external,
    is_external,
)
from .scope import Scope

ARCHIVE_LEFTOVER = re.compile(r"web\.archive\.org|archive\.org/web|wombat\.js|__wm\.|_wb_wombat|wm-ipp", re.I)
URL_ATTRS = ("href", "src", "data-src", "data-url", "poster", "background")
META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([\w-]+)""", re.I)
STYLE_BLOCK = re.compile(r"(<style[^>]*>)(.*?)(</style>)", re.I | re.S)
META_CHARSET_TAG = re.compile(r"<meta[^>]+(?:charset\s*=|http-equiv\s*=\s*[\"']?content-type)[^>]*>", re.I)
HEAD_OPEN = re.compile(r"<head[^>]*>", re.I)
ASSET_TAGS = {"img", "script", "link", "source", "video", "audio", "iframe", "embed", "input", "track"}
PLUGIN_TAGS = "object, embed, applet"  # Flash/Java/ActiveX: dead technology, never restored
EVENT_ATTR = re.compile(r"^on[a-z]+$")
# IE conditional comments: no current browser reads them, and their links/scripts are never rewritten.
# "Downlevel-revealed" ones (<!--[if !IE]><!--> ... <!--<![endif]-->) wrap markup meant for every
# other browser, so only their markers go; "downlevel-hidden" ones go whole.
IE_REVEALED_MARKER = re.compile(r"<!--\[if[^\]]*\]><!-->|<!--<!\[endif\]-->", re.I)
IE_HIDDEN_BLOCK = re.compile(r"<!--\[if[^\]]*\]>.*?<!\[endif\]-->", re.I | re.S)
CSS_IMPORT_STRING = re.compile(r"""@import\s+(['"])([^'"]+)\1([^;]*);?""", re.I)
CSS_IMPORT_EXTERNAL = re.compile(r"@import\s+(?:url\()?\s*['\"]?((?:https?:)?//[^'\")\s;]+)['\"]?\)?[^;]*;?", re.I)


@dataclass
class Report:
    pages: int = 0
    internal_links: int = 0
    broken_links_fixed: int = 0
    broken_links_removed: int = 0
    missing_assets_removed: int = 0  # references dropped, counted per page
    missing_assets: list[str] = field(default_factory=list)  # distinct files those references pointed to
    sensitive_files_removed: list[str] = field(default_factory=list)  # dumps, backups, configs, dotfiles
    malware_removed: list[str] = field(default_factory=list)  # "<file>: <signature>" (scripts, handlers, redirects)
    hidden_link_blocks_removed: list[str] = field(default_factory=list)  # injected SEO spam, "<page>: N links"
    spam_pages: list[str] = field(default_factory=list)  # "<page>: casino, pharma" — kept, but sent to review
    outdated_libraries: list[str] = field(default_factory=list)  # "<file>: jQuery 1.4.2 (known XSS, ...)"
    scripts_removed: int = 0  # "no JavaScript" mode: script tags, handlers and javascript: links
    script_files_removed: int = 0
    clamav: dict = field(default_factory=dict)
    cms_links_removed: int = 0  # <link> to feeds, oEmbed, wp-json, next/prev: not files a static site has
    ie_conditionals_removed: int = 0
    comments_removed: int = 0
    links_swept: int = 0  # broken internal links the final pass still found (already counted above too)
    trackers_removed: int = 0
    tracking_attributes_removed: int = 0
    tracking_js_files_neutralized: int = 0
    external_resources_removed: int = 0
    embeds_removed: int = 0
    verification_meta_removed: int = 0
    forms_removed: int = 0
    dead_scripts_removed: int = 0
    external_links: int = 0
    outbound_links_removed: int = 0
    outbound_links_nofollowed: int = 0
    outbound_domains: dict = field(default_factory=dict)
    localized_cdn_files: int = 0
    generated_indexes: list[str] = field(default_factory=list)
    dead_pages_removed: list[str] = field(default_factory=list)  # "<page>: not found (soft 404)": deleted, links swept
    dead_homepage: str = ""  # the home page is such a page: kept (a site needs one), sent to review
    leftovers: list[str] = field(default_factory=list)
    external_leftovers: list[str] = field(default_factory=list)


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
    def __init__(self, root: Path, scope: Scope, report: Report, outbound: str = "remove", strip_scripts=False):
        self.root = root
        self.strip_scripts = strip_scripts
        self.scope = scope
        self.report = report
        self.outbound = outbound
        self.site_hosts = scope.site_hosts()
        self._outbound_domains: Counter[str] = Counter()
        self._missing: set[str] = set()

    def missing_asset(self, rel: str) -> None:
        self.report.missing_assets_removed += 1
        self._missing.add(rel)

    def exists(self, rel: str) -> bool:
        return _is_file(self.root / rel) or _is_file(self.root / rel / "index.html")

    def resolve(self, url: str, page_url: str, *, asset: bool = False) -> tuple[str, str] | None:
        """Archived/absolute/relative URL -> (local relpath, fragment) for same-site URLs, else None.

        With asset=True, files on library CDNs also resolve (to their localized /_ext/ copy).
        """
        url = url.strip()
        if not url or url.lower().startswith(("#", "%23", "data:", "mailto:", "tel:", "javascript:")):
            return None  # %23: a fragment written encoded (inside SVG markup), not a file
        url = WAYBACK_PREFIX.sub("", url)
        absolute = urljoin(page_url, url)
        if not (self.scope.in_site(absolute) or (asset and self.scope.is_localizable_asset(absolute))):
            return None
        fragment = urlsplit(absolute).fragment
        return local_relpath(self.scope.file_id(absolute.split("#")[0])), fragment

    @staticmethod
    def relative(from_rel: str, to_rel: str, fragment: str = "") -> str:
        start = posixpath.dirname(from_rel) or "."
        target = to_rel
        pretty = posixpath.basename(target) == "index.html"  # not "workshopindex.html"
        if pretty:
            target = target[: -len("index.html")] or "."
        rel = posixpath.relpath(target, start)
        if pretty:
            rel = "./" if rel == "." else rel.rstrip("/") + "/"
        return rel + (f"#{fragment}" if fragment else "")

    def is_external(self, url: str, page_url: str) -> bool:
        return is_external(WAYBACK_PREFIX.sub("", url.strip()), page_url, self.site_hosts)

    def is_external_in_code(self, code: str, page_url: str) -> bool:
        return injects_external(code, page_url, self.site_hosts)

    def outbound_link(self, node, href: str, page_url: str, unwrap: list) -> None:
        """Hyperlink to another site, handled by the plan's outbound policy."""
        self.report.external_links += 1
        self._outbound_domains[host_of(urljoin(page_url, href)).removeprefix("www.")] += 1
        if self.outbound == "remove":
            unwrap.append(node)  # the anchor text stays, the link goes
            self.report.outbound_links_removed += 1
        elif self.outbound == "nofollow":
            node.attrs["rel"] = "nofollow noopener noreferrer"
            self.report.outbound_links_nofollowed += 1

    def nearest_existing(self, rel: str) -> str | None:
        """Closest existing ancestor page, but never the homepage (a link to '/' would mislead)."""
        parts = rel.split("/")[:-1]
        while len(parts) > 1:
            parts.pop()
            candidate = "/".join(parts) + "/index.html"
            if _is_file(self.root / candidate):
                return candidate
        return None


def _is_file(path: Path) -> bool:
    """A "link" can be a pasted chunk of HTML: a name too long (or otherwise impossible) is simply not a file."""
    try:
        return path.is_file()
    except OSError:
        return False


def _remove_all(nodes, unwrap=()) -> None:
    """Unwrap links first (their children survive), then remove top-most doomed nodes only."""
    doomed_ids = {n.mem_id for n in nodes}
    for node in reversed(list(unwrap)):
        if node.mem_id not in doomed_ids:
            node.unwrap()
    for node in nodes:
        node.decompose()


def _strip_malware(tree, rel: str, page_url: str, rw: Rewriter) -> list:
    """Injected malware and SEO spam in the page itself; returns the nodes to remove."""
    report, doomed = rw.report, []
    for node in tree.css("script"):
        text = node.text() or ""
        if TRACKERS.search(text) or TRACKERS.search(node.attributes.get("src") or ""):
            continue  # e.g. the old GA loader document.write(unescape(...)): removed below as a tracker
        threat = script_threat(text, page_url, rw.site_hosts)
        if threat:
            doomed.append(node)
            report.malware_removed.append(f"{rel}: {threat}")
    for node in tree.css("*"):
        for attr, value in list(node.attributes.items()):
            if attr.lower().startswith("on") and value:
                threat = script_threat(value, page_url, rw.site_hosts, event=attr)
                if threat:
                    del node.attrs[attr]
                    report.malware_removed.append(f"{rel}: {threat} in {attr}")
    for node in tree.css("[style]"):
        links = hidden_spam_links(node, page_url, rw.site_hosts)
        if links:
            doomed.append(node)
            report.hidden_link_blocks_removed.append(f"{rel}: {links} links")
    return doomed


def _strip_scripts(tree, report: Report) -> None:
    """'No JavaScript' mode: nothing executable is left (Caddy then forbids scripts as well)."""
    for node in tree.css("script"):
        node.decompose()
        report.scripts_removed += 1
    for node in tree.css("noscript"):
        node.unwrap()  # the no-script fallback is now what everyone sees
    for node in tree.css("*"):
        for attr, value in list(node.attributes.items()):
            if attr.lower().startswith("on") or (
                attr.lower() in ("href", "src", "action") and (value or "").strip().lower().startswith("javascript:")
            ):
                del node.attrs[attr]
                report.scripts_removed += 1


def _strip_third_party(tree, page_url: str, rw: Rewriter, rel: str = "") -> None:
    """Remove malware, trackers, injected third-party code, embeds, verification tags and old-owner plumbing."""
    report = rw.report
    doomed = _strip_malware(tree, rel, page_url, rw)
    malicious = {n.mem_id for n in doomed}
    for node in tree.css("script"):
        src = node.attributes.get("src") or ""
        text = node.text() or ""
        if node.mem_id in malicious:
            continue
        if ARCHIVE_LEFTOVER.search(src) or ARCHIVE_LEFTOVER.search(text):
            doomed.append(node)
        elif TRACKERS.search(src) or TRACKERS.search(text) or injects_external(text, page_url, rw.site_hosts):
            doomed.append(node)
            report.trackers_removed += 1
        elif src and not rw.resolve(src, page_url, asset=True):
            doomed.append(node)  # third-party script: not reproducible, possibly unsafe
            report.dead_scripts_removed += 1
    for node in tree.css("noscript"):
        inner = node.html or ""
        if TRACKERS.search(inner) or "<img" in inner.lower() or "<iframe" in inner.lower():
            doomed.append(node)  # tracking pixels / "enable JS" fallbacks of analytics
            report.trackers_removed += 1
    for node in tree.css("iframe, frame"):
        src = node.attributes.get("src") or ""
        if not src or rw.is_external(src, page_url) or TRACKERS.search(src):
            doomed.append(node)  # video players, widgets, ads: third-party by definition
            report.embeds_removed += 1
    for node in tree.css(PLUGIN_TAGS):
        doomed.append(node)
        report.embeds_removed += 1
    for node in tree.css("img"):
        src = node.attributes.get("src") or ""
        w, h = node.attributes.get("width") or "", node.attributes.get("height") or ""
        pixel = w.strip() in ("0", "1") and h.strip() in ("0", "1")
        if TRACKERS.search(src) or (pixel and rw.is_external(src, page_url)):
            doomed.append(node)
            report.trackers_removed += 1
    for node in tree.css("link"):
        rel = " ".join((node.attributes.get("rel") or "").lower().split())
        href = node.attributes.get("href") or ""
        kind = (node.attributes.get("type") or "").lower()
        # CMS plumbing a static copy cannot serve: RSS/Atom feeds, oEmbed, wp-json, pagination hints.
        # (Language alternates carry hreflang and no type: they stay.)
        if ("alternate" in rel.split() and kind and not kind.startswith("text/html")) or {"next", "prev"} & set(
            rel.split()
        ):
            doomed.append(node)
            report.cms_links_removed += 1
            continue
        if (
            set(rel.split()) & DROP_LINK_RELS
            or TRACKERS.search(href)
            or ("alternate" in rel and rw.is_external(href, page_url))
        ):
            doomed.append(node)
            report.external_resources_removed += 1
    for node in tree.css("meta"):
        key = " ".join(filter(None, (node.attributes.get(a) for a in ("name", "property", "http-equiv"))))
        content = node.attributes.get("content") or ""
        if VERIFICATION_META.search(key):
            doomed.append(node)
            report.verification_meta_removed += 1
        elif key.lower() == "refresh" and rw.is_external(
            target := content.partition("url=")[2].strip(" '\""), page_url
        ):
            doomed.append(node)  # a refresh away from the restored site never works here
            if leaves_site(target, page_url, rw.site_hosts):
                report.malware_removed.append(f"{rel}: redirect to {target}")
            else:
                report.external_resources_removed += 1
    doomed += tree.css("base")  # would re-point every relative URL at the old host
    for node in tree.css("form"):
        doomed.append(node)
        report.forms_removed += 1
    doomed += tree.css('[id^="wm-"], [id^="donato"], #fb-root, .fb-root')
    # Comments are invisible but carry dead markup with old links, tracker ids and archive notes: drop them all.
    # (Script bodies such as <script><!-- ... //--></script> are text, not comment nodes, and stay.)
    if tree.root is not None:
        for n in tree.root.traverse(include_text=False):
            if n.tag == "-comment":
                doomed.append(n)
                report.comments_removed += 1
    _remove_all(_dedupe(doomed))
    # onclick="_gaq.push(...)", onload="ga('send', ...)" and the like
    for node in tree.css("*"):
        for attr, value in list(node.attributes.items()):
            if EVENT_ATTR.match(attr) and value and (TRACKERS.search(value) or rw.is_external_in_code(value, page_url)):
                del node.attrs[attr]
                report.tracking_attributes_removed += 1


def process_html(path: Path, rel: str, page_url: str, rw: Rewriter) -> None:
    report = rw.report
    html = IE_REVEALED_MARKER.sub("", decode_html(path.read_bytes()))
    html, n = IE_HIDDEN_BLOCK.subn("", html)
    report.ie_conditionals_removed += n
    tree = LexborHTMLParser(html)
    _strip_third_party(tree, page_url, rw, rel)
    if rw.strip_scripts:
        _strip_scripts(tree, report)

    doomed, unwrap = [], []
    for node in tree.css("*"):
        for attr in URL_ATTRS:
            value = node.attributes.get(attr)
            if not value:
                continue
            is_link = node.tag == "a" or node.tag == "area"
            resolved = rw.resolve(value, page_url, asset=not is_link)
            if resolved is None:
                if not rw.is_external(value, page_url):
                    continue
                if is_link:
                    rw.outbound_link(node, value, page_url, unwrap)
                elif node.tag in ASSET_TAGS or node.tag == "link":
                    doomed.append(node)  # third-party resource that is not a known library: drop it
                    report.external_resources_removed += 1
                    break
                else:
                    del node.attrs[attr]
                    report.external_resources_removed += 1
                continue
            target, fragment = resolved
            if is_link:
                report.internal_links += 1
            if rw.exists(target):
                node.attrs[attr] = rw.relative(rel, target, fragment)
            elif is_link:
                fallback = rw.nearest_existing(target)
                if fallback:
                    node.attrs[attr] = rw.relative(rel, fallback)
                    report.broken_links_fixed += 1
                else:
                    unwrap.append(node)
                    report.broken_links_removed += 1
            elif node.tag in ASSET_TAGS:
                doomed.append(node)
                rw.missing_asset(target)
                break
            else:
                node.attrs[attr] = rw.relative(rel, target, fragment)
        if node.attributes.get("srcset") is not None:
            del node.attrs["srcset"]  # src is already rewritten; srcset candidates are rarely all archived
        style = node.attributes.get("style")
        if style and ("url(" in style or "@import" in style):
            node.attrs["style"] = rewrite_css(style, rel, page_url, rw)
    _remove_all(_dedupe(doomed), unwrap)

    html = tree.html or ""
    html = STYLE_BLOCK.sub(lambda m: m.group(1) + rewrite_css(m.group(2), rel, page_url, rw) + m.group(3), html)
    html = META_CHARSET_TAG.sub("", html)
    html = HEAD_OPEN.sub(lambda m: m.group(0) + '<meta charset="utf-8">', html, count=1)
    html = WAYBACK_PREFIX.sub("", html)
    path.write_text(html, encoding="utf-8")
    report.pages += 1
    spam = classify_html(html)["spam"]
    if spam:
        report.spam_pages.append(f"{rel}: {', '.join(spam)}")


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
        value = css_url(m)[1]
        if not value.strip():
            return m.group(0)
        resolved = rw.resolve(value, base_url, asset=True)
        if resolved is None:
            if rw.is_external(value, base_url):
                rw.report.external_resources_removed += 1
                return "url()"
            return m.group(0)
        target, _ = resolved
        if not rw.exists(target):
            rw.missing_asset(target)
            return "url()"
        return f'url("{rw.relative(rel, target)}")'

    def drop_import(m):
        if rw.resolve(m.group(1), base_url, asset=True) is None:
            rw.report.external_resources_removed += 1
            return ""
        return m.group(0)

    def rewrite_import(m):
        resolved = rw.resolve(m.group(2), base_url, asset=True)
        if resolved is None:
            return m.group(0)
        target, _ = resolved
        if not rw.exists(target):
            rw.missing_asset(target)
            return ""
        return f'@import "{rw.relative(rel, target)}"{m.group(3)};'

    css = CSS_IMPORT_EXTERNAL.sub(drop_import, css)
    css = CSS_IMPORT_STRING.sub(rewrite_import, css)
    return CSS_URL.sub(repl, css)


SENSITIVE = re.compile(BLOCKED_FILES)


def remove_sensitive_files(out: Path, report: Report) -> None:
    """Dumps, backups, configs, keys and dotfiles never go live (Caddy refuses them too)."""
    for path in sorted(out.rglob("*")):
        rel = path.relative_to(out).as_posix()
        if path.is_file() and (SENSITIVE.search(rel) or any(part.startswith(".") for part in rel.split("/"))):
            path.unlink()
            report.sensitive_files_removed.append(rel)


def process_site(
    raw: Path,
    out: Path,
    scope: Scope,
    page_urls: dict[str, str],
    domain: str,
    outbound: str = "remove",
    only: set[str] | None = None,
    strip_scripts: bool = False,
    look: Look | None = None,
) -> Report:
    """raw -> out. page_urls maps output relpath -> original URL (for resolving relative links).

    only: the relpaths to take from raw (the plan's saved files); anything else on disk is left out.
    look: how the pages and files the cleanup adds (indexes, 404, robots, sitemap) are worded and laid out.
    """
    look = look or Look.neutral()
    if out.exists():
        shutil.rmtree(out)

    dirs = {p.rsplit("/", i)[0] for p in only or () for i in range(1, p.count("/") + 1)}

    def ignore(directory: str, names: list[str]) -> list[str]:
        if only is None:
            return []
        base = Path(directory).relative_to(raw).as_posix()
        prefix = "" if base == "." else base + "/"
        return [n for n in names if prefix + n not in (dirs if (Path(directory) / n).is_dir() else only)]

    shutil.copytree(raw, out, ignore=ignore)
    remove_sensitive_files(out, report := Report())
    rw = Rewriter(out, scope, report, outbound, strip_scripts=strip_scripts)
    report.localized_cdn_files = (
        sum(1 for p in (out / "_ext").rglob("*") if p.is_file()) if (out / "_ext").exists() else 0
    )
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
        elif suffix == ".js" and strip_scripts:
            path.unlink()
            report.script_files_removed += 1
        elif suffix == ".js":
            code = WAYBACK_PREFIX.sub("", decode_html(path.read_bytes()))
            if old := outdated_library(code, rel):
                report.outdated_libraries.append(f"{rel}: {old}")
            threat = None if TRACKERS.search(code) else script_threat(code, page_url, rw.site_hosts)
            if threat:
                code = f"/* removed by PBNify: malicious code ({threat}) */\n"
                report.malware_removed.append(f"{rel}: {threat}")
            elif not rel.startswith("_ext/") and (
                TRACKERS.search(code) or injects_external(code, page_url, rw.site_hosts)
            ):
                code = "/* removed by PBNify: this file loaded analytics or third-party code */\n"
                report.tracking_js_files_neutralized += 1
            path.write_text(code, encoding="utf-8")

    remove_dead_pages(out, report)  # before the indexes, the sitemap and the link sweep: none of them sees them
    generate_directory_indexes(out, report, look)
    write_meta_files(out, domain, look)
    sweep_broken_links(out, report)
    report.outbound_domains = dict(rw._outbound_domains.most_common(50))
    report.clamav = clamav_scan(out)
    report.missing_assets = sorted(rw._missing)[:5000]
    for path in out.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in (".html", ".htm", ".css", ".js"):
            continue
        rel = path.relative_to(out).as_posix()
        text = path.read_text(encoding="utf-8", errors="ignore")
        if ARCHIVE_LEFTOVER.search(text):
            report.leftovers.append(rel)
        # Final audit: anything a browser would still fetch from another host.
        base = page_urls.get(rel, f"http://{scope.host}/{rel}")
        if path.suffix.lower() in (".html", ".htm"):
            found = audit_html(text, base, rw.site_hosts)
        elif path.suffix.lower() == ".css" and not rel.startswith("_ext/"):
            found = audit_css(text, base, rw.site_hosts)
        else:
            found = []
        report.external_leftovers += [f"{rel}: {f}" for f in found[:5]]
    report.external_leftovers = report.external_leftovers[:200]
    return report


def remove_dead_pages(out: Path, report: Report) -> None:
    """Pages that are not pages (classify.dead_page: soft 404s, server errors, parking...) are deleted once, after
    the download; the final sweep then unwraps every link to them, and the sitemap never lists them."""
    for page in sorted(out.rglob("*")):
        rel = page.relative_to(out).as_posix()
        if not page.is_file() or page.suffix.lower() not in (".html", ".htm") or rel.startswith("_ext/"):
            continue
        if rel == "404.html":  # the site's own error page: served with status 404, where it belongs
            continue
        why = dead_page(page.read_text(encoding="utf-8", errors="ignore"))
        if why is None:
            continue
        if rel == "index.html":
            report.dead_homepage = why
            continue
        page.unlink()
        report.dead_pages_removed.append(f"{rel}: {why}")
        parent = page.parent
        while parent != out and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent


def sweep_broken_links(out: Path, report: Report) -> None:
    """Final pass over the finished site: anything still pointing at a missing local file goes.

    The earlier passes resolve links against the archive; this one checks the result with the same
    resolver as the pre-publish build check, so a restored site never fails that check on a broken
    internal link. Links are unwrapped (their text stays), images/scripts/stylesheets are removed.
    """
    for page in out.rglob("*.html"):
        tree = LexborHTMLParser(page.read_text(encoding="utf-8", errors="ignore"))
        hits = list(broken_links(out, page, tree))
        unwrap, doomed, gone = [], [], set()  # gone: nodes already unwrapped/removed
        for node, attr, _ in hits:
            if node.mem_id in gone:
                continue
            report.links_swept += 1
            if node.tag in ("a", "area"):
                unwrap.append(node)
                gone.add(node.mem_id)
                report.broken_links_removed += 1
            elif node.tag in ASSET_TAGS and attr in ("src", "href"):  # the resource itself is missing
                doomed.append(node)
                gone.add(node.mem_id)
                report.missing_assets_removed += 1
            else:  # a secondary attribute (poster, data-src): drop just that
                del node.attrs[attr]
        if hits:
            _remove_all(_dedupe(doomed), unwrap)
            page.write_text(tree.html or "", encoding="utf-8")


def generate_directory_indexes(out: Path, report: Report, look: Look | None = None) -> None:
    look = look or Look.neutral()
    for directory in sorted(p for p in out.rglob("*") if p.is_dir()):
        if (directory / "index.html").exists():
            continue
        pages = sorted(
            p for p in directory.iterdir()
            if (p.is_file() and p.suffix in (".html", ".htm")) or (p / "index.html").is_file()
        )  # fmt: skip
        if not pages:
            continue
        items = [(f"{p.name}{'/' if p.is_dir() else ''}", _page_title(p)) for p in pages]
        title = directory.name.replace("-", " ").replace("_", " ").capitalize()
        (directory / "index.html").write_text(look.plain_page(title, look.index_body(title, items)), encoding="utf-8")
        report.generated_indexes.append(directory.relative_to(out).as_posix())


def _page_title(p: Path) -> str:
    f = p / "index.html" if p.is_dir() else p
    node = LexborHTMLParser(f.read_text(encoding="utf-8", errors="ignore")).css_first("title")
    return (node.text(strip=True) if node else "") or p.stem


def write_meta_files(out: Path, domain: str, look: Look | None = None) -> None:
    """robots.txt and the sitemap in the site's look, and a 404 page if the site has none.

    Run again at every build so a new look reaches them without a new restore: the sitemap the previous
    robots.txt pointed to is replaced.
    """
    look = look or Look.neutral()
    base_url = f"https://{domain}"
    robots = out / "robots.txt"
    if robots.is_file():
        for line in robots.read_text(encoding="utf-8", errors="ignore").splitlines():
            old = line.removeprefix("Sitemap: " + base_url + "/")
            if old != line and "/" not in old and old != look.sitemap_path:
                (out / old).unlink(missing_ok=True)
    pages = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.html") if p.name != "404.html")
    urls = [(rel.removesuffix("index.html"), "") for rel in pages]
    (out / look.sitemap_path).write_text(look.sitemap_xml(base_url, urls), encoding="utf-8")
    robots.write_text(look.robots_txt(base_url), encoding="utf-8")
    if not (out / "404.html").exists():
        (out / "404.html").write_text(look.plain_page("404", look.not_found_body()), encoding="utf-8")
