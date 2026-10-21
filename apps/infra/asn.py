"""Which network (ASN) an IP belongs to, from Team Cymru's IP-to-ASN DNS service over DNS-over-HTTPS.

Free, no account, one TXT lookup: 4.3.2.1.origin.asn.cymru.com -> "13335 | 1.2.3.0/24 | US | arin | ...".
"""

import ipaddress

import httpx
from django.conf import settings


def asn_for(ip: str | None, timeout: float = 10) -> str:
    """'AS13335', or '' for private/unknown addresses and lookup failures (it is a hint, never a blocker)."""
    try:
        addr = ipaddress.ip_address(ip or "")
    except ValueError:
        return ""
    if not addr.is_global or addr.version != 4:
        return ""
    name = ".".join(reversed(str(addr).split("."))) + ".origin.asn.cymru.com"
    try:
        resp = httpx.get(settings.DNS_CHECK_DOH_URL, params={"name": name, "type": "TXT"},
                         headers={"accept": "application/dns-json"}, timeout=timeout)  # fmt: skip
        answers = resp.json().get("Answer", [])
    except (httpx.HTTPError, ValueError):
        return ""
    for a in answers:
        first = a.get("data", "").strip('"').split("|")[0].strip().split()
        if first and first[0].isdigit():
            return f"AS{first[0]}"
    return ""


def fill_asn(server) -> str:
    if server.ipv4 and not server.asn:
        server.asn = asn_for(server.ipv4)
        if server.asn:
            server.save(update_fields=["asn", "updated_at"])
    return server.asn
