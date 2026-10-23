"""Registrar and Cloudflare adapters against payloads shaped like the providers' documented responses."""

import json
from decimal import Decimal
from urllib.parse import parse_qs

import httpx
import pytest

from apps.core import http
from apps.dns.adapters import CloudflareDns, DnsError
from apps.dns.models import DnsProvider
from apps.domains.adapters import DynadotRegistrar, NamecheapRegistrar, RegistrarError, split_domain
from apps.domains.models import Registrar

pytestmark = pytest.mark.django_db
NC = 'xmlns="http://api.namecheap.com/xml.response"'


@pytest.fixture
def transport():
    calls = []

    def install(handler):
        def wrapped(request):
            calls.append(request)
            return handler(request)

        http.TRANSPORT_OVERRIDE = httpx.MockTransport(wrapped)
        return calls

    yield install
    http.TRANSPORT_OVERRIDE = None


def nc_ok(body):
    return httpx.Response(200, text=f'<?xml version="1.0"?><ApiResponse Status="OK" {NC}><Errors/>'
                                    f"<CommandResponse>{body}</CommandResponse></ApiResponse>")  # fmt: skip


def nc_err(number, text):
    return httpx.Response(200, text=f'<ApiResponse Status="ERROR" {NC}><Errors><Error Number="{number}">{text}'
                                    "</Error></Errors></ApiResponse>")  # fmt: skip


def namecheap(**creds):
    return NamecheapRegistrar(Registrar.objects.update_or_create(name="nc", api_type="namecheap", defaults={"credentials": {
        "api_user": "me", "api_key": "k", "client_ip": "195.114.97.109", **creds}})[0])  # fmt: skip


def test_split_domain():
    assert split_domain("Example.com") == ("example", "com")
    assert split_domain("glow.co.uk") == ("glow", "co.uk")
    assert split_domain("glow.com.ua") == ("glow", "com.ua")


def test_namecheap_get_info_and_set_ns(transport):
    def handler(req):
        cmd = parse_qs(req.content.decode())["Command"][0]
        if cmd == "namecheap.domains.getInfo":
            return nc_ok('<DomainGetInfoResult Status="Ok" DomainName="glow.co.uk" IsOwner="true">'
                         "<DomainDetails><ExpiredDate>02/15/2027</ExpiredDate></DomainDetails>"
                         '<DnsDetails ProviderType="FREE"><Nameserver>dns1.registrar-servers.com</Nameserver>'
                         "<Nameserver>dns2.registrar-servers.com</Nameserver></DnsDetails></DomainGetInfoResult>")  # fmt: skip
        if cmd == "namecheap.domains.dns.setCustom":
            return nc_ok('<DomainDNSSetCustomResult Domain="glow.co.uk" Updated="true"/>')
        return nc_err(1, "unexpected")

    calls = transport(handler)
    a = namecheap()
    info = a.get_info("glow.co.uk")
    assert info.owned and str(info.expires_at) == "2027-02-15"
    assert info.nameservers == ["dns1.registrar-servers.com", "dns2.registrar-servers.com"]
    a.set_nameservers("glow.co.uk", ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"])
    sent = parse_qs(calls[-1].content.decode())
    assert sent["SLD"] == ["glow"] and sent["TLD"] == ["co.uk"]
    assert sent["Nameservers"] == ["ada.ns.cloudflare.com,bob.ns.cloudflare.com"]
    assert sent["ClientIp"] == ["195.114.97.109"] and calls[-1].method == "POST"  # keys not in the URL
    assert "ApiKey" not in str(calls[-1].url)


def test_namecheap_errors_are_explicit(transport):
    transport(lambda req: nc_err(1011150, "Parameter RequestIP is invalid"))
    with pytest.raises(RegistrarError, match="RequestIP"):
        namecheap().verify()


def test_namecheap_answers_with_entities_are_refused(transport):
    bomb = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;">]>'
    transport(lambda req: httpx.Response(200, text=f'{bomb}<ApiResponse Status="OK" {NC}>&b;</ApiResponse>'))
    with pytest.raises(RegistrarError, match="unreadable response"):
        namecheap().verify()


def test_namecheap_domain_not_in_account_is_not_owned(transport):
    transport(lambda req: nc_err(2019166, "Domain not found"))
    assert namecheap().get_info("other.com").owned is False


def test_namecheap_register_requires_real_contacts_and_respects_price(transport):
    def handler(req):
        cmd = parse_qs(req.content.decode())["Command"][0]
        if cmd == "namecheap.domains.getInfo":
            return nc_err(2019166, "Domain not found")
        if cmd == "namecheap.domains.check":
            return nc_ok('<DomainCheckResult Domain="new.com" Available="true" IsPremiumName="false"/>')
        if cmd == "namecheap.users.getPricing":
            return nc_ok('<UserGetPricingResult><ProductType Name="domains"><ProductCategory Name="register">'
                         '<Product Name="com"><Price Duration="1" DurationType="YEAR" Price="10.98" YourPrice="9.58"/>'
                         "</Product></ProductCategory></ProductType></UserGetPricingResult>")  # fmt: skip
        return nc_err(1, f"unexpected {cmd}")

    transport(handler)
    with pytest.raises(RegistrarError, match="contact incomplete"):
        namecheap().register("new.com", max_price=Decimal("15"))
    with pytest.raises(RegistrarError, match="exceeds"):
        namecheap(contacts={"FirstName": "A"}).register("new.com", max_price=Decimal("5"))


def dynadot(**creds):
    return DynadotRegistrar(Registrar.objects.update_or_create(name="dd", api_type="dynadot",
                                                               defaults={"credentials": {"api_key": "k", **creds}})[0])  # fmt: skip


def test_dynadot_adds_ns_to_account_before_set_ns(transport):
    def handler(req):
        cmd = req.url.params["command"]
        if cmd == "add_ns":
            host = req.url.params["host"]
            if host.startswith("ada"):  # already in the account
                return httpx.Response(
                    200, json={"AddNsResponse": {"ResponseCode": -1, "Error": "name server already exists"}}
                )
            return httpx.Response(200, json={"AddNsResponse": {"ResponseCode": 0, "Status": "success"}})
        if cmd == "set_ns":
            return httpx.Response(200, json={"SetNsResponse": {"ResponseCode": 0, "Status": "success"}})
        return httpx.Response(200, json={"X": {"ResponseCode": -1, "Error": "unexpected"}})

    calls = transport(handler)
    dynadot(sandbox=True).set_nameservers("glow.com", ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"])
    commands = [c.url.params["command"] for c in calls]
    assert commands == ["add_ns", "add_ns", "set_ns"]
    assert (
        calls[-1].url.params["ns0"] == "ada.ns.cloudflare.com"
        and calls[-1].url.params["ns1"] == "bob.ns.cloudflare.com"
    )
    assert calls[0].url.host == "api-sandbox.dynadot.com"


def test_dynadot_domain_info_and_errors(transport):
    def handler(req):
        if req.url.params["command"] == "domain_info":
            return httpx.Response(200, json={"DomainInfoResponse": {"ResponseCode": 0, "Status": "success", "DomainInfo": {
                "Name": "glow.com", "Expiration": "1802649600000",
                "NameServerSettings": {"Type": "Name Servers", "NameServers": [
                    {"ServerId": "1", "ServerName": "NS1.DYNADOT.COM"}, {"ServerId": "2", "ServerName": "ns2.dynadot.com"}]}}}})  # fmt: skip
        return httpx.Response(200, json={"SetNsResponse": {"ResponseCode": -1, "Error": "invalid key"}})

    transport(handler)
    info = dynadot().get_info("glow.com")
    assert info.owned and info.nameservers == ["ns1.dynadot.com", "ns2.dynadot.com"] and info.expires_at.year == 2027
    with pytest.raises(RegistrarError, match="invalid key"):
        dynadot()._call("set_ns", domain="glow.com", ns0="a")


def test_cloudflare_verify_zone_and_records(transport):
    created = []

    def handler(req):
        path = req.url.path
        if path == "/client/v4/user/tokens/verify":
            return httpx.Response(200, json={"success": True, "result": {"status": "active"}})
        if path == "/client/v4/accounts/acc":
            return httpx.Response(200, json={"success": True, "result": {"name": "Pbonica"}})
        if path == "/client/v4/zones" and req.method == "GET":
            return httpx.Response(200, json={"success": True, "result": []})
        if path == "/client/v4/zones" and req.method == "POST":
            created.append(json.loads(req.content))
            return httpx.Response(200, json={"success": True, "result": {
                "id": "z1", "status": "pending", "name_servers": ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"]}})  # fmt: skip
        if path == "/client/v4/zones/z1/dns_records" and req.method == "GET":
            return httpx.Response(200, json={"success": True, "result": []})
        if path == "/client/v4/zones/z1/dns_records" and req.method == "POST":
            return httpx.Response(200, json={"success": True, "result": {"id": "r1"}})
        if path == "/client/v4/accounts/acc/cfd_tunnel":
            return httpx.Response(200, json={"success": True, "result": []})
        if path == "/client/v4/zones/z1/settings/always_use_https":
            if req.method == "PATCH":
                created.append(json.loads(req.content))
            return httpx.Response(200, json={"success": True, "result": {"id": "always_use_https", "value": "off"}})
        return httpx.Response(404, json={"success": False, "errors": [{"message": "nope"}]})

    transport(handler)
    cf = CloudflareDns(DnsProvider.objects.create(name="cf", api_type="cloudflare",
                                                  credentials={"api_token": "t", "account_id": "acc"}))  # fmt: skip
    assert cf.verify() == {"account": "Pbonica", "token_status": "active", "zones": 0}
    zone = cf.ensure_zone("glow.com")
    assert zone.status == "pending" and zone.nameservers[0] == "ada.ns.cloudflare.com"
    assert created[0]["account"] == {"id": "acc"}
    assert cf.upsert_record("z1", "A", "glow.com", "203.0.113.5") == "r1"
    assert cf.harden_zone("z1") == {"always_use_https": "on"} and created[-1] == {"value": "on"}


def test_cloudflare_check_works_without_account_settings_permission(transport):
    def handler(req):
        if req.url.path.endswith("/user/tokens/verify"):
            return httpx.Response(200, json={"success": True, "result": {"status": "active"}})
        if req.url.path.endswith("/zones"):
            assert req.url.params["account.id"] == "acc"
            return httpx.Response(200, json={"success": True, "result": [{"id": "z1"}]})
        return httpx.Response(403, json={"success": False, "errors": [{"code": 9109, "message": "Unauthorized"}]})

    transport(handler)
    cf = CloudflareDns(DnsProvider.objects.create(name="cf", api_type="cloudflare",
                                                  credentials={"api_token": "t", "account_id": "acc"}))  # fmt: skip
    assert cf.verify() == {"token_status": "active", "zones": 1, "account": "acc",
                           "missing_permissions": "Cloudflare Tunnel, DNS, Zone Settings"}  # fmt: skip


def test_cloudflare_bad_token(transport):
    transport(
        lambda req: httpx.Response(
            401, json={"success": False, "errors": [{"code": 1000, "message": "Invalid API Token"}]}
        )
    )
    cf = CloudflareDns(DnsProvider.objects.create(name="cf", api_type="cloudflare",
                                                  credentials={"api_token": "bad", "account_id": "acc"}))  # fmt: skip
    with pytest.raises(DnsError, match="Invalid API Token"):
        cf.verify()


def hostinger():
    from apps.domains.adapters import HostingerRegistrar

    reg = Registrar.objects.update_or_create(name="hs", api_type="hostinger",
                                             defaults={"credentials": {"api_token": "tok"}})[0]  # fmt: skip
    return HostingerRegistrar(reg)


def test_hostinger_info_nameservers_and_errors(transport):
    def handler(req):
        assert req.headers["Authorization"] == "Bearer tok"
        path = req.url.path
        if req.method == "GET" and path.endswith("/portfolio"):
            return httpx.Response(200, json=[{"id": 1, "domain": "glow.com", "status": "active"},
                                             {"id": 2, "domain": "old.com", "status": "expired"}])  # fmt: skip
        if req.method == "GET" and path.endswith("/portfolio/glow.com"):
            return httpx.Response(200, json={"domain": "glow.com", "status": "active",
                                             "name_servers": {"ns1": "ns1.dns-parking.com", "ns2": "NS2.dns-parking.com."},
                                             "expires_at": "2027-03-01T10:00:00Z"})  # fmt: skip
        if req.method == "GET":
            return httpx.Response(404, json={"message": "Not found"})
        if req.method == "PUT" and path.endswith("/portfolio/glow.com/nameservers"):
            assert json.loads(req.content) == {"ns1": "ada.ns.cloudflare.com", "ns2": "bob.ns.cloudflare.com"}
            return httpx.Response(200, json={"message": "Request accepted"})
        if req.method == "POST" and path.endswith("/availability"):
            assert json.loads(req.content)["tlds"] == ["co.uk"]
            return httpx.Response(200, json=[{"domain": "glow.co.uk", "is_available": True}])
        return httpx.Response(422, json={"message": "Validation failed"})

    calls = transport(handler)
    hs = hostinger()
    assert hs.verify() == {"account": "hostinger", "domains": 2, "active": 1}
    info = hs.get_info("glow.com")
    assert info.owned and info.nameservers == ["ns1.dns-parking.com", "ns2.dns-parking.com"]
    assert str(info.expires_at) == "2027-03-01"
    assert hs.get_info("someone-else.com").owned is False
    hs.set_nameservers("glow.com", ["ada.ns.cloudflare.com", "bob.ns.cloudflare.com"])
    assert hs.check_available("glow.co.uk").available
    with pytest.raises(RegistrarError, match="2 to 4"):
        hs.set_nameservers("glow.com", ["only.one"])
    with pytest.raises(RegistrarError, match="HTTP 422: Validation failed"):
        hs._call("DELETE", "/portfolio/glow.com/domain-lock")
    assert all(c.url.host == "developers.hostinger.com" for c in calls)


def test_cloudflare_account_owned_token_verifies_under_the_account(transport):
    def handler(req):
        if req.url.path.endswith("/user/tokens/verify"):
            return httpx.Response(
                401, json={"success": False, "errors": [{"code": 1000, "message": "Invalid API Token"}]}
            )
        if req.url.path.endswith("/accounts/acc/tokens/verify"):
            return httpx.Response(200, json={"success": True, "result": {"status": "active"}})
        if req.url.path.endswith("/zones"):
            return httpx.Response(200, json={"success": True, "result": []})
        return httpx.Response(403, json={"success": False, "errors": [{"code": 9109, "message": "Unauthorized"}]})

    transport(handler)
    cf = CloudflareDns(DnsProvider.objects.create(name="cf", api_type="cloudflare",
                                                  credentials={"api_token": "cfat_x", "account_id": "acc"}))  # fmt: skip
    assert cf.verify()["token_status"] == "active"
