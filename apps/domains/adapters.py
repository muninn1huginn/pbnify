"""Registrar adapters. Adding a registrar = one new subclass + an entry in ADAPTERS."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import httpx

from apps.core import ratelimit


@dataclass
class Availability:
    available: bool
    price: Decimal | None = None
    premium: bool = False


@dataclass
class DomainInfo:
    owned: bool
    expires_at: date | None = None
    nameservers: list[str] | None = None
    auto_renew: bool | None = None


class RegistrarError(Exception):
    pass


class RegistrarAdapter:
    def __init__(self, registrar):
        self.registrar = registrar
        self.credentials = registrar.credentials or {}

    def check_available(self, domain: str) -> Availability:
        raise NotImplementedError

    def register(self, domain: str, *, years: int = 1, privacy: bool = True, max_price: Decimal) -> DomainInfo:
        raise NotImplementedError

    def set_nameservers(self, domain: str, nameservers: list[str]) -> None:
        raise NotImplementedError

    def renew(self, domain: str, *, years: int = 1) -> DomainInfo:
        raise NotImplementedError

    def get_info(self, domain: str) -> DomainInfo:
        raise NotImplementedError

    def get_balance(self) -> Decimal | None:
        return None


class FakeRegistrar(RegistrarAdapter):
    """In-memory registrar for dev/CI. Domains ending in '.taken' are unavailable."""

    _owned: dict[str, DomainInfo] = {}

    def check_available(self, domain):
        if domain.endswith(".taken") or domain in self._owned:
            return Availability(False)
        return Availability(True, price=Decimal("9.99"))

    def register(self, domain, *, years=1, privacy=True, max_price):
        info = self._owned.get(domain)
        if info is None:
            info = DomainInfo(True, date.today() + timedelta(days=365 * years), [], True)
            self._owned[domain] = info
        return info

    def set_nameservers(self, domain, nameservers):
        self._owned.setdefault(domain, DomainInfo(True)).nameservers = list(nameservers)

    def renew(self, domain, *, years=1):
        info = self._owned[domain]
        info.expires_at = (info.expires_at or date.today()) + timedelta(days=365 * years)
        return info

    def get_info(self, domain):
        return self._owned.get(domain, DomainInfo(False))

    def get_balance(self):
        return Decimal("1000.00")


class PorkbunRegistrar(RegistrarAdapter):
    """Porkbun JSON API v3. credentials: {"apikey": "...", "secretapikey": "..."}"""

    BASE = "https://api.porkbun.com/api/json/v3"

    def _call(self, path: str, **payload) -> dict:
        ratelimit.acquire("registrar")
        body = {
            "apikey": self.credentials["apikey"],
            "secretapikey": self.credentials["secretapikey"],
            **payload,
        }
        resp = httpx.post(f"{self.BASE}/{path}", json=body, timeout=30)
        data = resp.json()
        if data.get("status") != "SUCCESS":
            raise RegistrarError(f"Porkbun {path}: {data.get('message', resp.text)}")
        return data

    def check_available(self, domain):
        data = self._call(f"domain/checkDomain/{domain}")["response"]
        return Availability(
            available=data.get("avail") == "yes",
            price=Decimal(str(data["price"])) if data.get("price") else None,
            premium=data.get("premium") == "yes",
        )

    def register(self, domain, *, years=1, privacy=True, max_price):
        existing = self.get_info(domain)
        if existing.owned:  # idempotency: a retried step must not buy twice
            return existing
        avail = self.check_available(domain)
        if not avail.available or avail.price is None:
            raise RegistrarError(f"{domain} is not available for registration")
        if avail.price > max_price:
            raise RegistrarError(f"Price {avail.price} exceeds the approved {max_price}")
        self._call(f"domain/create/{domain}", cost=int(avail.price * 100 * years), agreeToTerms="yes")
        return self.get_info(domain)

    def set_nameservers(self, domain, nameservers):
        self._call(f"domain/updateNs/{domain}", ns=list(nameservers))

    def get_info(self, domain):
        try:
            data = self._call(f"domain/getNs/{domain}")
        except RegistrarError:
            return DomainInfo(False)
        return DomainInfo(True, nameservers=data.get("ns", []))


class NotYetImplemented(RegistrarAdapter):
    def __getattribute__(self, item):
        if item in {"check_available", "register", "set_nameservers", "renew", "get_info"}:
            raise RegistrarError(f"{object.__getattribute__(self, 'registrar').api_type} adapter — stage 6")
        return object.__getattribute__(self, item)


ADAPTERS = {
    "fake": FakeRegistrar,
    "porkbun": PorkbunRegistrar,
    "namecheap": NotYetImplemented,
    "dynadot": NotYetImplemented,
}


def get_registrar_adapter(registrar) -> RegistrarAdapter:
    return ADAPTERS[registrar.api_type](registrar)
