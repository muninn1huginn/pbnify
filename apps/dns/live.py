"""Live DNS check: what the public internet sees for a domain, against what the platform configured.

Queries go over DNS-over-HTTPS (Cloudflare's JSON API by default), so the answer is the public view
rather than a local resolver's cache, and no DNS library is needed. Free and read-only.
"""

import httpx
from django.conf import settings
from django.utils import timezone

from apps.domains.models import Domain, DomainCheck

CHECK_TYPE = "dns_live"
TYPES = {"A": 1, "NS": 2}
STATUS = {0: "ok", 2: "server failure", 3: "domain does not exist"}
TRANSPORT_OVERRIDE = None  # tests


def _norm(names) -> list[str]:
    return sorted({n.lower().rstrip(".") for n in names if n})


def _query(client: httpx.Client, name: str, rtype: str) -> tuple[int, list[str]]:
    resp = client.get(settings.DNS_CHECK_DOH_URL, params={"name": name, "type": rtype})
    resp.raise_for_status()
    data = resp.json()
    answers = [a["data"] for a in data.get("Answer", []) if a.get("type") == TYPES[rtype]]
    return data.get("Status", 2), answers


def check_domain(domain: Domain, server_ip: str | None) -> dict:
    """Run the check, store it as a DomainCheck and return the result."""
    result = {"checked_at": timezone.now().isoformat(), "problems": []}
    problems = result["problems"]
    kw = {"transport": TRANSPORT_OVERRIDE} if TRANSPORT_OVERRIDE is not None else {}
    try:
        with httpx.Client(timeout=10, headers={"accept": "application/dns-json"}, **kw) as client:
            status, ns = _query(client, domain.name, "NS")
            expected = _norm(domain.nameservers or [])
            actual = _norm(ns)
            result["nameservers"] = {
                "expected": expected,
                "actual": actual,
                "ok": bool(expected) and actual == expected,
            }
            if status != 0:
                problems.append(f"{domain.name}: {STATUS.get(status, f'DNS status {status}')}")
            elif not expected:
                problems.append("No nameservers configured on the platform yet")
            elif actual != expected:
                problems.append(
                    f"Nameservers at the registrar are {', '.join(actual) or 'none'}, expected {', '.join(expected)}"
                )
            result["a"] = []
            for name in (domain.name, f"www.{domain.name}"):
                _, ips = _query(client, name, "A")
                ok = bool(server_ip) and ips == [server_ip]
                result["a"].append({"name": name, "expected": server_ip, "actual": ips, "ok": ok})
                if server_ip and not ok:
                    problems.append(f"{name} points to {', '.join(ips) or 'nothing'}, expected {server_ip}")
    except (httpx.HTTPError, ValueError) as exc:
        problems.append(f"DNS lookup failed: {type(exc).__name__}: {exc}"[:300])
    result["ok"] = not problems
    DomainCheck.objects.create(domain=domain, check_type=CHECK_TYPE, result=result)
    return result


def last_check(domain: Domain) -> dict | None:
    row = domain.checks.filter(check_type=CHECK_TYPE).first()  # ordered newest first
    return row.result if row else None
