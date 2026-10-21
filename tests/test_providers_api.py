import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.core.models import AuditLog
from apps.domains.models import Registrar

pytestmark = pytest.mark.django_db


def client_for(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


@pytest.fixture
def admin_api(db):
    return client_for(get_user_model().objects.create_user("boss", password="pw", is_staff=True, is_superuser=True))


@pytest.fixture
def staff_api(db):
    return client_for(get_user_model().objects.create_user("op", password="pw", is_staff=True))


def test_secrets_are_write_only_and_changes_audited_without_values(admin_api, settings):
    settings.PLATFORM_PUBLIC_IP = "195.114.97.109"
    r = admin_api.post("/api/providers/", {"kind": "registrar", "name": "nc", "api_type": "namecheap"}, format="json")
    assert r.status_code == 201
    pk = r.json()["id"]
    r = admin_api.patch(f"/api/providers/registrar/{pk}/", {"credentials": {
        "api_user": "me", "api_key": "SECRET-KEY", "client_ip": "195.114.97.109", "sandbox": True, "junk": "x",
    }}, format="json")  # fmt: skip
    body = r.json()
    assert r.status_code == 200 and body["complete"]
    assert body["credentials"]["api_key"] == "" and body["configured"]["api_key"]  # never sent back
    assert body["credentials"]["api_user"] == "me"
    stored = Registrar.objects.get(pk=pk).credentials
    assert stored["api_key"] == "SECRET-KEY" and stored["sandbox"] is True and "junk" not in stored
    # an empty secret keeps the stored one
    admin_api.patch(f"/api/providers/registrar/{pk}/", {"credentials": {"api_key": ""}}, format="json")
    assert Registrar.objects.get(pk=pk).credentials["api_key"] == "SECRET-KEY"
    logged = str(list(AuditLog.objects.values_list("details", flat=True)))
    assert "SECRET-KEY" not in logged and "credentials.api_key" in logged
    listing = admin_api.get("/api/providers/").json()
    assert listing["public_ip"] == "195.114.97.109" and "SECRET-KEY" not in str(listing)


def test_only_superusers_change_providers(staff_api, fakes):
    assert staff_api.get("/api/providers/").json()["can_edit"] is False
    r = staff_api.post("/api/providers/", {"kind": "dns", "name": "cf", "api_type": "cloudflare"}, format="json")
    assert r.status_code == 403
    assert (
        staff_api.patch(f"/api/providers/dns/{fakes['dns'].pk}/", {"is_active": False}, format="json").status_code
        == 403
    )


def test_invalid_values_are_rejected_not_500(admin_api, fakes):
    r = admin_api.patch(f"/api/providers/hosting/{fakes['hosting'].pk}/", {"default_capacity": "many"}, format="json")
    assert r.status_code == 400 and "default_capacity" in r.json()
    r = admin_api.patch(f"/api/providers/hosting/{fakes['hosting'].pk}/", {"default_capacity": "4"}, format="json")
    assert r.status_code == 200 and r.json()["default_capacity"] == 4


def test_check_records_result(admin_api, fakes):
    r = admin_api.post(f"/api/providers/hosting/{fakes['hosting'].pk}/check/")
    check = r.json()["last_check"]
    assert check["ok"] and check["cheapest_plan"]["region"] == "local"
    nc = Registrar.objects.create(name="nc", api_type="namecheap")  # no credentials yet
    check = admin_api.post(f"/api/providers/registrar/{nc.pk}/check/").json()["last_check"]
    assert check["ok"] is False and check["error"]


def test_delete_unused_provider_but_not_one_in_use(admin_api, staff_api, fakes):
    from apps.domains.models import Domain

    Domain.objects.create(name="glow.test", registrar=fakes["registrar"])
    r = admin_api.delete(f"/api/providers/registrar/{fakes['registrar'].pk}/")
    assert r.status_code == 409 and "used by 1 domain." in r.json()["detail"] and "Deactivate" in r.json()["detail"]
    assert Registrar.objects.filter(pk=fakes["registrar"].pk).exists()
    spare = Registrar.objects.create(name="spare", api_type="dynadot")
    assert staff_api.delete(f"/api/providers/registrar/{spare.pk}/").status_code == 403
    assert admin_api.delete(f"/api/providers/registrar/{spare.pk}/").status_code == 204
    assert not Registrar.objects.filter(pk=spare.pk).exists()
    assert AuditLog.objects.filter(details__name="spare").exists()


def test_swapped_cloudflare_fields_are_caught(admin_api):
    pk = admin_api.post(
        "/api/providers/", {"kind": "dns", "name": "cf", "api_type": "cloudflare"}, format="json"
    ).json()["id"]
    swapped = {"api_token": "0123456789abcdef0123456789abcdef", "account_id": "cfat_abcdefghijklmnopqrstuvwxyz"}
    r = admin_api.patch(f"/api/providers/dns/{pk}/", {"credentials": swapped}, format="json")
    assert r.status_code == 400 and "swapped" in r.json()["detail"]


def test_list_carries_usage_and_one_health_state(admin_api, make_site):
    from decimal import Decimal

    from django.utils import timezone

    from apps.dns.models import DnsProvider
    from apps.domains.models import Domain
    from apps.infra.models import HostingProvider, Server

    site = make_site("glow.test")
    reg = Domain.objects.get(name="glow.test").registrar
    Registrar.objects.filter(pk=reg.pk).update(
        balance=Decimal("10"), low_balance_threshold=Decimal("50"), credentials={"x": 1},
        last_check={"ok": True, "checked_at": timezone.now().isoformat()},
    )  # fmt: skip
    capped = DnsProvider.objects.create(name="cf-capped", api_type="cloudflare", max_zones=1,
                                        credentials={"api_token": "t", "account_id": "a"},
                                        last_check={"ok": True, "checked_at": timezone.now().isoformat()})  # fmt: skip
    Domain.objects.filter(pk=site.domain_id).update(dns_provider=capped, dns_zone_id="z1")
    DnsProvider.objects.create(name="cf-broken", api_type="cloudflare",
                                        credentials={"api_token": "t", "account_id": "a"},
                                        last_check={"ok": False, "error": "Invalid API Token",
                                                    "checked_at": timezone.now().isoformat()})  # fmt: skip
    HostingProvider.objects.create(name="old vps", api_type="vultr", is_active=False)
    own = HostingProvider.objects.create(name="lxc", api_type="manual")
    srv = Server.objects.create(provider=own, name="n1", ipv4="203.0.113.5", capacity=4, status="active")
    site.server = srv
    site.save()

    rows = {p["name"]: p for p in admin_api.get("/api/providers/").json()["providers"]}
    assert rows[reg.name]["health"] == "warning" and "balance" in rows[reg.name]["health_reason"]
    assert rows[reg.name]["usage"] == {"domains": 1, "sites": 1}
    assert rows["cf-capped"]["health"] == "warning" and rows["cf-capped"]["usage"]["zones"] == 1  # 1 of 1 zones
    assert rows["cf-broken"]["health"] == "failing" and "Invalid" in rows["cf-broken"]["health_reason"]
    assert rows["old vps"]["health"] == "inactive"
    assert rows["lxc"]["health"] == "unchecked"
    assert rows["lxc"]["usage"] == {"servers": 1, "active": 1, "sites": 1, "capacity": 4, "cost": "0"}
