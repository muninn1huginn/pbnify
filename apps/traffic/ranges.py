"""The address ranges Google and Bing publish for their crawlers: a request from one of them is "verified" Googlebot
or Bingbot (the agent checks the address, on the node). A User-Agent alone is anyone's word, so no alert stands
on it. Refreshed daily; a failed refresh keeps the last good list."""

import ipaddress
import logging

import httpx
from django.utils import timezone

from .models import BotRanges

log = logging.getLogger(__name__)
SOURCES = {
    "googlebot": "https://developers.google.com/static/search/apis/ipranges/googlebot.json",
    "bingbot": "https://www.bing.com/toolbox/bingbot.json",
}
MIN_PREFIXES = 5  # fewer than this is a broken answer, not a list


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
    return out


def current() -> dict[str, list[str]]:
    """What the agent checks against: the bots whose list is known."""
    return {r.name: r.cidrs for r in BotRanges.objects.exclude(cidrs=[])}


def known(name: str) -> bool:
    return BotRanges.objects.filter(name=name).exclude(cidrs=[]).exists()
