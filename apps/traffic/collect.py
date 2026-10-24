"""One server's collection: its sites' cursors out, the agent run there (one SSH), the reply stored.

Run on the "traffic" worker, which holds the deploy key (docs/TRAFFIC.md). A server is collected by one
collection at a time (a lock in the cache); store.apply also refuses a site whose cursor moved meanwhile. The
agent runs under `timeout` and `nice` and stops reading on its own a little before (TRAFFIC_AGENT_SECONDS):
a big log or a slow disk costs this collection time, never the sites' visitors or a deploy.

A collection is "ok" only when every site was read; one that missed some ("partial") or did not reach the
server ("failed") says so, and the sites it missed keep their cursor and are read first next time.
"""

import hashlib
import hmac
import json
import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone

from apps.deploy.deployers import LocalDeployer, get_deployer
from apps.sites.models import Site

from . import agent, ranges, store
from .models import TrafficServerState, TrafficSite

log = logging.getLogger(__name__)
LOCK = "traffic:server:{}"
S = TrafficServerState.Status


class CollectFailed(Exception):
    pass


def bot_patterns() -> list[list[str]]:
    """[name, Python regex] in the order they are tried: the Crawler Access registry (search engines first, so a
    "Googlebot … compatible; bot" is Googlebot), then the search engines' own tokens it may not list."""
    from apps.crawlers.models import Category, CrawlerRule
    from apps.crawlers.policy import SEARCH_ENGINE_TOKENS, escape, rule_regex

    first = [Category.SEARCH_ENGINES, Category.SEO_ANALYTICS, Category.MONITORING, Category.GENERIC, Category.CUSTOM]
    rules = sorted(CrawlerRule.objects.all(), key=lambda r: (first.index(r.category) if r.category in first else 9,
                                                             r.name.lower()))  # fmt: skip
    out = [[r.name.lower(), "(?i)" + rule_regex(r.pattern, r.match)] for r in rules]
    covered = {name for name, _ in out}
    out += [[t.lower(), "(?i)" + escape(t)] for t in SEARCH_ENGINE_TOKENS if t.lower() not in covered]
    return out


def salt() -> str:
    """Stable for the platform (a day's sketches merge across hours and collections), not guessable from outside."""
    return hmac.new(settings.SECRET_KEY.encode(), b"traffic-visitors", hashlib.sha256).hexdigest()


def collectable_sites(server) -> list:
    """Its deployed sites (a release on the server: Caddy serves them and writes their log), the ones waiting
    longest first: a collection that runs out of time leaves the freshest ones for the next."""
    return list(Site.objects.filter(server=server).exclude(current_release="").select_related("domain")
                .order_by(F("traffic__collected_at").asc(nulls_first=True), "pk"))  # fmt: skip


def request_for(server, sites, sent: dict, deployer) -> dict:
    return {
        "sites": {s.domain.name: {"log": str(deployer.access_log_path(s.domain.name)), "cursor": sent[s.pk]}
                  for s in sites},
        "bots": bot_patterns(), "ranges": ranges.current(), "salt": salt(), "top": settings.TRAFFIC_TOP_SENT,
        "budget": settings.TRAFFIC_READ_BUDGET, "seconds": settings.TRAFFIC_AGENT_SECONDS,
        # Cloudflare's visitor header is believed only where this server's own tunnel put it there
        "trust_cf": bool(server.uses_tunnel),
        # the platform's own requests (health checks, verification probes) are left out of every count
        "own": ranges.own(),
    }  # fmt: skip


def run_agent(deployer, request: dict) -> dict:
    if isinstance(deployer, LocalDeployer):
        return agent.run(request)
    limit = settings.TRAFFIC_SSH_TIMEOUT - 10
    out = deployer.ssh(f"timeout -k 5 {limit} nice -n 10 python3 -I -", agent.remote_script(request),
                       timeout=settings.TRAFFIC_SSH_TIMEOUT)  # fmt: skip
    try:
        return json.loads(out)
    except ValueError as exc:
        raise CollectFailed(f"the agent did not answer JSON: {out[:300]!r}") from exc


def collect_server(server) -> dict:
    """-> {"sites", "read", "errors", "raced", "skipped", "backlog", "status"}, or {"skipped": "busy"} while
    another collection holds the server."""
    if not cache.add(LOCK.format(server.pk), 1, timeout=settings.TRAFFIC_SSH_TIMEOUT * 3):
        return {"skipped": "busy"}
    state, _ = TrafficServerState.objects.get_or_create(server=server)
    started = time.monotonic()
    state.attempted_at = timezone.now()
    try:
        sites = collectable_sites(server)
        states = {c.site_id: c for c in TrafficSite.objects.filter(site__in=sites)}
        sent = {s.pk: store.cursor_of(states.get(s.pk)) for s in sites}
        deployer = get_deployer(server)
        reply = run_agent(deployer, request_for(server, sites, sent, deployer)) if sites else {"sites": {}}
        result = store.apply(sites, sent, reply)
        missed = len(result["errors"]) + len(result["skipped"]) + (len(sites) - len(reply.get("sites") or {}))
        state.status = S.OK if not missed else S.PARTIAL
        state.sites, state.failed_sites, state.backlog = len(sites), missed, result["backlog"]
        state.logs_bytes = reply.get("disk")
        state.error = "; ".join(f"{d}: {e}" for d, e in list(result["errors"].items())[:3])[:1000]
        if result["skipped"]:
            state.error = (state.error + "; " if state.error else "") + f"{len(result['skipped'])} sites out of time"
        if state.status == S.OK:
            state.collected_at = timezone.now()
        return {**result, "sites": len(sites), "status": state.status}
    except Exception as exc:
        state.status, state.error = S.FAILED, f"{type(exc).__name__}: {exc}"[-1000:]
        log.warning("traffic: %s: %s", server, state.error)
        raise
    finally:
        state.duration_ms = int((time.monotonic() - started) * 1000)
        state.save()
        cache.delete(LOCK.format(server.pk))
