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

    def delete_zone(self, zone_id: str) -> None:
        """Remove the zone and its records; an already missing zone is fine."""
        raise NotImplementedError

    def harden_zone(self, zone_id: str) -> dict:
        """Zone-wide visitor settings (e.g. HTTP -> HTTPS); providers without such settings do nothing."""
        return {}

    def upsert_record(
        self, zone_id: str, rtype: str, name: str, content: str, ttl: int = 300, proxied: bool = False
    ) -> str:
        """Create or update a record, return provider record id."""
        raise NotImplementedError

    def clear_address_records(self, zone_id: str, name: str, keep: set[str]) -> None:
        """Remove A/AAAA/CNAME records at `name` whose type is not in `keep` (a name has a CNAME or addresses)."""
        raise NotImplementedError

    def list_records(self, zone_id: str) -> list[dict]:
        raise NotImplementedError

    # Cloudflare Tunnel (remotely managed): only providers that have it implement these.
    def ensure_tunnel(self, name: str, tunnel_id: str = "") -> dict:
        """{"id": ..., "token": ...} of the server's tunnel: the known one (renamed to `name` if needed), else the
        one with this name, else a new one."""
        raise NotImplementedError

    def set_tunnel_ingress(self, tunnel_id: str, hostnames: list[str], service: str) -> None:
        raise NotImplementedError

    def delete_tunnel(self, tunnel_id: str) -> None:
        """Remove the tunnel (dropping any connector still attached); an already missing one is fine."""
        raise NotImplementedError


ADDRESS_TYPES = ("A", "AAAA", "CNAME")


class FakeDns(DnsAdapter):
    zones: dict[str, dict] = {}

    def verify(self):
        return {"account": "fake", "zones": len(self.zones)}

    def ensure_zone(self, domain):
        self.zones.setdefault(domain, {"records": {}})
        return Zone(zone_id=f"fake-{domain}", nameservers=["ns1.fake-dns.test", "ns2.fake-dns.test"])

    tunnels: dict[str, dict] = {}

    def delete_zone(self, zone_id):
        self.zones.pop(zone_id.removeprefix("fake-"), None)

    def upsert_record(self, zone_id, rtype, name, content, ttl=300, proxied=False):
        domain = zone_id.removeprefix("fake-")
        self.zones.setdefault(domain, {"records": {}})["records"][(rtype, name)] = content
        return f"{rtype}:{name}"

    def clear_address_records(self, zone_id, name, keep):
        records = self.zones.get(zone_id.removeprefix("fake-"), {}).get("records", {})
        for key in [k for k in records if k[1] == name and k[0] in ADDRESS_TYPES and k[0] not in keep]:
            del records[key]

    def ensure_tunnel(self, name, tunnel_id=""):
        old = next((n for n, t in self.tunnels.items() if tunnel_id and t["id"] == tunnel_id), None)
        if old and old != name:
            self.tunnels[name] = self.tunnels.pop(old)
        tunnel = self.tunnels.setdefault(name, {"id": f"tun-{len(self.tunnels) + 1}", "ingress": []})
        return {"id": tunnel["id"], "token": f"fake-token-{tunnel['id']}"}

    def delete_tunnel(self, tunnel_id):
        for name in [n for n, t in self.tunnels.items() if t["id"] == tunnel_id]:
            del self.tunnels[name]

    def set_tunnel_ingress(self, tunnel_id, hostnames, service):
        for tunnel in self.tunnels.values():
            if tunnel["id"] == tunnel_id:
                tunnel["ingress"] = [{"hostname": h, "service": service} for h in hostnames]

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
            "dns", method, f"{self.BASE}{path}", account=self.provider.pk,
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
        # Read probes for what launches need. Edit cannot be probed without changing something, and
        # creating zones cannot be probed at all, so this catches a missing permission, not a read-only one.
        probes = {"Cloudflare Tunnel": (self._tunnels(), {"per_page": 1})}
        if zones:
            probes["DNS"] = (f"/zones/{zones[0]['id']}/dns_records", {"per_page": 1})
            probes["Zone Settings"] = (f"/zones/{zones[0]['id']}/settings/always_use_https", {})
        missing = []
        for name, (path, params) in probes.items():
            try:
                self._req("GET", path, params=params)
            except DnsError:
                missing.append(name)
        if missing:
            result["missing_permissions"] = ", ".join(missing)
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

    def delete_zone(self, zone_id):
        try:
            self._req("DELETE", f"/zones/{zone_id}")
        except DnsError as exc:
            if "1001" not in str(exc) and "not found" not in str(exc).lower() and "7003" not in str(exc):
                raise

    def harden_zone(self, zone_id):
        current = self._req("GET", f"/zones/{zone_id}/settings/always_use_https")
        if current.get("value") != "on":
            self._req("PATCH", f"/zones/{zone_id}/settings/always_use_https", json={"value": "on"})
        return {"always_use_https": "on"}

    def upsert_record(self, zone_id, rtype, name, content, ttl=300, proxied=False):
        existing = self._req("GET", f"/zones/{zone_id}/dns_records", params={"type": rtype, "name": name})
        ttl = 1 if proxied else ttl  # proxied records always use "automatic" TTL
        body = {"type": rtype, "name": name, "content": content, "ttl": ttl, "proxied": proxied}
        if existing:
            rec = existing[0]
            if rec["content"] == content and rec.get("ttl") == ttl and bool(rec.get("proxied")) == proxied:
                return rec["id"]
            return self._req("PUT", f"/zones/{zone_id}/dns_records/{rec['id']}", json=body)["id"]
        return self._req("POST", f"/zones/{zone_id}/dns_records", json=body)["id"]

    def list_records(self, zone_id):
        return self._req("GET", f"/zones/{zone_id}/dns_records", params={"per_page": 500})

    def clear_address_records(self, zone_id, name, keep):
        for rec in self._req("GET", f"/zones/{zone_id}/dns_records", params={"name": name}):
            if rec["type"] in ADDRESS_TYPES and rec["type"] not in keep:
                self._req("DELETE", f"/zones/{zone_id}/dns_records/{rec['id']}")

    # --- Cloudflare Tunnel (needs Account > Cloudflare Tunnel > Edit on the token) ---------------
    def _tunnels(self) -> str:
        return f"/accounts/{self.credentials['account_id']}/cfd_tunnel"

    def ensure_tunnel(self, name, tunnel_id=""):
        if tunnel_id:
            try:
                known = self._req("GET", f"{self._tunnels()}/{tunnel_id}")
            except DnsError:
                known = None
            if known and not known.get("deleted_at"):
                if known.get("name") != name:  # e.g. after the service rename: same tunnel, new name
                    self._req("PATCH", f"{self._tunnels()}/{tunnel_id}", json={"name": name})
                return {"id": tunnel_id, "token": self._req("GET", f"{self._tunnels()}/{tunnel_id}/token")}
        found = self._req("GET", self._tunnels(), params={"name": name, "is_deleted": "false"})
        if found:
            tunnel_id = found[0]["id"]
            return {"id": tunnel_id, "token": self._req("GET", f"{self._tunnels()}/{tunnel_id}/token")}
        created = self._req("POST", self._tunnels(), json={"name": name, "config_src": "cloudflare"})
        token = created.get("token") or self._req("GET", f"{self._tunnels()}/{created['id']}/token")
        return {"id": created["id"], "token": token}

    def delete_tunnel(self, tunnel_id):
        try:
            self._req("DELETE", f"{self._tunnels()}/{tunnel_id}/connections")
            self._req("DELETE", f"{self._tunnels()}/{tunnel_id}")
        except DnsError as exc:
            if "not found" not in str(exc).lower() and "1003" not in str(exc):
                raise

    def set_tunnel_ingress(self, tunnel_id, hostnames, service):
        rules = [{"hostname": h, "service": service} for h in hostnames] + [{"service": "http_status:404"}]
        self._req("PUT", f"{self._tunnels()}/{tunnel_id}/configurations", json={"config": {"ingress": rules}})


ADAPTERS = {"fake": FakeDns, "cloudflare": CloudflareDns}


def get_dns_adapter(provider) -> DnsAdapter:
    try:
        return ADAPTERS[provider.api_type](provider)
    except KeyError as exc:
        raise DnsError(f"DNS adapter '{provider.api_type}' is not implemented yet") from exc
