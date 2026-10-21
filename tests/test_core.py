import pytest

from apps.builder.look import Look
from apps.builder.static_builder import build_site, validate_build
from apps.core import ratelimit
from apps.dns.models import DnsProvider

pytestmark = pytest.mark.django_db


def test_credentials_encrypted_at_rest(db):
    from django.db import connection

    DnsProvider.objects.create(name="cf", api_type="cloudflare", credentials={"api_token": "SECRET123"})
    with connection.cursor() as cur:
        cur.execute("select credentials from dns_dnsprovider")
        raw = cur.fetchone()[0]
    assert "SECRET123" not in raw
    assert DnsProvider.objects.get(name="cf").credentials["api_token"] == "SECRET123"


def test_rate_limit(settings):
    settings.API_RATE_LIMITS = {"x": 2}
    ratelimit.acquire("x")
    ratelimit.acquire("x")
    with pytest.raises(ratelimit.RateLimited):
        ratelimit.acquire("x")


def test_build_contacts_only_when_provided_and_links_valid(make_site):
    site = make_site(contacts={"Email": "hello@example.com"}, verified_business_facts={"Засновано у 2021": "реєстр"})
    result = build_site(site)
    look = Look.for_site(site)
    assert result.problems == []
    assert (result.path / look.slugs["contacts"] / "index.html").is_file()
    about = (result.path / look.slugs["about"] / "index.html").read_text()
    assert "Засновано у 2021" in about
    index = (result.path / "index.html").read_text()
    assert '<link rel="canonical" href="https://glow.test/">' in index


def test_validate_build_flags_broken_links_and_archive(tmp_path):
    (tmp_path / "index.html").write_text('<a href="/missing/">x</a> https://web.archive.org/web/1/x')
    problems = validate_build(tmp_path)
    assert any("missing" in p for p in problems)
    assert any("archive.org" in p for p in problems)
