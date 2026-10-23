"""Third-party policy: a restored site must not make the browser contact any other host."""

from pathlib import Path

import pytest

from apps.builder.static_builder import validate_build
from apps.wayback.postprocess import process_site
from apps.wayback.sanitize import audit_html
from apps.wayback.scope import Scope

DIRTY = """<html><head>
<meta name="google-site-verification" content="OLDOWNER">
<meta name="yandex-verification" content="OLD">
<meta property="fb:app_id" content="123">
<meta name="author" content="Olena Former-Owner">
<meta property="article:author" content="https://facebook.com/olena.former">
<meta name="twitter:creator" content="@olenaformer">
<meta http-equiv="refresh" content="30;url=http://spam.example/">
<base href="http://glow.test/">
<link rel="dns-prefetch" href="//www.google-analytics.com">
<link rel="preconnect" href="https://fonts.gstatic.com">
<link rel="pingback" href="http://glow.test/xmlrpc.php">
<link rel="alternate" type="application/rss+xml" href="http://feeds.feedburner.com/glow">
<link rel="stylesheet" href="http://ajax.googleapis.com/ajax/libs/jqueryui/1.8/themes/base/jquery-ui.css">
<link rel="stylesheet" href="http://cdn.someads.example/widget.css">
<script src="http://ajax.googleapis.com/ajax/libs/jquery/1.7.1/jquery.min.js"></script>
<script async src="https://www.googletagmanager.com/gtag/js?id=G-XYZ"></script>
<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}gtag('config','G-XYZ');</script>
<script>var _paq=window._paq||[];_paq.push(['trackPageView']);</script>
<script>(function(m,e,t,r,i,k,a){m[i]=m[i]||function(){};})(window,document,'script','https://mc.yandex.ru/metrika/tag.js','ym');ym(123,'init');</script>
<script>var s=document.createElement('script');s.src='https://widgets.unknown-vendor.example/w.js';document.body.appendChild(s);</script>
<script>var img=new Image();img.src='img/hover.png';</script>
<style>@import url("http://fonts.googleapis.com/css?family=Lato"); body{background:url(http://tracker.example/bg.gif)}</style>
</head><body>
<p>Text <a href="http://other.example/page" onclick="_gaq.push(['_trackEvent','out'])">Partner</a></p>
<a href="/about/" onclick="pageTracker._trackPageview('/x')">About</a>
<img src="http://pixel.example/p.gif" width="1" height="1">
<img src="http://images.other-cdn.example/photo.jpg" alt="photo">
<img src="img/logo.png" style="background:url('http://ads.example/x.png')">
<iframe src="https://www.youtube.com/embed/abc"></iframe>
<object data="movie.swf"><embed src="http://cdn.example/movie.swf"></object>
<noscript><img src="https://www.facebook.com/tr?id=1&ev=PageView"></noscript>
<div id="fb-root"></div>
<form action="http://lists.example/subscribe"><input name="e"></form>
<!-- Analytics account UA-12345-1 -->
</body></html>"""


@pytest.fixture
def raw(tmp_path):
    raw = tmp_path / "raw"
    (raw / "about").mkdir(parents=True)
    (raw / "img").mkdir()
    (raw / "index.html").write_text(DIRTY)
    (raw / "about" / "index.html").write_text("<html><body>About</body></html>")
    (raw / "img" / "logo.png").write_bytes(b"PNG")
    (raw / "img" / "hover.png").write_bytes(b"PNG")
    (raw / "js").mkdir()
    (raw / "js" / "stats.js").write_text("var _gaq=_gaq||[];_gaq.push(['_setAccount','UA-1']);")
    (raw / "js" / "menu.js").write_text("function menu(){return 1}")
    # library files already restored from the archive by the downloader
    jq = raw / "_ext" / "ajax.googleapis.com" / "ajax" / "libs" / "jquery" / "1.7.1"
    jq.mkdir(parents=True)
    (jq / "jquery.min.js").write_text("/*! jQuery */")
    return raw


def run(raw: Path, out: Path, outbound="remove"):
    report = process_site(raw, out, Scope(host="glow.test"), {"index.html": "http://glow.test/"}, "glow.test",
                          outbound=outbound)  # fmt: skip
    return report, (out / "index.html").read_text()


def test_everything_third_party_is_gone(raw, tmp_path):
    report, html = run(raw, tmp_path / "out")
    lowered = html.lower()
    for needle in ["google-analytics", "googletagmanager", "gtag(", "_paq", "mc.yandex", "ym(", "unknown-vendor",
                   "_gaq", "pagetracker", "pixel.example", "facebook.com/tr", "youtube.com", "movie.swf",
                   "someads", "tracker.example", "ads.example", "other-cdn", "feedburner", "spam.example",
                   "site-verification", "yandex-verification", "fb:app_id", "dns-prefetch", "preconnect", "pingback",
                   "<base", "<form", "fb-root", "ua-12345", "fonts.googleapis", "former"]:  # fmt: skip
        assert needle not in lowered, needle
    assert audit_html(html, "http://glow.test/", {"glow.test"}) == []
    assert report.external_leftovers == []


def test_what_the_site_needs_survives(raw, tmp_path):
    report, html = run(raw, tmp_path / "out")
    # jQuery from a library CDN is served locally from the archive copy
    assert 'src="_ext/ajax.googleapis.com/ajax/libs/jquery/1.7.1/jquery.min.js"' in html
    assert 'src="img/logo.png"' in html and "img.src='img/hover.png'" in html  # local rollover JS kept
    assert 'href="about/"' in html and "onclick" not in html  # tracking handler stripped, link kept
    assert "Partner" in html  # outbound link removed, anchor text kept
    assert report.outbound_domains == {"other.example": 1}
    assert report.outbound_links_removed == 1 and report.verification_meta_removed == 6


def test_tracking_js_files_are_neutralized(raw, tmp_path):
    out = tmp_path / "out"
    report, _ = run(raw, out)
    assert "_gaq" not in (out / "js" / "stats.js").read_text()
    assert (out / "js" / "menu.js").read_text() == "function menu(){return 1}"
    assert report.tracking_js_files_neutralized == 1


def test_outbound_policy_nofollow_and_keep(raw, tmp_path):
    _, html = run(raw, tmp_path / "a", outbound="nofollow")
    assert 'href="http://other.example/page"' in html and 'rel="nofollow noopener noreferrer"' in html
    _, html = run(raw, tmp_path / "b", outbound="keep")
    assert 'href="http://other.example/page"' in html and "nofollow" not in html


def test_audit_catches_what_cleanup_does_not_know(tmp_path):
    html = '<html><body><video poster="https://cdn.newvendor.example/p.jpg"></video>' \
           '<div style="background:url(//x.example/a.png)"></div></body></html>'  # fmt: skip
    found = audit_html(html, "http://glow.test/", {"glow.test"})
    assert len(found) == 2


def test_cdn_library_is_restored_from_the_archive(settings, tmp_path, fakes, admin_user):
    """End to end: the downloader fetches the jQuery CDN file from the archive into /_ext/."""
    from apps.core.jobs import create_job, run_job
    from apps.core.models import Job
    from apps.domains.models import Domain
    from apps.sites.models import Site
    from apps.wayback import cdx
    from apps.wayback.services import ensure_plan

    from .fake_archive import HOME, FakeArchive

    jquery = "http://ajax.googleapis.com/ajax/libs/jquery/1.7.1/jquery.min.js"

    class WithCdn(FakeArchive):
        def __init__(self):
            super().__init__()
            self.all = self.all + [("20160101000000", jquery, "application/javascript", "/*! jQuery v1.7.1 */")]

        def raw(self, ts, url):
            resp = super().raw(ts, url)
            if self._norm(url) == "glow.test/" and resp.status_code == 200 and "Glow Notes" in resp.text:
                body = HOME.replace("</head>", f'<script src="{jquery}"></script></head>')
                return type(resp)(200, content=body.encode(), headers={"content-type": "text/html"})
            return resp

    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.6
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source=Domain.Source.OWNED)
    plan = ensure_plan(Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK))
    cdx.TRANSPORT_OVERRIDE = WithCdn().transport()
    try:
        job = create_job("wayback_restore", plan.site)
        result = run_job(job.pk)
    finally:
        cdx.TRANSPORT_OVERRIDE = None
    job.refresh_from_db()
    plan.refresh_from_db()
    assert result.status == Job.Status.SUCCEEDED, job.error
    out = Path(plan.output_dir)
    assert (out / "_ext/ajax.googleapis.com/ajax/libs/jquery/1.7.1/jquery.min.js").read_text() == "/*! jQuery v1.7.1 */"
    assert 'src="_ext/ajax.googleapis.com/ajax/libs/jquery/1.7.1/jquery.min.js"' in (out / "index.html").read_text()
    assert plan.quality_report["postprocess"]["external_leftovers"] == []


def test_css_string_imports_are_relinked(tmp_path):
    raw = tmp_path / "raw"
    (raw / "css").mkdir(parents=True)
    (raw / "index.html").write_text('<html><head><style>@import "/css/flu.css";</style></head><body>x</body></html>')
    (raw / "css" / "flu.css").write_text("@import 'main.css';\n@import 'gone.css';\nbody{color:red}")
    (raw / "css" / "main.css").write_text("p{margin:0}")
    out = tmp_path / "out"
    report, html = run(raw, out)
    assert '@import "css/flu.css";' in html
    css = (out / "css" / "flu.css").read_text()
    assert '@import "main.css";' in css and "gone.css" not in css
    assert report.missing_assets_removed == 1


def test_ie_conditional_comments_are_dropped_but_revealed_markup_kept(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "index.html").write_text(
        "<html><head>"
        '<!--[if lt IE 7]><link rel="stylesheet" href="/css/style_print.css"><![endif]-->'
        '<!--[if !IE]><!--><link rel="stylesheet" href="/css/modern.css"><!--<![endif]-->'
        "</head><body>x</body></html>"
    )
    (raw / "css").mkdir()
    (raw / "css" / "modern.css").write_text("p{margin:0}")
    out = tmp_path / "out"
    report, html = run(raw, out)
    assert "style_print" not in html and "[if" not in html and "endif" not in html
    assert 'href="css/modern.css"' in html
    assert report.ie_conditionals_removed == 1
    assert validate_build(out, ("index.html",)) == []


def test_file_names_ending_in_index_html_are_not_directories():
    from apps.wayback.postprocess import Rewriter

    assert Rewriter.relative("general/a.html", "general/workshopindex.html") == "workshopindex.html"
    assert Rewriter.relative("general/a.html", "general/index.html") == "./"
    assert Rewriter.relative("a.html", "general/index.html") == "general/"
