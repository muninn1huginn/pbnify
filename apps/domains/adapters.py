"""Registrar adapters. Adding a registrar = one new subclass + an entry in ADAPTERS.

Every real adapter talks through apps.core.http so tests replay recorded API payloads. The operation
the launch pipeline needs for owned domains is set_nameservers (point the domain at Cloudflare);
register/renew are guarded by the paid-operations switches and operator approval upstream.
"""

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as parse_xml

from apps.core import http


@dataclass
class Availability:
    available: bool
    price: Decimal | None = None
    premium: bool = False


@dataclass
class PortfolioDomain:
    """A domain in the registrar account, with what renewing it costs (None: the registrar does not say)."""

    name: str
    expires_at: date | None = None
    auto_renew: bool | None = None
    renewal_price: Decimal | None = None  # for one renewal of renewal_years
    renewal_years: int | None = None
    currency: str = "USD"


@dataclass
class DomainInfo:
    owned: bool
    expires_at: date | None = None
    nameservers: list[str] = field(default_factory=list)
    auto_renew: bool | None = None


class RegistrarError(http.ProviderError):
    pass


# Multi-label public suffixes we are likely to meet; everything else splits at the first dot.
MULTI_LABEL_TLDS = {
    "co.uk", "org.uk", "me.uk", "ltd.uk", "plc.uk", "com.ua", "kiev.ua", "org.ua", "com.au", "net.au", "org.au",
    "co.nz", "com.br", "com.mx", "com.tr", "com.pl", "co.za", "co.jp", "com.cn", "com.tw", "co.in", "co.il",
}  # fmt: skip


def split_domain(domain: str) -> tuple[str, str]:
    """Registrable name -> (SLD, TLD): 'example.co.uk' -> ('example', 'co.uk'), 'example.com' -> ('example', 'com')."""
    labels = domain.lower().strip(".").split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in MULTI_LABEL_TLDS:
        return ".".join(labels[:-2]), ".".join(labels[-2:])
    return ".".join(labels[:-1]), labels[-1]


def _decimal(value) -> Decimal | None:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _norm_ns(nameservers) -> list[str]:
    return sorted(ns.lower().rstrip(".") for ns in nameservers if ns)


class RegistrarAdapter:
    # Where the registrar points a domain by default; used when a deleted domain's original name servers
    # are unknown (it was set up before they were recorded).
    default_nameservers: list[str] = []
    # What its API can do for a domain we own (Costs offers only these actions).
    can_renew = False
    can_set_auto_renew = False

    def __init__(self, registrar):
        self.registrar = registrar
        self.credentials = registrar.credentials or {}

    def verify(self) -> dict:
        """Cheap authenticated call proving the credentials work; returns account facts for the UI."""
        raise NotImplementedError

    def check_available(self, domain: str) -> Availability:
        raise NotImplementedError

    def register(self, domain: str, *, years: int = 1, privacy: bool = True, max_price: Decimal) -> DomainInfo:
        raise NotImplementedError

    def set_nameservers(self, domain: str, nameservers: list[str]) -> None:
        raise NotImplementedError

    def renew(self, domain: str, *, years: int = 1) -> DomainInfo:
        raise NotImplementedError

    def set_auto_renew(self, domain: str, on: bool) -> None:
        raise NotImplementedError(f"{type(self).__name__.removesuffix('Registrar')}'s API cannot switch auto-renew: "
                                  "do it in the registrar's panel")  # fmt: skip

    def get_info(self, domain: str) -> DomainInfo:
        raise NotImplementedError

    def get_balance(self) -> Decimal | None:
        return None

    def portfolio(self) -> list[PortfolioDomain]:
        """Every domain in the account with expiry, auto-renew and renewal price (read-only, for Costs)."""
        raise NotImplementedError(f"{type(self).__name__} cannot list its domains yet")

    def account_domains(self) -> list[str]:
        """The names of the domains in the account (read-only, for picking one): portfolio()'s, unless a
        registrar has a cheaper call that leaves out the prices."""
        return [d.name for d in self.portfolio()]


class FakeRegistrar(RegistrarAdapter):
    """In-memory registrar for dev/CI. Domains ending in '.taken' are unavailable."""

    can_renew = can_set_auto_renew = True

    _owned: dict[str, DomainInfo] = {}
    default_nameservers = ["ns1.fake-registrar.test", "ns2.fake-registrar.test"]

    def verify(self):
        return {"account": "fake", "domains": len(self._owned)}

    def check_available(self, domain):
        if domain.endswith(".taken") or domain in self._owned:
            return Availability(False)
        return Availability(True, price=Decimal("9.99"))

    def register(self, domain, *, years=1, privacy=True, max_price):
        info = self._owned.get(domain)
        if info is None:
            info = DomainInfo(True, date.today() + timedelta(days=365 * years), list(self.default_nameservers), True)
            self._owned[domain] = info
        return info

    def set_nameservers(self, domain, nameservers):
        self._owned.setdefault(domain, DomainInfo(True)).nameservers = list(nameservers)

    def renew(self, domain, *, years=1):
        info = self._owned[domain]
        info.expires_at = (info.expires_at or date.today()) + timedelta(days=365 * years)
        return info

    def set_auto_renew(self, domain, on):
        self._owned.setdefault(domain, DomainInfo(True)).auto_renew = on

    def get_info(self, domain):
        return self._owned.get(domain, DomainInfo(False))

    def get_balance(self):
        return Decimal("1000.00")

    def portfolio(self):
        return [PortfolioDomain(name, info.expires_at, info.auto_renew, Decimal("12.99"), 1)
                for name, info in self._owned.items()]  # fmt: skip


class NamecheapRegistrar(RegistrarAdapter):
    """Namecheap XML API. Renews; auto-renew is switched in Namecheap's panel (its API has no call for it).

    credentials: {"api_user": "...", "api_key": "...", "username": "<defaults to api_user>",
                  "client_ip": "<public IP of this platform, whitelisted in Namecheap>",
                  "sandbox": false, "contacts": {FirstName, LastName, Address1, City, StateProvince,
                  PostalCode, Country, Phone (+NNN.NNNNNNNN), EmailAddress, [OrganizationName]}}
    API access must be enabled in the Namecheap account and client_ip added to its whitelist.
    """

    can_renew = True

    NS = {"nc": "http://api.namecheap.com/xml.response"}

    @property
    def base(self) -> str:
        host = "api.sandbox.namecheap.com" if self.credentials.get("sandbox") else "api.namecheap.com"
        return f"https://{host}/xml.response"

    def _call(self, command: str, **params) -> ET.Element:
        c = self.credentials
        query = {
            "ApiUser": c["api_user"], "ApiKey": c["api_key"], "UserName": c.get("username") or c["api_user"],
            "ClientIp": c["client_ip"], "Command": command, **params,
        }  # fmt: skip
        # POST keeps long parameter lists (contacts) out of URLs and logs.
        resp = http.request("registrar", "POST", self.base, data=query, timeout=60, account=self.registrar.pk)
        if resp.status_code >= 400:
            raise RegistrarError(f"Namecheap {command}: HTTP {resp.status_code}")
        try:
            root = parse_xml(resp.content)  # no DTDs, entities or external references
        except (ET.ParseError, DefusedXmlException) as exc:
            raise RegistrarError(f"Namecheap {command}: unreadable response") from exc
        if root.get("Status") != "OK":
            errors = "; ".join(f"{e.get('Number')}: {e.text}" for e in root.iterfind("nc:Errors/nc:Error", self.NS))
            raise RegistrarError(f"Namecheap {command}: {errors or 'error'}")
        result = root.find("nc:CommandResponse", self.NS)
        if result is None:
            raise RegistrarError(f"Namecheap {command}: no CommandResponse")
        return result

    def _find(self, node: ET.Element, path: str) -> ET.Element:
        found = node.find(path, self.NS)
        if found is None:
            raise RegistrarError(f"Namecheap: missing {path} in response")
        return found

    def verify(self):
        res = self._find(self._call("namecheap.users.getBalances"), "nc:UserGetBalancesResult")
        return {"account": self.credentials.get("username") or self.credentials["api_user"],
                "balance": res.get("AvailableBalance"), "currency": res.get("Currency")}  # fmt: skip

    def get_balance(self):
        return _decimal(self.verify()["balance"])

    def check_available(self, domain):
        res = self._find(self._call("namecheap.domains.check", DomainList=domain), "nc:DomainCheckResult")
        available = res.get("Available", "").lower() == "true"
        premium = res.get("IsPremiumName", "").lower() == "true"
        price = _decimal(res.get("PremiumRegistrationPrice")) if premium else self._register_price(domain)
        return Availability(available, price, premium)

    def _register_price(self, domain: str) -> Decimal | None:
        _, tld = split_domain(domain)
        res = self._call("namecheap.users.getPricing", ProductType="DOMAIN", ActionName="REGISTER", ProductName=tld)
        for price in res.iterfind(".//nc:Product/nc:Price", self.NS):
            if price.get("Duration") == "1":
                return _decimal(price.get("YourPrice") or price.get("Price"))
        return None

    def get_info(self, domain):
        try:
            res = self._find(self._call("namecheap.domains.getInfo", DomainName=domain), "nc:DomainGetInfoResult")
        except RegistrarError as exc:
            if "2019166" in str(exc) or "not found" in str(exc).lower():  # domain not in this account
                return DomainInfo(False)
            raise
        expires = res.findtext("nc:DomainDetails/nc:ExpiredDate", namespaces=self.NS)
        ns = [n.text for n in res.iterfind("nc:DnsDetails/nc:Nameserver", self.NS) if n.text]
        return DomainInfo(
            owned=res.get("IsOwner", "true").lower() == "true",
            expires_at=datetime.strptime(expires, "%m/%d/%Y").date() if expires else None,
            nameservers=_norm_ns(ns),
        )

    def set_nameservers(self, domain, nameservers):
        sld, tld = split_domain(domain)
        res = self._find(
            self._call("namecheap.domains.dns.setCustom", SLD=sld, TLD=tld, Nameservers=",".join(nameservers)),
            "nc:DomainDNSSetCustomResult",
        )
        if res.get("Updated", "").lower() != "true":
            raise RegistrarError(f"Namecheap: nameservers for {domain} were not updated")

    def _contact_params(self) -> dict:
        contacts = self.credentials.get("contacts") or {}
        required = ["FirstName", "LastName", "Address1", "City", "StateProvince", "PostalCode", "Country", "Phone",
                    "EmailAddress"]  # fmt: skip
        missing = [k for k in required if not contacts.get(k)]
        if missing:
            raise RegistrarError(f"Namecheap: registrant contact incomplete ({', '.join(missing)}); real data required")
        params = {}
        for role in ("Registrant", "Tech", "Admin", "AuxBilling"):
            params.update({f"{role}{k}": v for k, v in contacts.items()})
        return params

    def register(self, domain, *, years=1, privacy=True, max_price):
        existing = self.get_info(domain)
        if existing.owned:  # idempotency: a retried step must not buy twice
            return existing
        avail = self.check_available(domain)
        if not avail.available or avail.price is None:
            raise RegistrarError(f"{domain} is not available for registration")
        if avail.price > max_price:
            raise RegistrarError(f"Price {avail.price} exceeds the approved {max_price}")
        extra = {"AddFreeWhoisguard": "yes", "WGEnabled": "yes"} if privacy else {}
        if avail.premium:
            extra.update(IsPremiumDomain="true", PremiumPrice=str(avail.price))
        res = self._find(
            self._call(
                "namecheap.domains.create", DomainName=domain, Years=str(years), **self._contact_params(), **extra
            ),
            "nc:DomainCreateResult",
        )
        if res.get("Registered", "").lower() != "true":
            raise RegistrarError(f"Namecheap: {domain} was not registered")
        return self.get_info(domain)

    def renew(self, domain, *, years=1):
        self._find(self._call("namecheap.domains.renew", DomainName=domain, Years=str(years)), "nc:DomainRenewResult")
        return self.get_info(domain)

    def _renew_prices(self) -> dict[str, Decimal]:
        """{tld: 1-year renewal price} from users.getPricing (YourPrice: the account's own price)."""
        res = self._call("namecheap.users.getPricing", ProductType="DOMAIN", ActionName="RENEW")
        prices = {}
        for product in res.iterfind(".//nc:ProductCategory/nc:Product", self.NS):
            for price in product.iterfind("nc:Price", self.NS):
                if price.get("Duration") == "1" and price.get("DurationType", "YEAR").upper() == "YEAR":
                    value = _decimal(price.get("YourPrice") or price.get("Price"))
                    if value is not None:
                        prices[product.get("Name", "").lower()] = value
        return prices

    def portfolio(self):
        domains, page = [], 1
        while True:
            res = self._call("namecheap.domains.getList", Page=str(page), PageSize="100")
            rows = list(res.iterfind("nc:DomainGetListResult/nc:Domain", self.NS))
            domains += rows
            total = int(res.findtext("nc:Paging/nc:TotalItems", "0", self.NS) or 0)
            if not rows or len(domains) >= total:
                break
            page += 1
        prices = self._renew_prices() if domains else {}
        out = []
        for d in domains:
            name = d.get("Name", "").lower()
            expires = d.get("Expires")
            out.append(PortfolioDomain(
                name,
                datetime.strptime(expires, "%m/%d/%Y").date() if expires else None,
                d.get("AutoRenew", "").lower() == "true",
                prices.get(split_domain(name)[1]),
                1 if split_domain(name)[1] in prices else None,
            ))  # fmt: skip
        return out


class DynadotRegistrar(RegistrarAdapter):
    """Dynadot API3 (JSON). credentials: {"api_key": "...", "sandbox": false}. Renews and switches auto-renew.

    Dynadot marks API3 for retirement in favour of its signed RESTful API; API3 is used here because its
    commands are fully documented. Verify against the sandbox before production use.
    Name servers must exist in the Dynadot account before set_ns accepts them, so they are added first.
    """

    can_renew = can_set_auto_renew = True

    @property
    def base(self) -> str:
        host = "api-sandbox.dynadot.com" if self.credentials.get("sandbox") else "api.dynadot.com"
        return f"https://{host}/api3.json"

    def _call(self, command: str, *, ok_errors: tuple[str, ...] = (), **params) -> dict:
        resp = http.request("registrar", "GET", self.base, params={"key": self.credentials["api_key"],
                            "command": command, **params}, timeout=60, account=self.registrar.pk)  # fmt: skip
        if resp.status_code >= 400:
            raise RegistrarError(f"Dynadot {command}: HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise RegistrarError(f"Dynadot {command}: unreadable response") from exc
        body = next(iter(data.values()), {}) if isinstance(data, dict) and len(data) == 1 else data
        code = str(body.get("ResponseCode", body.get("SuccessCode", "")))
        if code not in ("0", ""):
            error = body.get("Error") or body.get("Status") or "error"
            if any(marker in str(error).lower() for marker in ok_errors):
                return body
            raise RegistrarError(f"Dynadot {command}: {error}")
        return body

    def verify(self):
        body = self._call("get_account_balance")
        balances = body.get("BalanceList") or body.get("Balance") or []
        if isinstance(balances, dict):
            balances = [balances]
        usd = next((b for b in balances if b.get("Currency") == "USD"), balances[0] if balances else {})
        return {
            "account": "dynadot",
            "balance": usd.get("Value") or usd.get("Balance"),
            "currency": usd.get("Currency"),
        }

    def get_balance(self):
        return _decimal(self.verify().get("balance"))

    def check_available(self, domain):
        body = self._call("search", domain0=domain, show_price="1", currency="USD")
        results = body.get("SearchResults") or []
        hit = next((r for r in results if r.get("DomainName", "").lower() == domain.lower()), {})
        price = hit.get("Price", "")
        # Price comes as text such as "8.99 in USD" for available names.
        amount = _decimal(price.split()[0]) if price else None
        return Availability(str(hit.get("Available", "")).lower() == "yes", amount)

    def get_info(self, domain):
        try:
            body = self._call("domain_info", domain=domain)
        except RegistrarError as exc:
            if "not found" in str(exc).lower() or "not own" in str(exc).lower():
                return DomainInfo(False)
            raise
        info = body.get("DomainInfo") or {}
        ns_settings = info.get("NameServerSettings") or {}
        servers = [s.get("ServerName") for s in ns_settings.get("NameServers") or [] if s.get("ServerName")]
        expiration = info.get("Expiration")
        expires = datetime.fromtimestamp(int(expiration) / 1000, UTC).date() if str(expiration).isdigit() else None
        return DomainInfo(True, expires, _norm_ns(servers), None)

    def set_nameservers(self, domain, nameservers):
        for ns in nameservers:  # register external NS in the account first (no-op if already there)
            self._call("add_ns", host=ns, ok_errors=("already", "exist"))
        params = {f"ns{i}": ns for i, ns in enumerate(nameservers)}
        self._call("set_ns", domain=domain, **params)

    def register(self, domain, *, years=1, privacy=True, max_price):
        existing = self.get_info(domain)
        if existing.owned:
            return existing
        avail = self.check_available(domain)
        if not avail.available or avail.price is None:
            raise RegistrarError(f"{domain} is not available for registration")
        if avail.price > max_price:
            raise RegistrarError(f"Price {avail.price} exceeds the approved {max_price}")
        self._call("register", domain=domain, duration=str(years), currency="USD")
        if privacy:
            self._call("set_privacy", domain=domain, option="full", ok_errors=("already",))
        return self.get_info(domain)

    def renew(self, domain, *, years=1):
        self._call("renew", domain=domain, duration=str(years), currency="USD")
        return self.get_info(domain)

    def set_auto_renew(self, domain, on):
        self._call("set_renew_option", domain=domain, renew_option="auto" if on else "donot")


class HostingerRegistrar(RegistrarAdapter):
    """Hostinger public API (developers.hostinger.com, OpenAPI). credentials: {"api_token": "..."}

    Covers what owned domains need: list/inspect domains and point them at Cloudflare. Buying through
    this API needs a catalog item id and a stored payment method, so purchases stay in hPanel.
    """

    BASE = "https://developers.hostinger.com/api/domains/v1"
    BILLING = "https://developers.hostinger.com/api/billing/v1"  # same token
    default_nameservers = ["ns1.dns-parking.com", "ns2.dns-parking.com"]

    def _call(self, method: str, path: str, **kwargs):
        url = path if path.startswith("https://") else f"{self.BASE}{path}"
        resp = http.request("registrar", method, url, timeout=60, account=self.registrar.pk,
                            headers={"Authorization": f"Bearer {self.credentials['api_token']}"}, **kwargs)  # fmt: skip
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            try:
                message = resp.json().get("message") or resp.text[:200]
            except ValueError:
                message = resp.text[:200]
            raise RegistrarError(f"Hostinger {method} {path}: HTTP {resp.status_code}: {message}")
        try:
            return resp.json()
        except ValueError as exc:
            raise RegistrarError(f"Hostinger {method} {path}: unreadable response") from exc

    @staticmethod
    def _date(value) -> date | None:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date() if value else None
        except ValueError:
            return None

    def verify(self):
        domains = self.list_domains()
        return {"account": "hostinger", "domains": len(domains),
                "active": sum(d.get("status") == "active" for d in domains)}  # fmt: skip

    def _all(self, path: str) -> list[dict]:
        """A whole collection. Today Hostinger answers these with one plain list (checked live: page and
        per_page are ignored); should it switch to its paginated {data, meta} shape, every page is read."""
        body, rows, page = self._call("GET", path), [], 1
        while isinstance(body, dict) and isinstance(body.get("data"), list):
            rows += body["data"]
            meta = body.get("meta") or {}
            if page >= int(meta.get("last_page") or 1):
                return rows
            page += 1
            body = self._call("GET", f"{path}{'&' if '?' in path else '?'}page={page}")
        return rows + (body or [])

    def list_domains(self) -> list[dict]:
        return self._all("/portfolio")

    def account_domains(self) -> list[str]:
        """/portfolio alone: the billing subscriptions portfolio() matches are only for prices."""
        return [d["domain"].lower() for d in self.list_domains() if d.get("domain")
                and d.get("type", "domain") == "domain" and d.get("status") not in ("deleted", "failed")]  # fmt: skip

    def portfolio(self):
        """Domains from /portfolio; renewal price and auto-renew from the billing subscriptions.

        A subscription does not name its domain (".COM Domain"): it is the one with the same TLD and the same
        expiry. When that is not unique the domain keeps its expiry and gets no price, never a wrong one."""
        domains = self.list_domains()
        subs = self._all(self.BILLING + "/subscriptions")
        by_key: dict[tuple, list[dict]] = {}
        for sub in subs:
            name = (sub.get("name") or "").strip().lower()
            if not (name.startswith(".") and name.endswith(" domain")):
                continue
            expires = self._datetime(sub.get("expires_at"))
            by_key.setdefault((name[1:-7], expires), []).append(sub)
        out = []
        for d in domains:
            if d.get("type", "domain") != "domain" or d.get("status") in ("deleted", "failed"):
                continue
            name = d["domain"].lower()
            match = by_key.get((split_domain(name)[1], self._datetime(d.get("expires_at"))), [])
            entry = PortfolioDomain(name, self._date(d.get("expires_at")))
            if len(match) == 1:
                sub = match[0]
                years = sub.get("billing_period") if sub.get("billing_period_unit") == "year" else None
                entry.auto_renew = bool(sub.get("is_auto_renewed"))
                if years and sub.get("renewal_price") is not None:
                    entry.renewal_price = Decimal(sub["renewal_price"]) / 100  # cents
                    entry.renewal_years = int(years)
                entry.currency = sub.get("currency_code") or "USD"
            out.append(entry)
        return out

    @staticmethod
    def _datetime(value) -> datetime | None:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
        except ValueError:
            return None

    def check_available(self, domain):
        sld, tld = split_domain(domain)
        rows = self._call("POST", "/availability", json={"domain": sld, "tlds": [tld], "with_alternatives": False})
        hit = next((r for r in rows or [] if r.get("domain", "").lower() == domain.lower()), {})
        return Availability(bool(hit.get("is_available")))

    def get_info(self, domain):
        data = self._call("GET", f"/portfolio/{domain}")
        if not data or data.get("status") in ("deleted", "failed"):
            return DomainInfo(False)
        servers = (data.get("name_servers") or {}).values()
        return DomainInfo(True, self._date(data.get("expires_at")), _norm_ns(servers), None)

    def set_nameservers(self, domain, nameservers):
        if not 2 <= len(nameservers) <= 4:
            raise RegistrarError(f"Hostinger accepts 2 to 4 name servers, got {len(nameservers)}")
        body = {f"ns{i}": ns for i, ns in enumerate(nameservers, start=1)}
        if self._call("PUT", f"/portfolio/{domain}/nameservers", json=body) is None:
            raise RegistrarError(f"Hostinger: {domain} is not in this account")

    def register(self, domain, *, years=1, privacy=True, max_price):
        raise NotImplementedError("Buy Hostinger domains in hPanel, then add them here as already owned")

    def renew(self, domain, *, years=1):
        raise NotImplementedError("Hostinger renewals are managed in hPanel (auto-renew)")


ADAPTERS = {
    "fake": FakeRegistrar,
    "namecheap": NamecheapRegistrar,
    "dynadot": DynadotRegistrar,
    "hostinger": HostingerRegistrar,
}


def get_registrar_adapter(registrar) -> RegistrarAdapter:
    try:
        return ADAPTERS[registrar.api_type](registrar)
    except KeyError as exc:
        raise RegistrarError(f"Registrar adapter '{registrar.api_type}' is not implemented") from exc
