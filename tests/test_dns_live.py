import httpx
import pytest

from apps.dns import live
from apps.domains.models import Domain

pytestmark = pytest.mark.django_db


def doh(answers: dict[tuple[str, str], list[str]], status: int = 0):
    def handler(request):
        name, rtype = request.url.params["name"], request.url.params["type"]
        data = [{"name": name, "type": live.TYPES[rtype], "data": d} for d in answers.get((name, rtype), [])]
        return httpx.Response(200, json={"Status": status, "Answer": data})

    return httpx.MockTransport(handler)


@pytest.fixture
def domain(fakes):
    return Domain.objects.create(name="glow.test", registrar=fakes["registrar"],
                                 nameservers=["ns1.cf.test", "ns2.cf.test"])  # fmt: skip


@pytest.fixture(autouse=True)
def reset_transport():
    yield
    live.TRANSPORT_OVERRIDE = None


def test_all_good(domain):
    live.TRANSPORT_OVERRIDE = doh({
        ("glow.test", "NS"): ["NS2.cf.test.", "ns1.cf.test."],
        ("glow.test", "A"): ["192.0.2.10"], ("www.glow.test", "A"): ["192.0.2.10"],
    })  # fmt: skip
    result = live.check_domain(domain, "192.0.2.10")
    assert result["ok"] and result["problems"] == [] and result["nameservers"]["ok"]
    assert live.last_check(domain) == result


def test_wrong_delegation_and_records_are_explained(domain):
    live.TRANSPORT_OVERRIDE = doh({
        ("glow.test", "NS"): ["dns1.registrar-parking.test."],
        ("glow.test", "A"): ["198.51.100.7"],
    })  # fmt: skip
    result = live.check_domain(domain, "192.0.2.10")
    assert not result["ok"]
    assert "expected ns1.cf.test, ns2.cf.test" in result["problems"][0]
    assert "glow.test points to 198.51.100.7, expected 192.0.2.10" in result["problems"]
    assert "www.glow.test points to nothing, expected 192.0.2.10" in result["problems"]


def test_lookup_failure_is_reported_not_raised(domain):
    live.TRANSPORT_OVERRIDE = httpx.MockTransport(lambda r: httpx.Response(503))
    result = live.check_domain(domain, None)
    assert not result["ok"] and result["problems"][0].startswith("DNS lookup failed")


def test_api_runs_the_check_and_overview_shows_it(domain, admin_user):
    from rest_framework.test import APIClient

    from apps.sites.models import Site

    site = Site.objects.create(domain=domain)
    live.TRANSPORT_OVERRIDE = doh({}, status=3)
    api = APIClient()
    api.force_authenticate(admin_user)
    ov = api.post(f"/api/sites/{site.pk}/dns_check/").json()["overview"]
    assert ov["dns"]["live"]["problems"] == ["glow.test: domain does not exist"]
