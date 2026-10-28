"""Hosting adapters: cheapest plan, create / inspect / delete VPS, SSH key upload, credential check.

Every real adapter talks through apps.core.http so tests can replay recorded API responses.
"""

import itertools
from dataclasses import dataclass
from decimal import Decimal

from apps.core import http

DEPLOY_KEY_NAME = "pbnify-deploy"  # providers' keys are matched by content, so the old name's entry is reused


class HostingError(http.ProviderError):
    pass


@dataclass
class VpsInfo:
    provider_server_id: str
    ipv4: str | None
    ipv6: str | None
    status: str  # normalised: "running" when the machine is up, anything else while it boots
    region: str = ""


@dataclass
class Plan:
    plan_id: str
    monthly_cost: Decimal
    description: str = ""


def _str(value) -> str | None:
    return None if value is None else str(Decimal(str(value)).quantize(Decimal("0.01")))


class HostingAdapter:
    def __init__(self, provider):
        self.provider = provider
        self.credentials = provider.credentials or {}

    def verify(self) -> dict:
        """Cheap authenticated call proving the credentials work; returns account facts for the UI."""
        raise NotImplementedError

    def cheapest_plan(self, region: str) -> Plan:
        """Cheapest plan with a public IPv4 in the region (sites must be reachable without IPv6)."""
        raise NotImplementedError

    def ensure_ssh_key(self, public_key: str) -> str:
        """Upload the deploy public key once; returns the provider's key id."""
        raise NotImplementedError

    def create_server(self, name: str, *, region: str, plan: str, image: str, ssh_public_key: str) -> VpsInfo:
        raise NotImplementedError

    def get_server(self, provider_server_id: str) -> VpsInfo | None:
        raise NotImplementedError

    def find_by_name(self, name: str) -> VpsInfo | None:
        raise NotImplementedError

    def delete_server(self, provider_server_id: str) -> None:
        raise NotImplementedError

    def billing(self) -> dict:
        """Read-only account money: {"month_to_date", "credit" (prepaid, left), "currency"}; None where unknown."""
        raise NotImplementedError(f"{type(self).__name__} has no billing API")

    def server_monthly_cost(self, provider_server_id: str) -> Decimal | None:
        """What this machine costs a month now (its current plan), or None if the provider does not say."""
        return None


class FakeHosting(HostingAdapter):
    """Pretends to create servers; IPs come from TEST-NET-1 (192.0.2.0/24, RFC 5737)."""

    servers: dict[str, VpsInfo] = {}
    _counter = itertools.count(10)

    def verify(self):
        return {"account": "fake", "servers": len(self.servers)}

    def cheapest_plan(self, region):
        return Plan("fake-small", Decimal("0"), "fake 512 MB")

    def ensure_ssh_key(self, public_key):
        return "fake-key"

    def create_server(self, name, *, region, plan, image, ssh_public_key):
        if name in self.servers:
            return self.servers[name]
        info = VpsInfo(f"fake-{name}", f"192.0.2.{next(self._counter) % 250}", None, "running", region)
        self.servers[name] = info
        return info

    def get_server(self, provider_server_id):
        return next((s for s in self.servers.values() if s.provider_server_id == provider_server_id), None)

    def find_by_name(self, name):
        return self.servers.get(name)

    def delete_server(self, provider_server_id):
        for k, v in list(self.servers.items()):
            if v.provider_server_id == provider_server_id:
                del self.servers[k]

    def billing(self):
        return {"month_to_date": "1.23", "credit": "100.00", "currency": "USD"}


class _BearerApi(HostingAdapter):
    BASE = ""
    NAME = ""

    def _req(self, method, path, **kw) -> dict:
        resp = http.request(
            "hosting", method, f"{self.BASE}{path}", timeout=60, account=self.provider.pk,
            headers={"Authorization": f"Bearer {self.credentials['api_token']}"}, **kw,
        )  # fmt: skip
        if resp.status_code >= 400:
            raise HostingError(f"{self.NAME} {method} {path}: HTTP {resp.status_code} {resp.text[:300]}")
        return resp.json() if resp.content else {}


class VultrHosting(_BearerApi):
    """Vultr API v2. credentials: {"api_token": "..."}"""

    BASE = "https://api.vultr.com/v2"
    NAME = "Vultr"

    def verify(self):
        acc = self._req("GET", "/account")["account"]
        return {
            "account": acc.get("email"),
            "balance": acc.get("balance"),
            "pending_charges": acc.get("pending_charges"),
        }

    def cheapest_plan(self, region):
        plans = self._req("GET", "/plans", params={"type": "vc2", "per_page": 500}).get("plans", [])
        usable = [
            p for p in plans
            if not p["id"].endswith("-v6")  # IPv6-only plans: unreachable for IPv4-only visitors
            and (not region or region in p.get("locations", []))
        ]  # fmt: skip
        if not usable:
            raise HostingError(f"Vultr: no IPv4 plan available in region {region!r}")
        best = min(usable, key=lambda p: (p["monthly_cost"], p["id"]))
        return Plan(best["id"], Decimal(str(best["monthly_cost"])), f"{best['vcpu_count']} vCPU, {best['ram']} MB")

    def ensure_ssh_key(self, public_key):
        for key in self._req("GET", "/ssh-keys", params={"per_page": 500}).get("ssh_keys", []):
            if key["ssh_key"].split()[:2] == public_key.split()[:2]:
                return key["id"]
        return self._req("POST", "/ssh-keys", json={"name": DEPLOY_KEY_NAME, "ssh_key": public_key})["ssh_key"]["id"]

    def _os_id(self, image: str) -> int:
        wanted = (image or "debian-12").lower().replace("-", " ")
        for os in self._req("GET", "/os", params={"per_page": 500}).get("os", []):
            name = os["name"].lower()
            if all(part in name for part in wanted.split()) and "x64" in name:
                return os["id"]
        raise HostingError(f"Vultr: no OS image matching {image!r}")

    @staticmethod
    def _info(i: dict) -> VpsInfo:
        running = i.get("status") == "active" and i.get("power_status") == "running" and i.get("server_status") == "ok"
        ip = i.get("main_ip")
        return VpsInfo(
            str(i["id"]),
            ip if ip and ip != "0.0.0.0" else None,
            i.get("v6_main_ip") or None,
            "running" if running else (i.get("server_status") or i.get("status") or "pending"),
            i.get("region", ""),
        )

    def create_server(self, name, *, region, plan, image, ssh_public_key):
        existing = self.find_by_name(name)
        if existing:
            return existing  # idempotent: a retried step must not create a second machine
        body = {
            "region": region, "plan": plan, "os_id": self._os_id(image), "label": name, "hostname": name,
            "sshkey_id": [self.ensure_ssh_key(ssh_public_key)], "enable_ipv6": True, "tags": ["pbnify"],
        }  # fmt: skip
        return self._info(self._req("POST", "/instances", json=body)["instance"])

    def get_server(self, provider_server_id):
        try:
            return self._info(self._req("GET", f"/instances/{provider_server_id}")["instance"])
        except HostingError:
            return None

    def find_by_name(self, name):
        found = self._req("GET", "/instances", params={"label": name}).get("instances", [])
        found = [i for i in found if i.get("label") == name]
        return self._info(found[0]) if found else None

    def delete_server(self, provider_server_id):
        self._req("DELETE", f"/instances/{provider_server_id}")

    def billing(self):
        acc = self._req("GET", "/account")["account"]
        # Vultr's balance is negative while there is prepaid credit
        balance = acc.get("balance")
        credit = _str(-Decimal(str(balance))) if balance is not None else None
        return {"month_to_date": _str(acc.get("pending_charges")), "credit": credit, "currency": "USD"}

    def server_monthly_cost(self, provider_server_id):
        try:
            plan = self._req("GET", f"/instances/{provider_server_id}")["instance"].get("plan")
        except HostingError:
            return None
        if not plan:
            return None
        plans = self._req("GET", "/plans", params={"per_page": 500}).get("plans", [])
        hit = next((p for p in plans if p["id"] == plan), None)
        return Decimal(str(hit["monthly_cost"])) if hit else None


class DigitalOceanHosting(_BearerApi):
    """DigitalOcean API v2. credentials: {"api_token": "..."}"""

    BASE = "https://api.digitalocean.com/v2"
    NAME = "DigitalOcean"

    def verify(self):
        acc = self._req("GET", "/account")["account"]
        return {"account": acc.get("email"), "status": acc.get("status"), "droplet_limit": acc.get("droplet_limit")}

    def cheapest_plan(self, region):
        sizes = self._req("GET", "/sizes", params={"per_page": 200}).get("sizes", [])
        usable = [s for s in sizes if s.get("available") and (not region or region in s.get("regions", []))]
        if not usable:
            raise HostingError(f"DigitalOcean: no size available in region {region!r}")
        best = min(usable, key=lambda s: (s["price_monthly"], s["slug"]))
        return Plan(best["slug"], Decimal(str(best["price_monthly"])), f"{best['vcpus']} vCPU, {best['memory']} MB")

    def ensure_ssh_key(self, public_key):
        for key in self._req("GET", "/account/keys", params={"per_page": 200}).get("ssh_keys", []):
            if key["public_key"].split()[:2] == public_key.split()[:2]:
                return key["id"]
        return self._req("POST", "/account/keys", json={"name": DEPLOY_KEY_NAME, "public_key": public_key})["ssh_key"][
            "id"
        ]

    @staticmethod
    def _info(d: dict) -> VpsInfo:
        nets = d.get("networks") or {}
        v4 = next((n["ip_address"] for n in nets.get("v4", []) if n.get("type") == "public"), None)
        v6 = next((n["ip_address"] for n in nets.get("v6", []) if n.get("type") == "public"), None)
        status = "running" if d.get("status") == "active" else d.get("status", "new")
        return VpsInfo(str(d["id"]), v4, v6, status, (d.get("region") or {}).get("slug", ""))

    def create_server(self, name, *, region, plan, image, ssh_public_key):
        existing = self.find_by_name(name)
        if existing:
            return existing
        body = {
            "name": name, "region": region, "size": plan, "image": image or "debian-12-x64",
            "ssh_keys": [self.ensure_ssh_key(ssh_public_key)], "ipv6": True, "tags": ["pbnify"],
        }  # fmt: skip
        return self._info(self._req("POST", "/droplets", json=body)["droplet"])

    def get_server(self, provider_server_id):
        try:
            return self._info(self._req("GET", f"/droplets/{provider_server_id}")["droplet"])
        except HostingError:
            return None

    def find_by_name(self, name):
        found = self._req("GET", "/droplets", params={"name": name}).get("droplets", [])
        found = [d for d in found if d.get("name") == name]
        return self._info(found[0]) if found else None

    def delete_server(self, provider_server_id):
        self._req("DELETE", f"/droplets/{provider_server_id}")

    def billing(self):
        b = self._req("GET", "/customers/my/balance")
        # account_balance is what is owed; credit shows as a negative number
        owed = b.get("account_balance")
        credit = _str(-Decimal(str(owed))) if owed is not None else None
        return {"month_to_date": _str(b.get("month_to_date_usage")), "credit": credit, "currency": "USD"}

    def server_monthly_cost(self, provider_server_id):
        try:
            size = self._req("GET", f"/droplets/{provider_server_id}")["droplet"].get("size") or {}
        except HostingError:
            return None
        return Decimal(str(size["price_monthly"])) if size.get("price_monthly") is not None else None


class ManualHosting(HostingAdapter):
    """Servers you already run (a Proxmox LXC, a VPS bought elsewhere): added by hand, prepared over SSH.

    There is nothing to order or delete at a provider, so placement never creates servers here.
    """

    def verify(self):
        return {"account": "own servers", "servers": self.provider.servers.exclude(status="deleted").count()}


ADAPTERS = {
    "fake": FakeHosting,
    "vultr": VultrHosting,
    "digitalocean": DigitalOceanHosting,
    "manual": ManualHosting,
}


def get_hosting_adapter(provider) -> HostingAdapter:
    try:
        return ADAPTERS[provider.api_type](provider)
    except KeyError as exc:
        raise HostingError(f"Hosting adapter '{provider.api_type}' is not implemented") from exc
