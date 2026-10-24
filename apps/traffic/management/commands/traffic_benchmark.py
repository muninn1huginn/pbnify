"""Measure Traffic on realistic logs: what one server's collection costs on the node (time, memory, reply size)
and on the platform (storing it), for N sites in servers of --per-server (docs/TRAFFIC.md, section 10).

The logs are made a server at a time in a scratch directory (never all at once: 20 000 sites' logs would be
gigabytes) and the agent runs as it does on a node, `python3 -I -` with the script on stdin. Storing writes into
this database: sites named *.bench, deleted at the end. It refuses to run without TRAFFIC_BENCH=1 so it is never
started on a production database by mistake.

    TRAFFIC_BENCH=1 manage.py traffic_benchmark --sites 1000 --lines 300
"""

import json
import os
import random
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from apps.domains.models import Domain
from apps.infra.models import HostingProvider, Server
from apps.sites.models import Site
from apps.traffic import agent, store
from apps.traffic.collect import bot_patterns
from apps.traffic.models import TrafficDay, TrafficPage, TrafficSite

BROWSERS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile Safari/604.1",
    "Mozilla/5.0 (X11; Linux x86_64; rv:131.0) Gecko/20100101 Firefox/131.0",
]
BOTS = [
    ("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "66.249.66.{}"),
    ("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "203.0.113.{}"),  # a fake one
    ("Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)", "40.77.167.{}"),
    ("Mozilla/5.0 (compatible; AhrefsBot/7.0; +http://ahrefs.com/robot/)", "54.36.148.{}"),
    ("Mozilla/5.0 (compatible; SemrushBot/7~bl; +http://www.semrush.com/bot.html)", "85.208.96.{}"),
]
UNKNOWN = ["", "python-requests/2.31", "Go-http-client/1.1", "Dalvik/2.1.0 (Linux; U; Android 13)"]
RANGES = {"googlebot": ["66.249.64.0/19"], "bingbot": ["40.77.167.0/24"]}


def make_log(path: Path, site: str, lines: int, hour_start: float, rng: random.Random) -> int:
    """One hour of a PBN site: about half bots, a third people, the rest unknown; a few hundred URLs and some
    scanning 404s, like the live logs."""
    pages = ["/"] + [f"/blog/post-{i}/" for i in range(40)] + ["/about/", "/contact/"]
    out = []
    for n in range(lines):
        r = rng.random()
        status, uri = 200, rng.choice(pages)
        if r < 0.5:
            ua, ip = rng.choice(BOTS)
            ip = ip.format(rng.randrange(1, 250))
        elif r < 0.85:
            ua, ip = rng.choice(BROWSERS), f"198.51.{rng.randrange(256)}.{rng.randrange(1, 255)}"
            if rng.random() < 0.4:
                uri = rng.choice(["/style.css", "/img/hero.webp", "/app.js"])
        else:
            ua, ip = rng.choice(UNKNOWN), f"192.0.2.{rng.randrange(1, 255)}"
        if rng.random() < 0.08:
            status, uri = 404, rng.choice(["/wp-login.php", "/.env", f"/old-{rng.randrange(500)}/", "/xmlrpc.php"])
        referer = ["https://www.google.com/"] if rng.random() < 0.2 else []
        headers = {"User-Agent": [ua] if ua else [], "Referer": referer}
        entry = {"level": "info", "ts": hour_start + n * 3600 / lines, "logger": "http.log.access",
                 "msg": "handled request", "duration": 0.0012, "size": 18000, "status": status,
                 "request": {"remote_ip": ip, "client_ip": ip, "proto": "HTTP/2.0", "method": "GET", "host": site,
                             "uri": uri, "headers": headers}}  # fmt: skip
        out.append(json.dumps(entry))
    data = "\n".join(out) + "\n"
    path.write_text(data)
    return len(data)


class Command(BaseCommand):
    help = "Measure the Traffic collection on generated logs (TRAFFIC_BENCH=1; writes *.bench sites, then deletes them)"

    def add_arguments(self, parser):
        parser.add_argument("--sites", type=int, default=100)
        parser.add_argument("--per-server", type=int, default=50)
        parser.add_argument("--lines", type=int, default=300, help="log lines a site an hour")
        parser.add_argument("--keep", action="store_true", help="keep the bench sites and their traffic")

    def handle(self, *args, sites, per_server, lines, keep, **options):
        if os.environ.get("TRAFFIC_BENCH") != "1":
            raise CommandError("Set TRAFFIC_BENCH=1: this writes sites into the database (a scratch one, never prod)")
        rng = random.Random(7)
        provider, _ = HostingProvider.objects.get_or_create(name="bench", defaults={"api_type": "manual"})
        bots = bot_patterns()
        hour = (time.time() // 3600 - 1) * 3600
        node, store_ms, sizes, peak_rss, log_bytes, queries = [], [], [], 0, 0, []
        started = time.monotonic()
        try:
            for first in range(0, sites, per_server):
                n = min(per_server, sites - first)
                server = Server.objects.create(provider=provider, name=f"bench-{first // per_server}",
                                               ipv4=f"10.{first // 65000}.{first // 250 % 256}.{first % 250 + 1}",
                                               status=Server.Status.ACTIVE)  # fmt: skip
                domains = Domain.objects.bulk_create([Domain(name=f"s{first + i}.bench") for i in range(n)])
                batch = Site.objects.bulk_create([Site(domain=d, server=server, current_release="r1") for d in domains])
                batch = list(Site.objects.filter(pk__in=[s.pk for s in batch]).select_related("domain"))
                with tempfile.TemporaryDirectory() as tmp:
                    request = {"sites": {}, "bots": bots, "ranges": RANGES, "salt": "bench", "top": 20,
                               "budget": 20 << 20, "seconds": 80}  # fmt: skip
                    for s in batch:
                        log = Path(tmp) / f"{s.domain.name}.access.log"
                        log_bytes += make_log(log, s.domain.name, lines, hour, rng)
                        request["sites"][s.domain.name] = {"log": str(log), "cursor": store.cursor_of(None)}
                    t = time.monotonic()
                    proc = subprocess.run([sys.executable, "-I", "-"], input=agent.remote_script(request),
                                          capture_output=True, text=True, check=True)  # fmt: skip
                    node.append((time.monotonic() - t) * 1000)
                    after = resource.getrusage(resource.RUSAGE_CHILDREN)
                    peak_rss = max(peak_rss, after.ru_maxrss)
                    sizes.append(len(proc.stdout))
                reply = json.loads(proc.stdout)
                sent = {s.pk: store.cursor_of(None) for s in batch}
                t = time.monotonic()
                with _queries() as q:
                    store.apply(batch, sent, reply)
                store_ms.append((time.monotonic() - t) * 1000)
                queries.append(q.count)
            total = time.monotonic() - started
            servers = len(node)
            self.stdout.write(json.dumps({
                "sites": sites, "servers": servers, "lines_per_site_hour": lines,
                "log_mb_per_hour": round(log_bytes / 2**20, 1),
                "node_ms_per_server": {"median": round(statistics.median(node)), "max": round(max(node))},
                "node_peak_rss_mb": round(peak_rss / 1024, 1),
                "reply_kb_per_server": {"median": round(statistics.median(sizes) / 1024, 1),
                                        "max": round(max(sizes) / 1024, 1)},
                "network_mb_per_hour": round(sum(sizes) / 2**20, 2),
                "store_ms_per_server": {"median": round(statistics.median(store_ms)), "max": round(max(store_ms))},
                "store_queries_per_server": round(statistics.median(queries)),
                "platform_worker_s_per_hour": round(sum(store_ms) / 1000, 1),
                "rows": {"days": TrafficDay.objects.filter(site__domain__name__endswith=".bench").count(),
                         "pages": TrafficPage.objects.filter(site__domain__name__endswith=".bench").count()},
                "db_bytes_per_day_row": _row_bytes(),
                "wall_s": round(total, 1),
            }, indent=2))  # fmt: skip
        finally:
            if not keep:
                benches = Site.objects.filter(domain__name__endswith=".bench")
                TrafficDay.objects.filter(site__in=benches).delete()
                TrafficPage.objects.filter(site__in=benches).delete()
                TrafficSite.objects.filter(site__in=benches).delete()
                ids = list(benches.values_list("domain_id", flat=True))
                benches.delete()
                Domain.objects.filter(pk__in=ids).delete()
                Server.objects.filter(provider=provider).delete()


class _queries:
    def __enter__(self):
        from django.test.utils import CaptureQueriesContext

        self.ctx = CaptureQueriesContext(connection)
        self.ctx.__enter__()
        return self

    def __exit__(self, *exc):
        self.ctx.__exit__(*exc)
        self.count = len(self.ctx.captured_queries)


def _row_bytes() -> int | None:
    """The average stored size of a TrafficDay row, Postgres only (pg_column_size of the whole row)."""
    if connection.vendor != "postgresql":
        return None
    with connection.cursor() as c:
        c.execute("SELECT avg(pg_column_size(t.*))::int FROM traffic_trafficday t")
        return c.fetchone()[0]
