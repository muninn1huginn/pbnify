"""The renderer (docs/MIGRATION.md, section 7): a page written by JavaScript, opened in Chromium, returned as HTML.

POST /render {"url": ...} -> {"status", "url" (after redirects), "html", "requests", "blocked": [...]}.

It runs in a container of its own: no secrets, no volumes, a read-only file system, limits on CPU, memory and
processes, and a network whose only way out is the render proxy (proxy.py), which connects to public addresses
only. Here, every request the page makes is checked as well (http/https, data: and blob: only; no literal private
address; at most MAX_REQUESTS a page); service workers, downloads, pop-ups and permissions are off. Each page gets a
fresh browser context, and the browser is restarted after RESTART_AFTER pages.

The platform never runs the page's code itself: it receives this HTML and treats it like any fetched page.
"""

import ipaddress
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

PROXY = os.environ.get("RENDER_PROXY", "http://render-proxy:3128")
TIMEOUT_MS = int(os.environ.get("RENDER_TIMEOUT_MS", "30000"))
MAX_HTML = int(os.environ.get("RENDER_MAX_HTML", str(5 * 1024 * 1024)))
MAX_REQUESTS = int(os.environ.get("RENDER_MAX_REQUESTS", "400"))
RESTART_AFTER = 50
LOCAL_NAMES = ("localhost", ".local", ".internal", ".lan", ".home", ".localdomain")


def request_allowed(url: str) -> bool:
    """A request the page may make: web schemes, never a literal private address or a local name (the proxy
    checks every name's addresses too: this is the second line)."""
    parts = urlsplit(url)
    if parts.scheme in ("data", "blob"):
        return True
    if parts.scheme not in ("http", "https", "ws", "wss") or not parts.hostname or parts.username or parts.password:
        return False
    host = parts.hostname.lower().rstrip(".")
    if host == "localhost" or host.endswith(LOCAL_NAMES) or ("." not in host and not host.startswith("[")):
        return False
    try:
        return ipaddress.ip_address(host.strip("[]")).is_global
    except ValueError:
        return True  # a name: the proxy resolves it and refuses a private one


class Renderer:
    """One Chromium, one render at a time."""

    def __init__(self):
        self.pw = sync_playwright().start()
        self.browser = None
        self.used = 0

    def _browser(self):
        if self.browser is None or self.used >= RESTART_AFTER or not self.browser.is_connected():
            if self.browser is not None:
                try:
                    self.browser.close()
                except PlaywrightError:
                    pass
            self.browser = self.pw.chromium.launch(proxy={"server": PROXY}, args=[
                "--disable-dev-shm-usage", "--disable-extensions", "--disable-background-networking",
                "--no-first-run", "--disable-sync", "--metrics-recording-only", "--mute-audio",
            ])  # fmt: skip
            self.used = 0
        self.used += 1
        return self.browser

    def render(self, url: str) -> dict:
        if not request_allowed(url) or urlsplit(url).scheme not in ("http", "https"):
            return {"error": "not a public http(s) address"}
        context = self._browser().new_context(
            service_workers="block", accept_downloads=False, java_script_enabled=True, ignore_https_errors=False,
            user_agent="PBNify-Migration/1.0 (+the site owner's own migration)",
            viewport={"width": 1280, "height": 900},
        )  # fmt: skip
        blocked, count = [], [0]

        def route(r):
            count[0] += 1
            if count[0] > MAX_REQUESTS or not request_allowed(r.request.url):
                if len(blocked) < 50:
                    blocked.append(r.request.url[:300])
                return r.abort()
            return r.continue_()

        try:
            context.route("**/*", route)
            page = context.new_page()
            page.on("popup", lambda p: p.close())
            page.on("dialog", lambda d: d.dismiss())
            response = page.goto(url, wait_until="load", timeout=TIMEOUT_MS)
            try:
                page.wait_for_load_state("networkidle", timeout=min(10000, TIMEOUT_MS))
            except PlaywrightError:
                pass  # a page that keeps polling: what is there by now
            html = page.content()
            if len(html.encode()) > MAX_HTML:
                return {"error": "the rendered page is too large"}
            return {"status": response.status if response else 0, "url": page.url, "html": html,
                    "requests": count[0], "blocked": blocked}  # fmt: skip
        except PlaywrightError as exc:
            return {"error": str(exc).splitlines()[0][:300]}
        finally:
            context.close()


class Handler(BaseHTTPRequestHandler):
    renderer: Renderer

    def _answer(self, code: int, data: dict) -> None:
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._answer(200 if self.path == "/healthz" else 404, {"ok": self.path == "/healthz"})

    def do_POST(self):
        if self.path != "/render":
            return self._answer(404, {"error": "not found"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            url = str(json.loads(self.rfile.read(min(size, 8192)) or b"{}").get("url") or "")
        except (ValueError, AttributeError):
            return self._answer(400, {"error": '{"url": …}'})
        out = self.renderer.render(url)
        self._answer(422 if "error" in out else 200, out)

    def log_message(self, fmt, *args):
        print(fmt % args, file=sys.stderr, flush=True)


if __name__ == "__main__":
    Handler.renderer = Renderer()
    # One request at a time, on the thread that started Playwright (its sync API stays on one thread); the
    # container's CPU and memory limits are sized for one Chromium. Callers wait their turn (the worker's timeout).
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
