import httpx
import pytest

from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.domains.models import Domain
from apps.sites.models import Site
from apps.wayback import cdx
from apps.wayback.cdx import Capture
from apps.wayback.content import DOCUMENT, FONT, IMAGE, OTHER, PAGE, SCRIPT, STYLE, kind_of
from apps.wayback.requisites import extract_assets
from apps.wayback.scope import Scope
from apps.wayback.services import ensure_plan
from apps.wayback.snapshot import composite_file_list

from .fake_archive import FakeArchive

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("url", "mime", "kind"),
    [
        ("http://x.com/", "text/html", PAGE),
        ("http://x.com/about", "unk", PAGE),  # archive mimetypes are often missing
        ("http://x.com/page.php?id=1", "text/html", PAGE),
        ("http://x.com/s.css", "text/css", STYLE),
        ("http://x.com/a.js", "application/javascript", SCRIPT),
        ("http://x.com/logo.PNG", "image/png", IMAGE),
        ("http://x.com/f.woff2", "application/octet-stream", FONT),
        ("http://x.com/guide.pdf", "application/pdf", DOCUMENT),
        ("http://x.com/intro.mp4", "video/mp4", OTHER),
        ("http://x.com/backup.zip", "application/zip", OTHER),
        ("http://x.com/download", "application/octet-stream", OTHER),
        ("http://x.com/pic.jpg", "text/html", IMAGE),  # the extension wins over a wrong mimetype
    ],
)
def test_kind_of(url, mime, kind):
    assert kind_of(url, mime) == kind


def test_composite_keeps_only_page_content_and_skips_giants_by_cdx_length():
    caps = [
        Capture("2016", "http://x.com/", "200", "text/html", "4000"),
        Capture("2016", "http://x.com/s.css", "200", "text/css", "900"),
        Capture("2016", "http://x.com/guide.pdf", "200", "application/pdf", "40000"),
        Capture("2016", "http://x.com/intro.mp4", "200", "video/mp4", "90000000"),
        Capture("2016", "http://x.com/huge.jpg", "200", "image/jpeg", str(50 * 1024 * 1024)),
        Capture("2016", "http://x.com/old-cache-row.png", "200", "image/png"),  # no length (old cache): kept
    ]
    files = {c.original for c in composite_file_list(caps, "", 100, Scope(host="x.com"))}
    assert files == {"http://x.com/", "http://x.com/s.css", "http://x.com/old-cache-row.png"}
    with_docs = Scope(host="x.com", include_documents=True)
    assert "http://x.com/guide.pdf" in {c.original for c in composite_file_list(caps, "", 100, with_docs)}


def test_cap_keeps_stylesheets_before_pages():
    caps = [Capture("2016", f"http://x.com/p{i}.html", "200", "text/html") for i in range(5)]
    caps += [Capture("2016", "http://x.com/css/main.css", "200", "unk"),
             Capture("2016", "http://x.com/a.js", "200", "text/javascript")]  # fmt: skip
    files = {c.original for c in composite_file_list(caps, "", 3, Scope(host="x.com"))}
    assert {"http://x.com/css/main.css", "http://x.com/a.js"} <= files


def test_css_string_imports_are_assets():
    css = '@charset "UTF-8";\n@import \'main.css\';\n@import "/css/header.css" screen;\na{background:url(i.png)}'
    assert extract_assets(css, "http://x.com/css/flu.css") == [
        "http://x.com/css/i.png",
        "http://x.com/css/main.css",
        "http://x.com/css/header.css",
    ]


@pytest.fixture
def plan(fakes, admin_user, settings, tmp_path):
    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.6
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source=Domain.Source.OWNED)
    plan = ensure_plan(Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK))
    return plan


def restore(plan, fake):
    cdx.TRANSPORT_OVERRIDE = fake.transport()
    try:
        job = create_job("wayback_restore", plan.site)
        result = run_job(job.pk)
    finally:
        cdx.TRANSPORT_OVERRIDE = None
    job.refresh_from_db()
    plan.refresh_from_db()
    return job, result


def test_restore_downloads_pages_not_media_documents_or_giants(plan):
    fake = FakeArchive()
    job, result = restore(plan, fake)
    assert result.status == Job.Status.SUCCEEDED, job.error
    raw_fetches = [c for c in fake.calls if "id_/" in c]
    assert not any("intro.mp4" in c for c in raw_fetches), "media is never downloaded"
    assert not any("guide.pdf" in c for c in raw_fetches), "documents are opt-in"
    huge = plan.files.get(file_id="img/huge.jpg")  # listed without CDX length: aborted while streaming
    assert huge.status == "skipped" and "too large" in huge.error
    assert not (plan.files.filter(file_id__in=["media/intro.mp4", "docs/guide.pdf"]).exists())
    assert plan.files.filter(status="saved").count() >= 5


def test_documents_when_opted_in(plan):
    plan.include_documents = True
    plan.save()
    fake = FakeArchive()
    job, result = restore(plan, fake)
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert plan.files.get(file_id="docs/guide.pdf").status == "saved"
    assert not plan.files.filter(file_id="media/intro.mp4").exists()


def test_transient_failure_is_retried_within_the_same_run(plan, settings):
    """A file failing once (deadline) is retried in a later pass of the same run, not left failed."""
    settings.WAYBACK_FILE_DEADLINE = 0.5

    class FlakyArchive(FakeArchive):
        stalls = 1

        async def handle(self, request):
            if "js/menu.js" in str(request.url) and "/web/" in str(request.url) and self.stalls:
                self.stalls -= 1
                import asyncio

                await asyncio.sleep(5)
            return await super().handle(request)

    job, result = restore(plan, FlakyArchive())
    assert result.status == Job.Status.SUCCEEDED, job.error
    menu = plan.files.get(file_id="js/menu.js")
    assert menu.status == "saved" and menu.attempts == 2


def test_replanning_keeps_files_first_found_as_requisites(plan):
    from apps.wayback.services import plan_files

    job, result = restore(plan, FakeArchive())
    assert result.status == Job.Status.SUCCEEDED, job.error
    # a stylesheet the downloader found via a page before a larger cap listed it from the CDX
    css = plan.files.get(file_id="s.css") if plan.files.filter(file_id="s.css").exists() else plan.files.first()
    plan.files.filter(pk=css.pk).update(origin="requisite", timestamp="19990101000000")  # another capture
    plan_files(plan)
    assert plan.files.filter(file_id=css.file_id, status="saved").count() == 1


def test_download_queue_puts_styles_and_scripts_first(plan):
    from apps.wayback.downloader import _pending_tasks

    for fid in ["img/a.png", "about.html", "css/main.css", "js/menu.js"]:
        plan.files.create(file_id=fid, original_url=f"http://glow.test/{fid}", timestamp="2016")
    order = [t.file_id for t in _pending_tasks(plan)]
    assert order[:2] == ["css/main.css", "js/menu.js"] and order[2] == "about.html" and order[-1] == "img/a.png"


def test_a_new_snapshot_date_leaves_the_old_era_out(plan):
    """Files of a previous date are removed from disk, and stray files never reach the processed site."""
    from apps.wayback.downloader import raw_dir
    from apps.wayback.ids import local_relpath
    from apps.wayback.services import plan_files, postprocess

    job, result = restore(plan, FakeArchive())
    assert result.status == Job.Status.SUCCEEDED, job.error
    page = plan.files.filter(status="saved", origin="cdx").exclude(file_id="").first()
    plan.files.filter(pk=page.pk).update(file_id="spam/old-era.html")  # listed for the old date only
    old = raw_dir(plan) / "spam/old-era.html"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("<html><body>squirrel pest control</body></html>")
    stray = raw_dir(plan) / "parking/get/lightning.htm"  # on disk, but no longer in the plan at all
    stray.parent.mkdir(parents=True)
    stray.write_text("<html><body>Why am I seeing this web site?</body></html>")

    plan_files(plan)
    assert not old.exists() and not plan.files.filter(file_id="spam/old-era.html").exists()
    postprocess(plan)
    site = raw_dir(plan).parent / "site"
    assert not (site / "parking").exists() and not (site / "spam").exists()
    assert (site / local_relpath("")).exists()  # the current era's homepage is still there


def test_a_paragraph_pasted_into_href_is_just_a_broken_link(tmp_path):
    from apps.wayback.postprocess import process_site

    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    junk = "%3Cli%3E " + "el medidor de oxígeno de dedo mide el nivel de oxígeno en la sangre " * 8 + "%3C/li%3E"
    (raw / "index.html").write_text(f'<html><body><a href="/{junk}">buy</a><a href="/a.html">A</a></body></html>')
    (raw / "a.html").write_text("<html><body>A</body></html>")
    rels = ["index.html", "a.html"]
    report = process_site(raw, out, Scope(host="old.test"), {r: f"http://old.test/{r}" for r in rels}, "old.test",
                          only=set(rels))  # fmt: skip
    assert report.broken_links_removed == 1 and 'href="a.html"' in (out / "index.html").read_text()


def test_cms_plumbing_links_are_dropped_not_missing(tmp_path):
    from apps.wayback.postprocess import process_site

    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    (raw / "index.html").write_text(
        '<html><head><link rel="alternate" type="application/rss+xml" href="/feed/">'
        '<link rel="alternate" type="application/json+oembed" href="/wp-json/oembed/1.0/embed?url=x">'
        '<link rel="next" href="/page/2/"><link rel="alternate" hreflang="es" href="/es/">'
        "</head><body>Home</body></html>"
    )
    (raw / "es").mkdir()
    (raw / "es" / "index.html").write_text("<html><body>ES</body></html>")
    rels = ["index.html", "es/index.html"]
    report = process_site(raw, out, Scope(host="old.test"), {r: f"http://old.test/{r}" for r in rels}, "old.test",
                          only=set(rels))  # fmt: skip
    html = (out / "index.html").read_text()
    assert report.cms_links_removed == 3 and report.missing_assets == []
    assert "feed" not in html and "oembed" not in html and 'hreflang="es"' in html


class DigestArchive(FakeArchive):
    """The listing also carries payload digests: logo.png and hover.png are the same bytes."""

    def cdx(self, q):
        import json as _json

        flat = {k: v[0] for k, v in q.items()}
        if flat.get("matchType") != "prefix":
            return super().cdx(q)
        from .fake_archive import CAPTURES

        rows = [[t, u, "200", m, "", "SAME" if u.endswith(("logo.png", "hover.png")) else f"D{i}"]
                for i, (t, u, m, _) in enumerate(CAPTURES)]  # fmt: skip
        header = ["timestamp", "original", "statuscode", "mimetype", "length", "digest"]
        return httpx.Response(200, text=_json.dumps([header, *rows]))


def test_same_bytes_are_downloaded_once(plan):
    fake = DigestArchive()
    job, result = restore(plan, fake)
    assert result.status == Job.Status.SUCCEEDED, job.error
    raw = [c for c in fake.calls if "id_/" in c]
    fetched = [c for c in raw if c.endswith(("/img/logo.png", "/img/hover.png"))]
    assert len(fetched) == 1, fetched  # one of the twins from the network, the other copied
    assert {f.file_id: f.status for f in plan.files.filter(file_id__in=["img/logo.png", "img/hover.png"])} == {
        "img/logo.png": "saved", "img/hover.png": "saved"}  # fmt: skip


def test_files_in_the_listing_need_no_cdx_lookup(plan, settings):
    from .fake_archive import CAPTURES

    # A file cap that keeps pages, styles and scripts but drops images: the pages still use logo.png
    settings.WAYBACK_MAX_FILES = sum(kind_of(u, m) in (PAGE, STYLE, SCRIPT) for _, u, m, _ in CAPTURES)
    fake = FakeArchive()
    job, result = restore(plan, fake)
    assert result.status == Job.Status.SUCCEEDED, job.error
    lookups = [c for c in fake.calls if "sort=closest" in c]
    assert not any("logo.png" in c for c in lookups), lookups  # answered from the cached listing
    assert plan.files.get(file_id="img/logo.png").status == "saved"
    assert any("bg.png" in c for c in lookups)  # not in the listing at all: still asked


# --- pages that are not pages: removed once, after the download, with the links to them ----------------------------

SIDEBAR = (
    "<aside><h3>Recent posts</h3>" + "".join(f"<p>Post number {i} about skin care</p>" for i in range(30)) + "</aside>"
)


@pytest.mark.parametrize(("html", "kind"), [
    ("<title>Page not found – Glow</title><body><h1>Oops! That page can’t be found.</h1>" + SIDEBAR,
     "not found (soft 404)"),
    ("<title>Glow</title><body><h1>404</h1><p>Nothing here.</p></body>", "not found (soft 404)"),
    ("<title>Сторінку не знайдено</title><body><p>Спробуйте пошук.</p></body>", "not found (soft 404)"),
    ("<title>Database Error</title><body><h1>Error establishing a database connection</h1></body>", "server error"),
    ("<title>Just a moment...</title><body>Checking your browser before accessing glow.test.</body>", "bot challenge"),
    ("<title>Account Suspended</title><body>This Account has been suspended.</body>", "suspended hosting"),
    ("<title>glow.test</title><body>This domain is for sale! Buy this domain.</body>", "parking page"),
])  # fmt: skip
def test_pages_that_are_not_pages(html, kind):
    from apps.wayback.classify import dead_page

    assert dead_page(html) == kind


@pytest.mark.parametrize("html", [
    "<title>How to fix a 404 error</title><body><h1>How to fix a 404 error</h1><p>" + "word " * 900 + "</p></body>",
    "<title>Forbidden City tour</title><body><h1>Forbidden City</h1><p>A day in Beijing.</p></body>",
    "<title>Top 500 serums</title><body><h1>Top 500 serums</h1><p>Our list.</p></body>",
    "<title>Glow Notes</title><body><h1>Skin care</h1><p>Real text about serums and creams.</p></body>",
])  # fmt: skip
def test_real_pages_are_never_taken_for_dead_ones(html):
    from apps.wayback.classify import dead_page

    assert dead_page(html) is None


def test_dead_pages_are_deleted_with_the_links_to_them(tmp_path):
    from apps.wayback.postprocess import process_site

    raw, out = tmp_path / "raw", tmp_path / "out"
    (raw / "old-post").mkdir(parents=True)
    (raw / "good").mkdir()
    (raw / "index.html").write_text('<html><head><title>Glow</title></head><body><h1>Glow</h1><p>Read '
                                    '<a href="/old-post/">the old post</a> and <a href="/good/">the good one</a>.'
                                    "</p></body></html>")  # fmt: skip
    (raw / "old-post" / "index.html").write_text("<html><head><title>Page not found</title></head><body>"
                                                 "<h1>404</h1><p>Sorry.</p></body></html>")  # fmt: skip
    (raw / "good" / "index.html").write_text("<html><head><title>Good</title></head><body><h1>Serums</h1>"
                                             "<p>Real text.</p></body></html>")  # fmt: skip
    (raw / "404.html").write_text("<html><head><title>404 Not Found</title></head><body><h1>404</h1></body></html>")
    rels = ["index.html", "old-post/index.html", "good/index.html", "404.html"]
    report = process_site(raw, out, Scope(host="old.test"), {r: f"http://old.test/{r}" for r in rels}, "old.test")
    assert report.dead_pages_removed == ["old-post/index.html: not found (soft 404)"] and not report.dead_homepage
    assert not (out / "old-post").exists(), "the page and its emptied directory are gone"
    assert "404" in (out / "404.html").read_text(), "the site's own 404 page stays: it is served with status 404"
    home = (out / "index.html").read_text()
    assert "Read the old post and" in home and "old-post" not in home, "the link is unwrapped, its words stay"
    assert 'href="good/"' in home
    sitemap = next(out.glob("*sitemap*.xml")).read_text()
    assert "/good/" in sitemap and "old-post" not in sitemap


def test_a_dead_home_page_is_kept_and_sent_to_review(tmp_path):
    from apps.wayback.postprocess import process_site

    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    (raw / "index.html").write_text("<html><head><title>Account Suspended</title></head><body>Suspended</body></html>")
    report = process_site(raw, out, Scope(host="old.test"), {"index.html": "http://old.test/"}, "old.test")
    assert report.dead_homepage == "suspended hosting" and (out / "index.html").is_file()
