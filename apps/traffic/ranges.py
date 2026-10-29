"""Published IP lists and the platform's own address, refreshed daily (a failed refresh keeps the last good list):
- lists in the form Google, Bing, OpenAI, Apple and others publish their crawlers' addresses in, from their URLs:
  the ones shipped (BUILTIN) and any an admin adds. A request from a bot's own list (by the list's name, the bot's)
  is "verified" (the agent checks the address, on the node): a User-Agent alone is anyone's word, so no alert
  stands on it. Crawler Access can open a site to chosen lists alone (apps.crawlers AccessGate);
- the platform's own outbound address (PLATFORM_PUBLIC_IP, else as the world sees it): its health checks and
  verification probes visit the sites as a browser and as Googlebot, and are no one's traffic."""

import ipaddress
import logging
import re

import httpx
from django.utils import timezone

from .models import BotRanges

log = logging.getLogger(__name__)
GOOGLE = "https://developers.google.com/static/crawling/ipranges/"
# name (the bot's, where the list is one bot's: Traffic verifies it by that name) -> (label, URL)
BUILTIN = {
    "googlebot": ("Google: common crawlers (Googlebot)", GOOGLE + "common-crawlers.json"),
    "google-special-crawlers": ("Google: special crawlers (AdsBot, …)", GOOGLE + "special-crawlers.json"),
    "google-user-triggered-fetchers": ("Google: user-triggered fetchers", GOOGLE + "user-triggered-fetchers.json"),
    "google-user-triggered-fetchers-google": ("Google: user-triggered fetchers (Google's own)",
                                              GOOGLE + "user-triggered-fetchers-google.json"),
    "google-user-triggered-agents": ("Google: user-triggered agents", GOOGLE + "user-triggered-agents.json"),
    "bingbot": ("Bing: Bingbot", "https://www.bing.com/toolbox/bingbot.json"),
    "applebot": ("Apple: Applebot", "https://search.developer.apple.com/applebot.json"),
    "duckduckbot": ("DuckDuckGo: DuckDuckBot", "https://duckduckgo.com/duckduckbot.json"),
    "gptbot": ("OpenAI: GPTBot", "https://openai.com/gptbot.json"),
    "oai-searchbot": ("OpenAI: OAI-SearchBot", "https://openai.com/searchbot.json"),
    "chatgpt-user": ("OpenAI: ChatGPT-User", "https://openai.com/chatgpt-user.json"),
    "perplexitybot": ("Perplexity: PerplexityBot", "https://www.perplexity.com/perplexitybot.json"),
    "perplexity-user": ("Perplexity: Perplexity-User", "https://www.perplexity.com/perplexity-user.json"),
}  # fmt: skip
VERIFIED = ("googlebot", "bingbot")  # the bots whose verified visits the Traffic page tells about
# More lists in the same form, offered when one adds a list (not read until added): name -> (label, URL, note).
# Not Google Cloud's (cloud.json): those are anyone's servers there, not Google's crawlers.
CATALOGUE = {
    "ccbot": ("Common Crawl: CCBot", "https://index.commoncrawl.org/ccbot.json", ""),
    "mistralai-user": ("Mistral: MistralAI-User", "https://mistral.ai/mistralai-user-ips.json", ""),
    "ahrefsbot": ("Ahrefs: AhrefsBot", "https://api.ahrefs.com/v3/public/crawler-ip-ranges", ""),
    "google-all": ("Google: all its services", "https://www.gstatic.com/ipranges/goog.json",
                   "Every Google service's addresses, wider than its crawlers"),
}  # fmt: skip
MIN_PREFIXES = 1  # an empty answer is a broken one, not a list
PLATFORM = "platform"  # the BotRanges row of the platform's own detected address
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,39}$")


class InvalidList(ValueError):
    pass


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


def ensure_builtin() -> None:
    """The shipped lists as rows (their label and URL as shipped); fetched by the next refresh."""
    have = {r.name: r for r in BotRanges.objects.filter(name__in=BUILTIN)}
    for name, (label, url) in BUILTIN.items():
        row = have.get(name)
        if row is None:
            BotRanges.objects.create(name=name, label=label, url=url, builtin=True)
        elif (row.label, row.url, row.builtin) != (label, url, True):
            row.label, row.url, row.builtin = label, url, True
            row.save(update_fields=["label", "url", "builtin", "updated_at"])


def validate_new(name: str, url: str) -> None:
    if not NAME_RE.match(name or "") or name == PLATFORM:
        raise InvalidList("Name: 2-40 lowercase letters, digits, dots, dashes or underscores")
    if not (url or "").startswith("https://"):
        raise InvalidList("The list's URL must be https://")
    if BotRanges.objects.filter(name=name).exists():
        raise InvalidList(f"A list named “{name}” exists already")


def fetch(row: BotRanges, client: httpx.Client | None = None) -> int | str:
    """Read one list from its URL: its number of prefixes, or why not (the last good list stays)."""
    client = client or httpx.Client(timeout=20, follow_redirects=True)
    try:
        resp = client.get(row.url)
        resp.raise_for_status()
        row.cidrs, row.fetched_at, row.error = parse(resp.json()), timezone.now(), ""
        out: int | str = len(row.cidrs)
    except Exception as exc:  # noqa: BLE001 - the last good list stays; the error is shown with it
        row.error = f"{type(exc).__name__}: {exc}"[:500]
        out = row.error
        log.warning("traffic: %s ranges: %s", row.name, row.error)
    row.save()
    return out


def refresh(client: httpx.Client | None = None) -> dict[str, int | str]:
    client = client or httpx.Client(timeout=20, follow_redirects=True)
    ensure_builtin()
    out = {row.name: fetch(row, client) for row in BotRanges.objects.exclude(url="").order_by("name")}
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


def listed() -> list[str]:
    """PLATFORM_PUBLIC_IP's addresses (comma-separated), in its order."""
    from django.conf import settings

    return [a.strip() for a in settings.PLATFORM_PUBLIC_IP.split(",") if a.strip()]


def own() -> list[str]:
    """The platform's own addresses: PLATFORM_PUBLIC_IP's, and the one detected."""
    detected = BotRanges.objects.filter(name=PLATFORM).values_list("cidrs", flat=True).first() or []
    return sorted(set(listed()) | set(detected))


def current() -> dict[str, list[str]]:
    """What the agent checks against: the bots whose list is known."""
    return {r.name: r.cidrs for r in BotRanges.objects.exclude(cidrs=[]).exclude(name=PLATFORM)}


def known(name: str) -> bool:
    return BotRanges.objects.filter(name=name).exclude(cidrs=[]).exists()
