"""Addresses Traffic needs to tell clients apart, refreshed daily (a failed refresh keeps the last good list):
- the ranges Google and Bing publish for their crawlers: a request from one of them is "verified" Googlebot or
  Bingbot (the agent checks the address, on the node). A User-Agent alone is anyone's word, so no alert stands on it;
- the platform's own outbound address (PLATFORM_PUBLIC_IP, else as the world sees it): its health checks and
  verification probes visit the sites as a browser and as Googlebot, and are no one's traffic."""

import ipaddress
import logging

import httpx
from django.utils import timezone

from .models import BotRanges

log = logging.getLogger(__name__)
SOURCES = {
    "googlebot": "https://developers.google.com/static/crawling/ipranges/common-crawlers.json",
    "bingbot": "https://www.bing.com/toolbox/bingbot.json",
}
MIN_PREFIXES = 5  # fewer than this is a broken answer, not a list
PLATFORM = "platform"  # the BotRanges row of the platform's own detected address


def parse(data: dict) -> list[str]:
    """The prefixes of a published list ({"prefixes": [{"ipv4Prefix": …} | {"ipv6Prefix": …}]}), checked."""
    out = []
    for p in data.get("prefixes") or []:
        cidr = p.get("ipv4Prefix") or p.get("ipv6Prefix")
        if cidr:
            out.append(str(ipaddress.ip_network(cidr, strict=False)))
    if len(out) < MIN_PREFIXES:
        raise ValueError(f"only {len(out)} prefixes")
    return sorted(set(out))


def refresh(client: httpx.Client | None = None) -> dict[str, int | str]:
    client = client or httpx.Client(timeout=20, follow_redirects=True)
    out: dict[str, int | str] = {}
    for name, url in SOURCES.items():
        row, _ = BotRanges.objects.get_or_create(name=name)
        try:
            resp = client.get(url)
            resp.raise_for_status()
            row.cidrs, row.fetched_at, row.error = parse(resp.json()), timezone.now(), ""
            out[name] = len(row.cidrs)
        except Exception as exc:  # noqa: BLE001 - the last good list stays; the error is shown with it
            row.error = f"{type(exc).__name__}: {exc}"[:500]
            out[name] = row.error
            log.warning("traffic: %s ranges: %s", name, row.error)
        row.save()
    out[PLATFORM] = _detect_own(client)
    return out


def _detect_own(client: httpx.Client) -> str:
    """The address the platform's requests leave from (as Cloudflare sees it: apps.infra.egress.TRACE_URL)."""
    from apps.infra.egress import TRACE_URL

    row, _ = BotRanges.objects.get_or_create(name=PLATFORM)
    try:
        trace = client.get(TRACE_URL).text
        ip = str(ipaddress.ip_address(next(line[3:] for line in trace.splitlines() if line.startswith("ip="))))
        row.cidrs, row.fetched_at, row.error = [ip], timezone.now(), ""
    except Exception as exc:  # noqa: BLE001 - the last known address stays
        row.error = f"{type(exc).__name__}: {exc}"[:500]
    row.save()
    return row.error or row.cidrs[0]


def own() -> list[str]:
    """The platform's own addresses: PLATFORM_PUBLIC_IP (comma-separated) if set, and the one detected."""
    from django.conf import settings

    listed = [a.strip() for a in settings.PLATFORM_PUBLIC_IP.split(",") if a.strip()]
    detected = BotRanges.objects.filter(name=PLATFORM).values_list("cidrs", flat=True).first() or []
    return sorted(set(listed) | set(detected))


def current() -> dict[str, list[str]]:
    """What the agent checks against: the bots whose list is known."""
    return {r.name: r.cidrs for r in BotRanges.objects.exclude(cidrs=[]).exclude(name=PLATFORM)}


def known(name: str) -> bool:
    return BotRanges.objects.filter(name=name).exclude(cidrs=[]).exists()
