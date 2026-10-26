"""Website Migration, stage 4: pages written by JavaScript, rendered in the isolated container, kept static here."""

import importlib.util
import json
import socket
import sys
import types
from pathlib import Path

import httpx
import pytest

from apps.migration import render, services, source
from apps.migration.models import MigrationJob

from . import test_migration as stage1

ROUTES = stage1.ROUTES
admin, live_web, target = stage1.admin, stage1.live_web, stage1.target  # the fixtures of the stage 1 tests

pytestmark = pytest.mark.django_db
RENDERER = Path(__file__).resolve().parent.parent / "deploy" / "renderer"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"renderer_{name}", RENDERER / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def proxy():
    return load("proxy")


@pytest.fixture
def server(monkeypatch):
    # The renderer's image has Playwright; here only its checks are tested, so the module is a stand-in.
    api = types.ModuleType("playwright.sync_api")
    api.Error, api.sync_playwright = Exception, lambda: None
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    return load("server")


def resolves(monkeypatch, proxy, table: dict):
    def getaddrinfo(host, port, *a, **kw):
        if host not in table:
            raise socket.gaierror("unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in table[host]]

    monkeypatch.setattr(proxy.socket, "getaddrinfo", getaddrinfo)


@pytest.mark.parametrize(
    "host,port",
    [
        ("127.0.0.1", 80),
        ("10.0.60.11", 443),
        ("172.16.0.5", 443),
        ("172.31.250.1", 80),
        ("192.168.1.1", 80),
        ("169.254.169.254", 80),
        ("::1", 443),
        ("localhost", 80),
        ("93.184.215.14", 22),  # a public address, but not a web port
        ("", 443),
    ],
)
def test_the_proxy_refuses_anything_but_public_web_addresses(proxy, host, port):
    assert proxy.allowed(host, port) is None


def test_the_proxy_resolves_names_itself_and_every_address_must_be_public(proxy, monkeypatch):
    resolves(monkeypatch, proxy, {"site.example": ["93.184.215.14"], "rebind.example": ["93.184.215.14", "10.0.0.2"],
                                  "db": ["172.31.250.3"]})  # fmt: skip
    assert proxy.allowed("site.example", 443) == "93.184.215.14", "the address it checked is the one it connects to"
    assert proxy.allowed("rebind.example", 443) is None, "one private address among public ones"
    assert proxy.allowed("db", 5432) is None and proxy.allowed("db", 80) is None
    assert proxy.allowed("nowhere.example", 80) is None


def test_the_proxy_reads_both_kinds_of_request_line(proxy):
    assert proxy.target_of("CONNECT", "cdn.example.com:443") == ("cdn.example.com", 443, "")
    assert proxy.target_of("CONNECT", "[2606:4700::1]:443") == ("2606:4700::1", 443, "")
    assert proxy.target_of("GET", "http://site.example:8080/a/b?x=1") == ("site.example", 8080, "/a/b?x=1")
    assert proxy.target_of("GET", "http://site.example") == ("site.example", 80, "/")
    for bad in ("/relative", "ftp://site.example/", "https://site.example/"):
        with pytest.raises(ValueError):
            proxy.target_of("GET", bad)


@pytest.mark.parametrize(
    "url,ok",
    [
        ("file:///etc/passwd", False),
        ("ftp://site.example/x", False),
        ("chrome://settings", False),
        ("http://10.0.0.1/", False),
        ("http://169.254.169.254/latest/meta-data/", False),
        ("http://[::1]:8000/", False),
        ("http://localhost:8000/", False),
        ("http://intranet/", False),
        ("http://web.local/", False),
        ("https://user:pw@site.example/", False),
        ("https://cdn.example.com/x.js", True),
        ("wss://live.example.com/socket", True),
        ("http://93.184.215.14/", True),
        ("data:image/png;base64,AAAA", True),
    ],
)
def test_every_request_a_page_makes_is_checked_in_the_renderer_too(server, url, ok):
    assert server.request_allowed(url) is ok


def renderer_answers(monkeypatch, settings, answer):
    settings.MIGRATION_RENDERER_URL = "http://renderer:8080"
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = json.loads(request.content)["url"]
        asked.append(url)
        return answer(url)

    monkeypatch.setattr(render, "TRANSPORT_OVERRIDE", httpx.MockTransport(handler))
    monkeypatch.setattr(render, "public_host", lambda host: host.endswith(".test"))
    return asked


def drawn(url: str, links: str = "") -> httpx.Response:
    html = (
        f'<html><head><script src="/app.js"></script><script type="application/ld+json">{{"@type":"Cafe"}}</script>'
        f"</head><body><main><h1>Drawn by JS</h1>{links}<script>boot()</script></main></body></html>"
    )
    return httpx.Response(200, json={"status": 200, "url": url, "html": html, "requests": 3, "blocked": []})


def test_the_client_asks_only_for_the_sources_own_public_pages_and_keeps_its_limits(
    target, admin, live_web, monkeypatch, settings
):
    job = MigrationJob(site=target, source_url="https://oldcafe.test/", source_host="oldcafe.test")
    renderer_answers(monkeypatch, settings, lambda url: drawn(url))
    out = render.render(job, "https://oldcafe.test/")
    assert out.status == 200 and "Drawn by JS" in out.html and job.bytes_downloaded == len(out.html.encode())
    for url in ("https://evil.test/", "file:///etc/passwd", "https://oldcafe.test.evil.com/"):
        with pytest.raises(render.RenderError):
            render.render(job, url)

    renderer_answers(monkeypatch, settings, lambda url: drawn("https://evil.test/"))
    with pytest.raises(render.RenderError, match="another host"):
        render.render(job, "https://oldcafe.test/")

    renderer_answers(monkeypatch, settings, lambda url: drawn(url))
    settings.MIGRATION_FILE_BYTES = 100
    with pytest.raises(render.RenderError, match="limits"):
        render.render(job, "https://oldcafe.test/")

    renderer_answers(monkeypatch, settings, lambda url: httpx.Response(422, json={"error": "net::ERR_TIMED_OUT"}))
    with pytest.raises(render.RenderError, match="ERR_TIMED_OUT"):
        render.render(job, "https://oldcafe.test/")


def test_the_rendered_copy_is_static_but_keeps_its_json_ld():
    html, removed = render.static(drawn("https://oldcafe.test/").json()["html"])
    assert removed == 2 and "boot()" not in html and "app.js" not in html
    assert 'application/ld+json">{"@type":"Cafe"}' in html and "Drawn by JS" in html


def test_rendering_is_only_asked_for_when_the_platform_has_a_renderer(target, admin, live_web, settings):
    settings.MIGRATION_RENDERER_URL = ""
    with pytest.raises(Exception, match="not set up"):
        services.start(target, admin, source_url="https://oldcafe.test/", attested=True, render_js=True)


def test_a_scan_with_rendering_keeps_the_drawn_pages_without_scripts_and_follows_their_links(
    target, admin, live_web, monkeypatch, settings
):
    def answer(url):
        if url == "https://oldcafe.test/":
            return drawn(url, '<a href="/about/">About</a> <a href="/only-in-js/">Shop</a>')
        if url.endswith("/about/"):
            return httpx.Response(422, json={"error": "Timeout 30000ms exceeded"})
        return drawn(url)

    asked = renderer_answers(monkeypatch, settings, answer)
    monkeypatch.setitem(ROUTES, "https://oldcafe.test/only-in-js/", (200, "<html><body></body></html>", "text/html"))
    job = services.start(target, admin, source_url="https://oldcafe.test/", attested=True, mode="selected",
                         render_js=True)  # fmt: skip
    assert job.render_js and "https://oldcafe.test/" in asked
    home = job.pages.get(url="https://oldcafe.test/")
    stored = (source.snapshot_dir(job) / home.path).read_text()
    assert "Drawn by JS" in stored and "<script>" not in stored and "app.js" not in stored and "ld+json" in stored
    assert job.pages.get(url="https://oldcafe.test/only-in-js/").status == "saved", "the drawn links are followed"
    about = job.pages.get(url="https://oldcafe.test/about/")
    assert about.status == "saved" and about.error.startswith("render: ")
    assert "We roast." in (source.snapshot_dir(job) / about.path).read_text(), "a failed render keeps the fetched page"
    stats = job.analysis["render"]
    assert stats["render_failed"] == 1 and stats["rendered"] == len(asked) - 1 and stats["scripts_removed"] >= 2
    assert job.analysis["renderer_available"] is True
