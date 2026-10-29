"""Checking a site's answers against its policy over the network: the status, and the page byte for byte, on the
home page and, for a blocking answer, on a page deeper in.

The expected answer is the policy's own decision (AccessPolicy.decide) for the probe's User-Agent from the
platform's address (platform_ip). In a controlled experiment the platform is usually outside the test
sources, so the probe must get the ordinary answer: that checks the scope leaks to nobody. Add the platform's
address as a source to check the experiment's pages themselves.
"""

import hashlib
import secrets
import time

import httpx
from django.conf import settings

from .models import Action
from .policy import AccessPolicy


def platform_ip() -> str | None:
    """The address the probes leave from: PLATFORM_PUBLIC_IP's first, else the one detected (apps.traffic.ranges)."""
    from apps.traffic.ranges import own

    listed = [a.strip() for a in settings.PLATFORM_PUBLIC_IP.split(",") if a.strip()]
    return (listed or own() or [None])[0]


def probe(domain: str, user_agent: str, path: str = "/") -> dict:
    started = time.monotonic()
    try:
        resp = httpx.get(f"https://{domain}{path}", headers={"User-Agent": user_agent}, follow_redirects=True,
                         timeout=settings.HEALTHCHECK_TIMEOUT)  # fmt: skip
    except httpx.HTTPError as exc:
        return {"error": str(exc)[:300]}
    return {"status": resp.status_code, "body_sha256": hashlib.sha256(resp.content).hexdigest(),
            "content_type": resp.headers.get("content-type", ""),
            "ms": int((time.monotonic() - started) * 1000)}  # fmt: skip


def check(domain: str, policy: AccessPolicy, user_agent: str, name: str = "") -> dict:
    """{ua, expected, got, template, template_ok, ok, ms, error?} for one probe."""
    decision = policy.decide(user_agent, platform_ip())
    expected = decision.status or 200
    page = decision.template
    result = {"name": name, "ua": user_agent, "expected": expected, "scoped": decision.scoped,
              "template": f"{page.name} v{page.number}" if page else None}  # fmt: skip
    got = probe(domain, user_agent)
    if "error" in got:
        return {**result, "ok": False, "template_ok": None, "error": got["error"]}
    template_ok = got["body_sha256"] == decision.template.body_sha256 if decision.template else None
    ok = got["status"] == expected and template_ok is not False
    result |= {"got": got["status"], "ms": got["ms"], "template_ok": template_ok, "ok": ok}
    if ok and expected != 200:
        # The rule answers for the whole site, not only its home page: a page deeper in (one that does not exist,
        # so a rule missing there shows as a 404) must get the same answer
        path = f"/{secrets.token_hex(4)}/{secrets.token_hex(3)}/"
        deep = probe(domain, user_agent, path)
        deep_template = deep.get("body_sha256") == decision.template.body_sha256 if decision.template else True
        if deep.get("status") != expected or not deep_template:
            result |= {"ok": False, "path": path, "got": deep.get("status"), "template_ok": deep_template,
                       "error": deep.get("error")}  # fmt: skip
    return result


def probes_for(policy: AccessPolicy) -> list[tuple[str, str]]:
    """(name, sample User-Agent) of every rule that answers on this site, in either of its policies, once each.
    A rate limiter lets the first requests through, so its rules are not probed."""
    seen, out = set(), []
    for p in (policy, policy.scoped):
        for e in p.entries if p else []:
            if e.action in (Action.ALLOW, Action.LOG) or not e.sample_user_agent or e.sample_user_agent in seen:
                continue
            if e.action == Action.THROTTLE and settings.CRAWLER_RATE_LIMIT_PLUGIN:
                continue
            seen.add(e.sample_user_agent)
            out.append((e.name, e.sample_user_agent))
    return out


def describe(c: dict) -> str:
    where = f" on {c['path']}" if c.get("path") else ""
    if c.get("error"):
        return f"{c['name']}{where}: {c['error']}"
    if c["got"] != c["expected"]:
        return f"{c['name']}{where}: expected {c['expected']}, got {c['got']}"
    return f"{c['name']}{where}: {c['got']} without the page of {c['template']}"
