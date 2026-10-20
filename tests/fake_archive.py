"""A small simulated archive.org (CDX + id_ raw files) for offline tests."""

import asyncio
import json
import re
from urllib.parse import parse_qs, urlsplit

import httpx

GOOD_TEXT = "Our skincare notes explain how ingredients work and how to build a gentle routine for the skin. " * 6


def page(title, body, extra_head=""):
    return (f"<html><head><title>{title}</title>{extra_head}"
            f'<link rel="stylesheet" href="/css/site.css"></head><body>{body}</body></html>')  # fmt: skip


HOME = page(
    "Glow Notes",
    f"""<h1>Glow Notes</h1><p>{GOOD_TEXT}</p>
    <a href="http://www.glow.test/about/">About</a>
    <a href="/articles/retinol.html">Retinol</a>
    <a href="https://web.archive.org/web/2016id_/http://glow.test/articles/spf.html">SPF</a>
    <a href="/articles/gone.html">Gone article</a>
    <a href="https://other.example/">Partner</a>
    <a href="http://blog.glow.test/">Our blog</a>
    <a href="/docs/guide.pdf">Guide (PDF)</a>
    <video src="/media/intro.mp4"></video>
    <img src="/img/huge.jpg">
    <img src="/img/logo.png"><img src="/img/missing.png">
    <form action="/subscribe"><input name="email"></form>
    <script src="https://www.google-analytics.com/ga.js"></script>
    <script>var _gaq = _gaq || [];</script>
    <script src="http://cdn.dead-widgets.example/w.js"></script>
    <script src="/js/menu.js"></script>""",
    '<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">',
)
PARKED = page("glow.test is for sale", "This domain may be for sale. Buy this domain at sedo.com today.")
ABOUT_CP1251 = page("Про нас", "<p>Ми пишемо про догляд за шкірою.</p>" + "<p>Текст сторінки про нас.</p>" * 20).encode(
    "cp1251"
)

# (timestamp, url, mimetype, body)
CAPTURES = [
    ("20120301000000", "http://glow.test/", "text/html", HOME),
    ("20160301000000", "http://www.glow.test/", "text/html", HOME),
    ("20160301000001", "http://glow.test/about/", "text/html", ABOUT_CP1251),
    ("20160301000002", "http://glow.test/articles/retinol.html", "text/html",
     page("Retinol", f"<p>{GOOD_TEXT}</p><a href='../about/'>about</a><a href='/articles/old/deep.html'>deep</a>")),
    ("20160301000003", "http://glow.test/articles/spf.html", "text/html", page("SPF", f"<p>{GOOD_TEXT}</p>")),
    ("20160301000004", "http://glow.test/css/site.css", "text/css",
     "body{background:url(/img/bg.png)} .x{background:url('http://web.archive.org/web/2016im_/http://glow.test/img/logo.png')}"),
    ("20160301000005", "http://glow.test/img/logo.png", "image/png", "PNGDATA"),
    ("20160301000006", "http://glow.test/js/menu.js", "application/javascript", "var m=1; var over='/img/hover.png';"),
    ("20160301000008", "http://glow.test/img/hover.png", "image/png", "PNGDATA"),  # used only from a script
    ("20160301000009", "http://glow.test/img/orphan.png", "image/png", "PNGDATA"),  # in the archive, used nowhere
    ("20160301000007", "http://glow.test/articles/index-tracking.html?utm_source=x", "text/html",
     page("Dup", f"<p>{GOOD_TEXT}</p>")),
    ("20160301000010", "http://blog.glow.test/", "text/html",
     page("Glow blog", f"<p>{GOOD_TEXT}</p><a href='/post-1.html'>Post</a><a href='http://glow.test/about/'>About</a>")),
    ("20160301000011", "http://blog.glow.test/post-1.html", "text/html", page("Post 1", f"<p>{GOOD_TEXT}</p>")),
    ("20200601000000", "http://glow.test/", "text/html", PARKED),
    ("20200601000001", "http://glow.test/casino.html", "text/html", page("Casino", "casino slots poker " * 10)),
]  # fmt: skip
BIG = b"x" * (6 * 1024 * 1024)  # above the default 5 MiB cap
CAPTURES += [
    ("20160301000020", "http://glow.test/docs/guide.pdf", "application/pdf", b"%PDF-1.4 guide"),
    ("20160301000021", "http://glow.test/media/intro.mp4", "video/mp4", b"\x00" * 1000),
    ("20160301000022", "http://glow.test/img/huge.jpg", "image/jpeg", BIG),
]
# The listing points at a timestamp without an exact body, so raw fetches get a 302 (as on archive.org).
LISTING_TS_OVERRIDE = {"http://glow.test/articles/spf.html": "20160301000099"}
# Not in the site-wide listing (e.g. outside the collapse window) but findable by closest lookup:
HIDDEN = [("20170101000000", "http://glow.test/img/bg.png", "image/png", "BGDATA")]


class FakeArchive:
    OUTAGE = (b"<html><head><title>Internet Archive: Temporarily Offline</title></head>"
              b"<body>Internet Archive services are temporarily offline.</body></html>")  # fmt: skip

    def __init__(self, fail_first_cdx_with_429=False, outage_requests=0, slow=None):
        self.slow = slow or {}  # url substring -> seconds to stall before answering
        self.calls = []
        self.fail_429 = fail_first_cdx_with_429
        self.outage_requests = outage_requests  # first N requests get the "Temporarily Offline" page (HTTP 200)
        self.all = CAPTURES + HIDDEN

    def transport(self):
        return httpx.MockTransport(self.handle)

    @staticmethod
    def _norm(url):
        parts = urlsplit(url if "://" in url else "http://" + url)
        host = (parts.hostname or "").removeprefix("www.")
        return host + (parts.path or "/") + (f"?{parts.query}" if parts.query else "")

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        for needle, seconds in self.slow.items():
            if needle in str(request.url) and "/web/" in str(request.url):
                await asyncio.sleep(seconds)
        if self.outage_requests > 0:
            self.outage_requests -= 1
            return httpx.Response(200, content=self.OUTAGE, headers={"content-type": "text/html; charset=utf-8"})
        if request.url.path == "/cdx/search/cdx":
            if self.fail_429:
                self.fail_429 = False
                return httpx.Response(429, headers={"Retry-After": "0"})
            return self.cdx(parse_qs(request.url.query.decode()))
        m = re.match(r"^/web/(\d+)id_/(.+)$", request.url.raw_path.decode())
        if m:
            return self.raw(m.group(1), m.group(2))
        return httpx.Response(404)

    def cdx(self, q):
        q = {k: v[0] for k, v in q.items()}
        header = ["timestamp", "original", "statuscode", "mimetype"]
        url = q["url"]
        if url.endswith("/*"):
            # Reproduces the real-world bug: wildcard + paging returns only the root URL.
            rows = [[t, u, "200", m] for t, u, m, _ in CAPTURES if self._norm(u) == "glow.test/"]
        elif q.get("matchType") == "prefix":
            if "page" in q:
                return httpx.Response(400, text="paged mode is not simulated: use resumeKey")
            listing = [[LISTING_TS_OVERRIDE.get(u, t), u, "200", m] for t, u, m, _ in CAPTURES]
            listing.append(["20160101000000", "http://glow.test.evil.example/", "200", "text/html"])
            # limit + showResumeKey: two chunks chained by a resume key, like the real CDX server.
            half = len(listing) // 2
            if q.get("resumeKey") == "k1":
                return httpx.Response(200, text=json.dumps([header, *listing[half:]]))
            return httpx.Response(200, text=json.dumps([header, *listing[:half], [], ["k1"]]))
        else:
            key = self._norm(url)
            matches = [c for c in self.all if self._norm(c[1]) == key]
            target = int(q.get("closest", "0"))
            matches.sort(key=lambda c: abs(int(c[0]) - target))
            rows = [[t, u, "200", m] for t, u, m, _ in matches[:1]]
        return httpx.Response(200, text=json.dumps([header, *rows]) if rows else "")

    def raw(self, ts, url):
        key = self._norm(url)
        exact = [c for c in self.all if c[0] == ts and self._norm(c[1]) == key]
        if exact:
            body = exact[0][3]
            return httpx.Response(200, content=body if isinstance(body, bytes) else body.encode(),
                                  headers={"content-type": exact[0][2]})  # fmt: skip
        near = sorted((c for c in self.all if self._norm(c[1]) == key), key=lambda c: abs(int(c[0]) - int(ts)))
        if near:
            return httpx.Response(302, headers={"location": f"/web/{near[0][0]}id_/{near[0][1]}"})
        return httpx.Response(404)
