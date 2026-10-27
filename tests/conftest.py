import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.core import ratelimit
from apps.dns.adapters import FakeDns
from apps.dns.models import DnsProvider
from apps.domains.adapters import FakeRegistrar
from apps.domains.models import Domain, Registrar
from apps.infra.adapters import FakeHosting
from apps.infra.models import HostingProvider
from apps.sites.models import BrandProfile, Site, Template

FORGOTTEN_HOSTS: list[tuple[str, int]] = []


@pytest.fixture(autouse=True)
def isolated(settings, tmp_path, monkeypatch):
    settings.DEBUG = True
    settings.RATE_LIMIT_BACKEND = "memory"
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.PAID_OPERATIONS_ENABLED = False
    settings.BUILD_ROOT = tmp_path / "builds"
    settings.LOCAL_DEPLOY_ROOT = tmp_path / "nodes"
    settings.LINK_PREVIEW_ROOT = tmp_path / "link-previews"
    settings.AIGEN_MEDIA_ROOT = tmp_path / "aigen-media"  # images and their copies; a delete unlinks files
    settings.CONTENT_PREVIEW_ROOT = tmp_path / "content-previews"
    settings.DEPLOY_SSH_KEY_PATH = settings.ADMIN_SSH_KEY_PATH = str(tmp_path / "keys" / "platform")  # one key
    settings.SSH_KNOWN_HOSTS = str(tmp_path / "ssh" / "known_hosts")
    FakeRegistrar._owned.clear()
    FakeDns.zones.clear()
    FakeHosting.servers.clear()
    ratelimit.reset_memory()
    cache.clear()  # the API's throttles count there
    # Never touch the developer's ~/.ssh/known_hosts.
    FORGOTTEN_HOSTS.clear()
    monkeypatch.setattr("apps.infra.services.forget_host_key", lambda a, p=22: FORGOTTEN_HOSTS.append((a, p)))


@pytest.fixture
def fakes(db):
    return {
        "registrar": Registrar.objects.create(name="fr", api_type="fake"),
        "dns": DnsProvider.objects.create(name="fd", api_type="fake"),
        "hosting": HostingProvider.objects.create(
            name="fh", api_type="fake", regions=["local"], default_capacity=2, auto_provision=True
        ),
        "template": Template.objects.create(name="classic", path="editorial-classic"),
    }


@pytest.fixture
def make_site(fakes):
    def _make(name="glow.test", approved=True, status=Domain.Status.APPROVED, **brand):
        domain = Domain.objects.create(
            name=name,
            registrar=fakes["registrar"],
            status=status,
            purchase_price=10,
            purchase_approved_at=timezone.now(),
        )
        site = Site.objects.create(domain=domain, template=fakes["template"])
        BrandProfile.objects.create(
            site=site,
            brand_name=brand.pop("brand_name", f"Brand {name}"),
            cosmetic_niche=brand.pop("cosmetic_niche", "skincare"),
            market="UA",
            locale="uk",
            approval_status="approved" if approved else "proposed",
            **brand,
        )
        return site

    return _make


@pytest.fixture
def fake_claude(settings):
    """Claude answered by the fake provider (apps.aigen.providers): its calls recorded, its script set by a test."""
    from apps.aigen.providers import FakeProvider

    settings.AIGEN_PROVIDER = "fake"
    FakeProvider.reset()
    yield FakeProvider
    FakeProvider.reset()
