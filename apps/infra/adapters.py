"""Hosting adapters: create / delete / list VPS."""

import itertools
from dataclasses import dataclass

import httpx

from apps.core import ratelimit


class HostingError(Exception):
    pass


@dataclass
class VpsInfo:
    provider_server_id: str
    ipv4: str | None
    ipv6: str | None
    status: str  # "running" | "starting" | ...
    region: str = ""


class HostingAdapter:
    def __init__(self, provider):
        self.provider = provider
        self.credentials = provider.credentials or {}

    def create_server(self, name: str, *, region: str, plan: str, image: str, ssh_public_key: str) -> VpsInfo:
        raise NotImplementedError

    def get_server(self, provider_server_id: str) -> VpsInfo | None:
        raise NotImplementedError

    def find_by_name(self, name: str) -> VpsInfo | None:
        raise NotImplementedError

    def delete_server(self, provider_server_id: str) -> None:
        raise NotImplementedError


class FakeHosting(HostingAdapter):
    """Pretends to create servers; IPs come from TEST-NET-1 (192.0.2.0/24, RFC 5737)."""

    servers: dict[str, VpsInfo] = {}
    _counter = itertools.count(10)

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


class HetznerHosting(HostingAdapter):
    """Hetzner Cloud API. credentials: {"api_token": "...", "ssh_key_name": "beautynet-deploy"}"""

    BASE = "https://api.hetzner.cloud/v1"

    def _req(self, method, path, **kw):
        ratelimit.acquire("hosting")
        resp = httpx.request(
            method,
            f"{self.BASE}{path}",
            headers={"Authorization": f"Bearer {self.credentials['api_token']}"},
            timeout=60,
            **kw,
        )
        if resp.status_code >= 400:
            raise HostingError(f"Hetzner {method} {path}: {resp.status_code} {resp.text[:300]}")
        return resp.json() if resp.content else {}

    @staticmethod
    def _info(s: dict) -> VpsInfo:
        net = s.get("public_net", {})
        return VpsInfo(
            str(s["id"]),
            (net.get("ipv4") or {}).get("ip"),
            ((net.get("ipv6") or {}).get("ip") or "").split("/")[0] or None,
            s.get("status", ""),
            s.get("datacenter", {}).get("location", {}).get("name", ""),
        )

    def create_server(self, name, *, region, plan, image, ssh_public_key):
        existing = self.find_by_name(name)
        if existing:
            return existing
        body = {
            "name": name,
            "server_type": plan,
            "image": image,
            "location": region,
            "ssh_keys": [self.credentials["ssh_key_name"]],
            "labels": {"managed-by": "beautynet"},
        }
        return self._info(self._req("POST", "/servers", json=body)["server"])

    def get_server(self, provider_server_id):
        try:
            return self._info(self._req("GET", f"/servers/{provider_server_id}")["server"])
        except HostingError:
            return None

    def find_by_name(self, name):
        found = self._req("GET", "/servers", params={"name": name})["servers"]
        return self._info(found[0]) if found else None

    def delete_server(self, provider_server_id):
        self._req("DELETE", f"/servers/{provider_server_id}")


ADAPTERS = {"fake": FakeHosting, "hetzner": HetznerHosting}


def get_hosting_adapter(provider) -> HostingAdapter:
    try:
        return ADAPTERS[provider.api_type](provider)
    except KeyError as exc:
        raise HostingError(f"Адаптер хостингу '{provider.api_type}' ще не реалізовано") from exc
