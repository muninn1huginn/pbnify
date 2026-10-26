"""The language versions of a migrated site (docs/MIGRATION.md, section 6).

Replace the original: one version, the translation, at the pages' own addresses (or their translated slugs).
Add languages: the original at its addresses and each language under /<lang>/. Every version's pages link to the
same version's pages; each page lists all its versions (hreflang, on the new domain) and has a language switcher.
`lang` on <html> is the version's language.

A copy under /<lang>/ is a page in another folder: its links to the site's pages go to the copy's pages, and its
relative file addresses (images, styles) are made root-relative so they still find the original's files. The
cleanup (apps.wayback.postprocess) then makes all of them relative, as for any page.
"""

import hashlib
import html as htmllib
import json
import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urljoin, urlsplit

from apps.builder.dom import Edits, parse
from apps.wayback.ids import local_relpath
from apps.wayback.sanitize import CSS_URL, css_url

from .models import MigrationJob, MigrationPage
from .segments import with_attrs
from .source import scope_of

URL_ATTRS = ("href", "src", "action", "poster", "data-src")
PAGE_LINKS = {"a", "area"}
SWITCHER_CSS = ("position:fixed;right:12px;bottom:12px;z-index:2147483000;display:flex;gap:4px;padding:4px;"
                "background:#fff;border:1px solid #ccc;border-radius:6px;font:12px/1.4 sans-serif")  # fmt: skip


@dataclass
class Version:
    lang: str  # the version's language ("" when the source's is not known)
    prefix: str = ""  # its folder: "" for the pages' own addresses
    translated: bool = False
    paths: dict[int, str] = field(default_factory=dict)  # page id -> its address in this version ("/menu/?a=1")

    def digest(self) -> str:
        data = [self.lang, self.prefix, self.translated, sorted(self.paths.items())]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def page_key(url: str) -> str:
    """A page's address without host and fragment: how links find it."""
    p = urlsplit(url)
    return (p.path or "/") + (f"?{p.query}" if p.query else "")


def _translated_path(path: str, slugs: dict[str, str]) -> str:
    parts = path.split("/")
    out = []
    for part in parts:
        name = unquote(part)
        out.append(quote(slugs[name], safe="-") if name in slugs and slugs[name] else part)
    return "/".join(out)


def version_paths(pages: list[MigrationPage], prefix: str, slugs: dict[str, str]) -> dict[int, str]:
    """Every page's address in a version: the folder, the translated slugs; two pages never on one address."""
    taken: set[str] = set()
    out = {}
    for page in sorted(pages, key=lambda p: (len(p.url), p.url)):
        p = urlsplit(page.url)
        path = _translated_path(p.path or "/", slugs) if slugs else (p.path or "/")
        if prefix:
            path = f"/{prefix}{path}"
        candidate, n = path, 2
        while (candidate.lower(), p.query) in taken:  # a translated slug like another page's: numbered
            stem = path.rstrip("/")
            candidate = f"{stem}-{n}" + ("/" if path.endswith("/") else "")
            n += 1
        taken.add((candidate.lower(), p.query))
        out[page.pk] = candidate + (f"?{p.query}" if p.query else "")
    return out


def versions(job: MigrationJob, pages: list[MigrationPage]) -> list[Version]:
    from .translate import settings_problems, slug_map, source_lang

    original = Version(source_lang(job), paths={p.pk: page_key(p.url) for p in pages})
    if not job.translate or settings_problems(job):
        return [original]
    langs = job.target_langs
    if job.translate_mode == MigrationJob.TranslateMode.REPLACE:
        lang = langs[0]
        return [Version(lang, translated=True, paths=version_paths(pages, "", slug_map(job, lang)))]
    return [original] + [Version(lang, lang.lower(), True, version_paths(pages, lang.lower(), slug_map(job, lang)))
                         for lang in langs]  # fmt: skip


def file_of(job: MigrationJob, address: str) -> str:
    """Where a page of this address lies in the tree (as the cleanup will look for it)."""
    scope = scope_of(job)
    return local_relpath(scope.file_id(f"https://{job.source_host}{address}"))


def link_tags(page: MigrationPage, all_versions: list[Version], domain: str) -> str:
    tags = [f'<link rel="alternate" hreflang="{htmllib.escape(v.lang)}" '
            f'href="https://{domain}{htmllib.escape(v.paths[page.pk])}">' for v in all_versions if v.lang]  # fmt: skip
    default = next((v for v in all_versions if not v.prefix), None)
    if default is not None:
        tags.append(
            f'<link rel="alternate" hreflang="x-default" href="https://{domain}{htmllib.escape(default.paths[page.pk])}">'
        )
    return "".join(tags)


def _switcher(page: MigrationPage, all_versions: list[Version], current: Version) -> str:
    links = []
    for v in all_versions:
        label = htmllib.escape((v.lang or "original").split("-")[0].upper())
        if v is current:
            links.append(f'<strong style="padding:2px 6px">{label}</strong>')
        else:
            links.append(f'<a href="{htmllib.escape(v.paths[page.pk])}" hreflang="{htmllib.escape(v.lang)}" '
                         f'style="padding:2px 6px;color:inherit">{label}</a>')  # fmt: skip
    return f'<nav class="pbnify-lang" aria-label="Language" style="{SWITCHER_CSS}">{"".join(links)}</nav>'


def localize(src: str, page: MigrationPage, version: Version, all_versions: list[Version], *, host: str,
             domain: str, by_address: dict[str, int]) -> str:  # fmt: skip
    """A page as it is in `version`: links to the version's pages, hreflang for every version and the switcher
        when there are several, the old hreflang links dropped (they named the old site's addresses). The hreflang
    links are on the new domain: they go in after the cleanup (finish), which drops links to other hosts."""
    tree = parse(src)
    edits = Edits(src)
    moved = version.paths[page.pk] != page_key(page.url)
    bare = host.lower().removeprefix("www.")

    def own(url: str) -> str | None:
        absolute = urljoin(page.url, url.strip())
        p = urlsplit(absolute)
        if p.scheme not in ("http", "https") or (p.hostname or "").lower().removeprefix("www.") != bare:
            return None
        return absolute

    def mapped(url: str, *, page_link: bool) -> str:
        if not url.strip() or url.strip().lower().startswith(("#", "%23", "data:", "mailto:", "tel:", "javascript:")):
            return url
        absolute = own(url)
        if absolute is None:
            return url
        p = urlsplit(absolute)
        key = (p.path or "/") + (f"?{p.query}" if p.query else "")
        if page_link and (pid := by_address.get(key)) is not None:
            return version.paths[pid] + (f"#{p.fragment}" if p.fragment else "")
        if moved and not url.strip().startswith(("/", "http:", "https:", "//")):
            return key + (f"#{p.fragment}" if p.fragment else "")  # a file of the original: from the site's root
        return url

    def css_mapped(m: re.Match) -> str:
        q, value = css_url(m)
        new = mapped(value, page_link=False)
        return m.group(0) if new == value else f"url({q}{new}{q})"

    for node in tree.iter():
        if node.tag == "link" and "alternate" in node.attrs.get("rel", "").lower().split() and "hreflang" in node.attrs:
            edits.remove(node)
            continue
        changes = {}
        canonical = node.tag == "link" and "canonical" in node.attrs.get("rel", "").lower().split()
        for name in URL_ATTRS:
            if name in node.attrs:
                new = mapped(node.attrs[name], page_link=(node.tag in PAGE_LINKS and name == "href") or canonical)
                if new != node.attrs[name]:
                    changes[name] = new
        if moved and node.attrs.get("srcset"):
            parts = [p.strip().split(None, 1) for p in node.attrs["srcset"].split(",") if p.strip()]
            new = ", ".join(" ".join([mapped(p[0], page_link=False), *p[1:]]) for p in parts)
            if new != node.attrs["srcset"]:
                changes["srcset"] = new
        if moved and "url(" in node.attrs.get("style", ""):
            new = CSS_URL.sub(css_mapped, node.attrs["style"])
            if new != node.attrs["style"]:
                changes["style"] = new
        if moved and node.tag == "style":
            raw = src[node.inner_start : node.inner_end]
            new = CSS_URL.sub(css_mapped, raw)
            if new != raw:
                edits.replace(node.inner_start, node.inner_end, new)
        if changes:
            edits.replace(node.start, node.inner_start, with_attrs(src[node.start : node.inner_start], changes))
    if len(all_versions) > 1:
        body = tree.find("body")
        if body is not None:
            edits.insert(body.inner_start, _switcher(page, all_versions, version))
    return edits.apply() if edits.spans else src


def finish(root, alternates: dict[str, str]) -> None:
    """The hreflang links into the cleaned pages ({relpath: the tags}), just before </head>."""
    for rel, tags in alternates.items():
        path = root / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        at = text.lower().find("</head>")
        if at != -1:
            path.write_text(text[:at] + tags + text[at:], encoding="utf-8")
