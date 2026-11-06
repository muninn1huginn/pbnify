"""Hreflang copies: another site's content on a domain of its own, for another country in the same language.

A main site (say en-ZW) has at most one copy (en-CA). The copy has no pages of its own: each deploy copies the main
site's live release, with the main domain in its absolute addresses (canonical, links, sitemap, robots.txt, OG tags)
replaced by the copy's, so each site is the canonical of its own pages. Look and headers are the main site's.

The two are tied by an HTTP Link header, not by tags in the HTML: on both sites every page answers with

    Link: <https://main/path>; rel="alternate"; hreflang="en-ZW", <https://copy/path>; rel="alternate";
          hreflang="en-CA", <https://main/path>; rel="alternate"; hreflang="x-default"

only on pages that exist (a 200 for an index.html or a .html file, without a query string): never on a 404, a redirect
or an asset. The header goes on both once the copy is deployed (before that it would point at nothing) and comes off
the main site when the copy is deleted.

Keeping the copy in step: each copy release records the main release it was made from (Release.source). A main
site's deploy or rollback starts sync_copy at once; the beat's sync_all comes back every few minutes for whatever that
missed (the copy was being deployed already, a worker was down), so the copy always ends up on the main's release.
"""

import hashlib
import json
import re
import shutil

from django.conf import settings
from django.db import transaction

from apps.domains.models import domain_dir

from .models import Site

CODE = re.compile(r"^([a-z]{2,3})-([a-z]{2})$", re.IGNORECASE)
# Files whose text can name the site's own address; the rest (images, fonts) are copied as they are.
TEXT_FILES = frozenset({".html", ".htm", ".xml", ".xsl", ".txt", ".css", ".js", ".mjs", ".json", ".webmanifest",
                        ".svg"})  # fmt: skip
SYNC_JOB = "redeploy_site"


class HreflangError(ValueError):
    pass


# --- the pair ---------------------------------------------------------------------------------------------------


def normalize_code(value: str) -> str:
    """en-ca → en-CA. HreflangError for anything but language-COUNTRY: hreflang copies differ by country."""
    m = CODE.match((value or "").strip().replace("_", "-"))
    if not m:
        raise HreflangError(f"{value!r} is not a language-COUNTRY code such as en-CA")
    return f"{m.group(1).lower()}-{m.group(2).upper()}"


def codes_problem(main_code: str, copy_code: str) -> str | None:
    """Why two (normalized) codes cannot be a pair, or None: the same language, another country."""
    if main_code == copy_code:
        return "The two sites need different countries"
    if main_code.split("-")[0] != copy_code.split("-")[0]:
        return "An hreflang copy is in its main site's language: only the country differs"
    return None


def copy_of(site: Site) -> Site | None:
    if site.kind == Site.Kind.HREFLANG:
        return None
    try:
        return site.hreflang_copy
    except Site.DoesNotExist:
        return None


def pair(site: Site) -> tuple[Site, Site] | None:
    """(main, copy) for either of the two, or None."""
    if site.kind == Site.Kind.HREFLANG:
        return (site.hreflang_of, site) if site.hreflang_of_id else None
    copy = copy_of(site)
    return (site, copy) if copy is not None else None


def main_blocker(site: Site) -> str | None:
    """Why this site cannot get an hreflang copy, or None. The header names one address per country, so a site with
    several languages (its own hreflang in the HTML) cannot be one."""
    if site.kind == Site.Kind.HREFLANG:
        return "An hreflang copy cannot have a copy of its own"
    if (copy := copy_of(site)) is not None:
        return f"The site already has an hreflang copy: {copy.domain.name}"
    spec = getattr(site, "ai_spec", None)
    if spec is not None and len(spec.locales) > 1:
        return "The site has several languages: hreflang copies are for single-language sites"
    migration = getattr(site, "migration", None)
    if migration is not None and migration.translate and migration.translate_mode == migration.TranslateMode.ADD:
        return "The migrated site has several languages: hreflang copies are for single-language sites"
    return None


def is_deployed(site: Site) -> bool:
    return bool(site.server_id and site.current_release)


def alternates(site: Site) -> list[tuple[str, str]]:
    """[(hreflang, origin)] the site's Link header names; empty unless both sites have a code and the copy is
    deployed."""
    both = pair(site)
    if both is None:
        return []
    main, copy = both
    if not (main.hreflang_code and copy.hreflang_code and is_deployed(copy)):
        return []
    out = [(main.hreflang_code, main.base_url), (copy.hreflang_code, copy.base_url)]
    if main.hreflang_x_default:
        out.append(("x-default", main.base_url))
    return out


def link_header(site: Site, path: str = "{http.request.uri}") -> str:
    return ", ".join(f'<{origin}{path}>; rel="alternate"; hreflang="{code}"' for code, origin in alternates(site))


def caddy_lines(site: Site) -> str:
    """The Link header for the site's Caddy snippet, or "". Only pages that exist get it, without a query string
    ({http.request.uri} is then the escaped path): a directory's index.html, or a .html file. Headers set before an
    error stay on its response, so one for every request would reach 404s too."""
    value = link_header(site)
    if not value:
        return ""
    no_query = '\t\texpression `{http.request.uri.query} == ""`\n'
    return (
        f"\t@hreflang_page {{\n\t\tpath */\n\t\tfile {{path}}index.html\n{no_query}\t}}\n"
        f"\t@hreflang_file {{\n\t\tpath *.html\n\t\tfile\n{no_query}\t}}\n"
        f"\theader @hreflang_page Link `{value}`\n"
        f"\theader @hreflang_file Link `{value}`\n"
    )


# --- the copy's release ---------------------------------------------------------------------------------------


def build_blocker(site: Site) -> str | None:
    """Why the copy cannot be built now, or None."""
    main = site.hreflang_of
    if main is None:
        return "The hreflang copy has no main site"
    if not site.hreflang_code or not main.hreflang_code:
        return "Set the countries of both sites (hreflang codes) first"
    if not main.current_release:
        return f"The main site {main.domain.name} is not deployed yet: launch it first"
    return None


def address_pattern(domain: str) -> re.Pattern:
    """The domain (or www.) as the host of an address: //host, scheme://host, and URL-encoded (share links). Not a
    longer name that starts with it (main.com.ua) nor one that ends with it (notmain.com)."""
    host = rf"(?:www\.)?{re.escape(domain)}"
    return re.compile(rf"(?i)(https?:|https?%3A)?(//|%2F%2F){host}(?![\w-]|\.[a-z0-9])")


def rewrite(text: str, pattern: re.Pattern, new_domain: str) -> str:
    return pattern.sub(lambda m: f"{m.group(1) or ''}{m.group(2)}{new_domain}", text)


def build_copy(site: Site, release: str):
    """The copy's release: the main site's live release, file for file, its addresses moved to the copy's domain."""
    from apps.builder.static_builder import MANIFEST, BuildResult

    if blocker := build_blocker(site):
        raise HreflangError(blocker)
    main = site.hreflang_of
    source = domain_dir(settings.BUILD_ROOT, main.domain.name) / main.current_release
    if not source.is_dir():
        raise HreflangError(f"The main site's release {main.current_release} is not on the platform: redeploy it")
    out = domain_dir(settings.BUILD_ROOT, site.domain.name) / release
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(source, out)
    pattern = address_pattern(main.domain.name)
    files, manifest = [], {}
    for path in sorted(p for p in out.rglob("*") if p.is_file()):
        rel = path.relative_to(out).as_posix()
        if rel == MANIFEST:
            continue
        files.append(rel)
        if path.suffix.lower() in TEXT_FILES:
            text = path.read_text(encoding="utf-8", errors="surrogateescape")  # bytes it cannot read stay as they are
            moved = rewrite(text, pattern, site.domain.name)
            if moved != text:
                path.write_text(moved, encoding="utf-8", errors="surrogateescape")
        manifest[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    if (out / MANIFEST).is_file():
        (out / MANIFEST).write_text(json.dumps(manifest, indent=1))
    return BuildResult(release=release, path=out, files=files, source=main.current_release)


# --- keeping the pair in step -----------------------------------------------------------------------------------


def copied_release(copy: Site) -> str:
    """The main site's release the copy serves now ("" if unknown)."""
    from apps.deploy.models import Release

    if not copy.current_release:
        return ""
    return Release.objects.filter(site=copy, name=copy.current_release).values_list("source", flat=True).first() or ""


def in_step(copy: Site) -> bool:
    main = copy.hreflang_of
    return main is None or not main.current_release or copied_release(copy) == main.current_release


def after_activated(site: Site) -> None:
    """After a release of either site went live. A copy: the main site's snippet gets the header too (raises if it
    cannot be written, so the step is retried: the deploy is not done while one side lacks it). A main site: its
    copy is brought to the new release, on commit."""
    both = pair(site)
    if both is None:
        return
    main, copy = both
    if site.kind == Site.Kind.HREFLANG:
        if is_deployed(main):
            from apps.deploy.services import apply_site_web

            apply_site_web(main)
    elif is_deployed(copy):
        transaction.on_commit(lambda: sync_copy(copy.pk))


def sync_copy(copy_id: int):
    """Bring a deployed copy to its main site's live release: a redeploy job, unless it is in step already or a job
    of the site is on its way (a pending redeploy will copy the newest release; a running one may have copied an
    older one, so it is left to finish and sync_all comes back). Returns the job started or waiting, or None."""
    from apps.core.jobs import create_job
    from apps.core.models import Job
    from apps.core.tasks import enqueue_job

    copy = Site.objects.select_related("hreflang_of", "domain").filter(pk=copy_id, kind=Site.Kind.HREFLANG).first()
    if copy is None or not is_deployed(copy) or in_step(copy):
        return None
    active = Job.objects.filter(content_type__model="site", object_id=str(copy.pk), status__in=Job.ACTIVE)
    if (pending := active.filter(job_type=SYNC_JOB, status=Job.Status.PENDING).first()) is not None:
        return pending
    if active.exists():
        return None
    job = create_job(SYNC_JOB, copy)
    enqueue_job(job, queue="deploy")
    return job


def sync_all() -> dict:
    """Every deployed copy that is behind its main site, brought to it (the beat's sweep)."""
    started = []
    copies = Site.objects.filter(kind=Site.Kind.HREFLANG, hreflang_of__isnull=False).exclude(current_release="")
    for copy in copies.exclude(server=None).select_related("hreflang_of"):
        if not in_step(copy) and sync_copy(copy.pk) is not None:
            started.append(copy.pk)
    return {"started": started}


# --- as it answers ----------------------------------------------------------------------------------------------


LINK = re.compile(r"<([^>]*)>([^,<]*)")
PARAM = re.compile(r';\s*([\w*-]+)\s*=\s*(?:"([^"]*)"|([^;,\s]*))')


def parse_links(value: str) -> list[dict]:
    """A Link header's links: [{"url", and each parameter (rel, hreflang…), lower-cased names}]. Every link is kept:
    httpx's Response.links keys them by rel, and all of ours are rel="alternate"."""
    out = []
    for url, params in LINK.findall(value or ""):
        link = {"url": url.strip()}
        for name, quoted, bare in PARAM.findall(params):
            link[name.lower()] = quoted if quoted else bare
        out.append(link)
    return out


def live_check(site: Site) -> list[dict]:
    """Both sites' home pages as they answer now: the alternates their Link header names, and whether those are the
    ones expected. A site not on a real server is not asked."""
    import httpx

    from apps.core import http

    expected = sorted((code, f"{origin}/") for code, origin in alternates(site))
    timeout = httpx.Timeout(settings.HEALTHCHECK_TIMEOUT, connect=settings.HEALTHCHECK_CONNECT_TIMEOUT)
    out = []
    for s in pair(site) or ():
        row = {"site": s.domain.name, "expected": [{"hreflang": c, "url": u} for c, u in expected]}
        if s.server_id is None or s.server.provider.is_fake:
            out.append({**row, "ok": None, "detail": "not on a real server: nothing to ask"})
            continue
        try:
            with http.client(timeout) as c:  # the home page itself: a redirect would not be the page asked about
                resp = c.get(f"{s.base_url}/", follow_redirects=False)
        except httpx.HTTPError as exc:
            out.append({**row, "ok": False, "detail": str(exc)[:200]})
            continue
        found = sorted((link["hreflang"], link["url"]) for link in parse_links(resp.headers.get("link", ""))
                       if link.get("rel") == "alternate" and link.get("hreflang"))  # fmt: skip
        ok = resp.status_code == 200 and bool(expected) and found == expected
        out.append({**row, "ok": ok, "status": resp.status_code,
                    "found": [{"hreflang": c, "url": u} for c, u in found]})  # fmt: skip
    return out


# --- changing the pair --------------------------------------------------------------------------------------------


def suggested_code(site: Site) -> str:
    """The main site's language-COUNTRY as its own settings say it (the AI spec's locale, the brand's locale and
    market), or ""."""
    spec = getattr(site, "ai_spec", None)
    brand = getattr(site, "brand", None)
    for candidate in (spec.primary_locale if spec else "", f"{brand.locale}-{brand.market}" if brand else ""):
        try:
            return normalize_code(candidate)
        except HreflangError:
            continue
    return ""


def attach(main: Site, copy: Site, *, main_code: str, copy_code: str, x_default: bool = True) -> None:
    """Make `copy` (a new hreflang site) the copy of `main`. Inside the caller's transaction; HreflangError if the
    pair cannot be. Nothing changes on a server: the header waits for the copy's first deploy."""
    if blocker := main_blocker(main):
        raise HreflangError(blocker)
    main_code, copy_code = normalize_code(main_code), normalize_code(copy_code)
    if problem := codes_problem(main_code, copy_code):
        raise HreflangError(problem)
    main.hreflang_code, main.hreflang_x_default = main_code, x_default
    main.save(update_fields=["hreflang_code", "hreflang_x_default", "updated_at"])
    copy.kind, copy.hreflang_of, copy.hreflang_code = Site.Kind.HREFLANG, main, copy_code
    copy.locale, copy.look_seed = main.locale, main.look_seed
    copy.save(update_fields=["kind", "hreflang_of", "hreflang_code", "locale", "look_seed", "updated_at"])


def update(main: Site, *, main_code: str | None = None, copy_code: str | None = None,
           x_default: bool | None = None) -> list[str]:  # fmt: skip
    """New codes or x-default for a pair, saved and put live on whichever of the two is deployed, as one change:
    if a server refuses, the snippets already written go back and nothing is saved. Returns the domains whose
    header changed. Runs where the deploy key is (apps.deploy.tasks.update_hreflang)."""
    from apps.deploy.deployers import get_deployer
    from apps.deploy.services import apply_site_web

    copy = copy_of(main)
    if copy is None:
        raise HreflangError("The site has no hreflang copy")
    new_main = normalize_code(main_code) if main_code is not None else main.hreflang_code
    new_copy = normalize_code(copy_code) if copy_code is not None else copy.hreflang_code
    if problem := codes_problem(new_main, new_copy):
        raise HreflangError(problem)
    applied: list[Site] = []
    with transaction.atomic():
        main.hreflang_code = new_main
        if x_default is not None:
            main.hreflang_x_default = x_default
        main.save(update_fields=["hreflang_code", "hreflang_x_default", "updated_at"])
        copy.hreflang_code = new_copy
        copy.save(update_fields=["hreflang_code", "updated_at"])
        try:
            for site in (main, copy):
                if is_deployed(site):
                    apply_site_web(site)
                    applied.append(site)
        except Exception:
            for site in applied:
                get_deployer(site.server).restore_web([site.domain.name])
            raise
    return [site.domain.name for site in applied]
