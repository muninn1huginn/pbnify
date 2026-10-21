"""What a site would answer a client, from its effective policy and without sending a request anywhere.

The same decision Caddy makes from the rendered config (AccessPolicy.decide), so it shows what an apply would
do before it is done: per client address (each test source, and an address outside all of them) and per
User-Agent (the sample of every rule in force, a browser, a search engine), the action, status and page.
"""

from django.conf import settings

from .models import NetworkSource
from .policy import AccessPolicy
from .signatures import BROWSER_SAMPLES, SEARCH_ENGINE_SAMPLES
from .sources import contains, sample_ip

OUTSIDE = "outside the test sources"
MAX_CASES = 500


def default_user_agents(policy: AccessPolicy) -> list[dict]:
    seen, out = set(), []
    for p in (policy, policy.scoped):
        for e in p.entries if p else []:
            if e.sample_user_agent and e.sample_user_agent not in seen:
                seen.add(e.sample_user_agent)
                out.append({"label": e.name, "ua": e.sample_user_agent})
    out.append({"label": "a browser", "ua": BROWSER_SAMPLES[0]})
    out.append({"label": "a search engine", "ua": SEARCH_ENGINE_SAMPLES[0]})
    return out


def default_addresses(sources: list[NetworkSource]) -> list[dict]:
    out = [{"label": f"{s.name} ({s.cidr})", "ip": sample_ip(s.cidr), "source": s.pk} for s in sources]
    platform = settings.PLATFORM_PUBLIC_IP
    outside = platform if platform and not contains([s.cidr for s in sources], platform) else None
    out.append({"label": OUTSIDE, "ip": outside, "source": None})
    return out


def simulate(policy: AccessPolicy, user_agents: list[dict], addresses: list[dict]) -> list[dict]:
    rows = []
    for addr in addresses:
        for agent in user_agents:
            d = policy.decide(agent["ua"], addr["ip"])
            rows.append({
                "address": addr["label"], "ip": addr["ip"], "source": addr.get("source"),
                "client": agent["label"], "ua": agent["ua"],
                "action": d.action, "status": d.status or 200, "answered_by": "policy" if d.status else "site",
                "rule": d.entry.name if d.entry else None, "rule_source": d.entry.source if d.entry else None,
                "template": {"id": d.template.template_id, "name": d.template.name, "version": d.template.number}
                if d.template else None,
                "scoped": d.scoped,
            })  # fmt: skip
            if len(rows) >= MAX_CASES:
                return rows
    return rows
