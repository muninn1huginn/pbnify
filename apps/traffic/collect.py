"""One server's collection: its sites' cursors out, the agent run there (one SSH), the reply stored.

Run on the "traffic" worker, which holds the deploy key (docs/TRAFFIC.md). A server is collected by one
collection at a time (a lock in the cache); store.apply also refuses a site whose cursor moved meanwhile.
"""

import hashlib
import hmac
import json
import logging
import time

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

from apps.deploy.deployers import LocalDeployer, get_deployer
from apps.sites.models import Site

from . import agent, store
from .models import TrafficCursor, TrafficServerState

log = logging.getLogger(__name__)
LOCK = "traffic:server:{}"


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
    """Its deployed sites (a release on the server: Caddy serves them and writes their log)."""
    return list(Site.objects.filter(server=server).exclude(current_release="").select_related("domain"))


def run_agent(deployer, request: dict) -> dict:
    if isinstance(deployer, LocalDeployer):
        return agent.run(request)
    out = deployer.ssh("python3 -I -", agent.remote_script(request), timeout=settings.TRAFFIC_SSH_TIMEOUT)
    try:
        return json.loads(out)
    except ValueError as exc:
        raise CollectFailed(f"the agent did not answer JSON: {out[:300]!r}") from exc


def collect_server(server) -> dict:
    """-> {"sites", "read", "errors", "raced"}, or {"skipped": "busy"} while another collection holds the server."""
    if not cache.add(LOCK.format(server.pk), 1, timeout=settings.TRAFFIC_SSH_TIMEOUT * 3):
        return {"skipped": "busy"}
    state, _ = TrafficServerState.objects.get_or_create(server=server)
    started = time.monotonic()
    state.attempted_at = timezone.now()
    try:
        sites = collectable_sites(server)
        cursors = {c.site_id: c for c in TrafficCursor.objects.filter(site__in=sites)}
        sent = {s.pk: store.cursor_of(cursors.get(s.pk)) for s in sites}
        deployer = get_deployer(server)
        request = {
            "sites": {s.domain.name: {"log": str(deployer.access_log_path(s.domain.name)), "cursor": sent[s.pk]}
                      for s in sites},
            "bots": bot_patterns(), "salt": salt(), "top": settings.TRAFFIC_TOP_SENT,
            "budget": settings.TRAFFIC_READ_BUDGET,
        }  # fmt: skip
        result = store.apply(sites, sent, run_agent(deployer, request)) if sites else {"read": 0, "errors": {}}
        result["sites"] = len(sites)
        state.collected_at, state.error, state.sites = timezone.now(), "", len(sites)
        if result["errors"] and len(result["errors"]) == len(sites):  # every log refused: say why once
            state.error = next(iter(result["errors"].values()))
        return result
    except Exception as exc:
        state.error = f"{type(exc).__name__}: {exc}"[-1000:]
        log.warning("traffic: %s: %s", server, state.error)
        raise
    finally:
        state.duration_ms = int((time.monotonic() - started) * 1000)
        state.save()
        cache.delete(LOCK.format(server.pk))
