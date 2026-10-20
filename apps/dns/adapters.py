"""DNS adapters with a common, idempotent interface (ensure_* = create or no-op)."""

from dataclasses import dataclass

from apps.core import http


class DnsError(http.ProviderError):
    pass


@dataclass
class Zone:
    zone_id: str
    nameservers: list[str]
    status: str = "active"  # Cloudflare: "pending" until the registrar points the domain at its NS


class DnsAdapter:
    def __init__(self, provider):
        self.provider = provider
        self.credentials = provider.credentials or {}

    def verify(self) -> dict:
        raise NotImplementedError

    def ensure_zone(self, domain: str) -> Zone:
        raise NotImplementedError

    def upsert_record(self, zone_id: str, rtype: str, name: str, content: str, ttl: int = 300) -> str:
        """Create or update a record, return provider record id."""
        raise NotImplementedError

    def list_records(self, zone_id: str) -> list[dict]:
        raise NotImplementedError


class FakeDns(DnsAdapter):
    zones: dict[str, dict] = {}

    def verify(self):
        return {"account": "fake", "zones": len(self.zones)}

    def ensure_zone(self, domain):
        self.zones.setdefault(domain, {"records": {}})
        return Zone(zone_id=f"fake-{domain}", nameservers=["ns1.fake-dns.test", "ns2.fake-dns.test"])

    def upsert_record(self, zone_id, rtype, name, content, ttl=300):
        domain = zone_id.removeprefix("fake-")
        self.zones.setdefault(domain, {"records": {}})["records"][(rtype, name)] = content
        return f"{rtype}:{name}"

    def list_records(self, zone_id):
        domain = zone_id.removeprefix("fake-")
        return [
            {"type": t, "name": n, "content": c} for (t, n), c in self.zones.get(domain, {}).get("records", {}).items()
        ]


class CloudflareDns(DnsAdapter):
    """credentials: {"api_token": "...", "account_id": "..."}"""

    BASE = "https://api.cloudflare.com/client/v4"

    def _req(self, method, path, **kw):
        resp = http.request(
            "dns", method, f"{self.BASE}{path}",
            headers={"Authorization": f"Bearer {self.credentials['api_token']}"}, **kw,
        )  # fmt: skip
        try:
            data = resp.json()
        except ValueError as exc:
            raise DnsError(f"Cloudflare {method} {path}: HTTP {resp.status_code}") from exc
        if not data.get("success"):
            raise DnsError(f"Cloudflare {method} {path}: {data.get('errors')}")
        return data["result"]

    def verify(self):
        account_id = self.credentials["account_id"]
        # User tokens verify at /user/tokens/verify; account-owned tokens (cfat_...) only under the account.
        try:
            token = self._req("GET", "/user/tokens/verify")
        except DnsError:
            token = self._req("GET", f"/accounts/{account_id}/tokens/verify")
        zones = self._req("GET", "/zones", params={"account.id": account_id, "per_page": 50})
        result = {"token_status": token.get("status"), "zones": len(zones)}
        try:  # the account name needs Account Settings: Read, which the platform does not otherwise use
            result["account"] = self._req("GET", f"/accounts/{account_id}").get("name")
        except DnsError:
            result["account"] = account_id
        return result

    def ensure_zone(self, domain):
        found = self._req("GET", "/zones", params={"name": domain})
        zone = (
            found[0]
            if found
            else self._req(
                "POST",
                "/zones",
                json={"name": domain, "account": {"id": self.credentials["account_id"]}, "type": "full"},
            )
        )
        return Zone(zone_id=zone["id"], nameservers=zone.get("name_servers", []), status=zone.get("status", ""))

    def upsert_record(self, zone_id, rtype, name, content, ttl=300):
        existing = self._req("GET", f"/zones/{zone_id}/dns_records", params={"type": rtype, "name": name})
        body = {"type": rtype, "name": name, "content": content, "ttl": ttl, "proxied": False}
        if existing:
            rec = existing[0]
            if rec["content"] == content and rec.get("ttl") == ttl:
                return rec["id"]
            return self._req("PUT", f"/zones/{zone_id}/dns_records/{rec['id']}", json=body)["id"]
        return self._req("POST", f"/zones/{zone_id}/dns_records", json=body)["id"]

    def list_records(self, zone_id):
        return self._req("GET", f"/zones/{zone_id}/dns_records", params={"per_page": 500})


ADAPTERS = {"fake": FakeDns, "cloudflare": CloudflareDns}


def get_dns_adapter(provider) -> DnsAdapter:
    try:
        return ADAPTERS[provider.api_type](provider)
    except KeyError as exc:
        raise DnsError(f"DNS adapter '{provider.api_type}' is not implemented yet") from exc
