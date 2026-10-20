import pytest
from django.urls import reverse

from apps.domains.models import Domain
from apps.sites.models import Site
from apps.wayback import cdx
from apps.wayback.models import WaybackSnapshotPlan

from .fake_archive import FakeArchive

pytestmark = pytest.mark.django_db


@pytest.fixture
def archive(settings, tmp_path):
    settings.WAYBACK_ROOT = tmp_path / "wayback"
    settings.WAYBACK_MAX_BROKEN_LINKS = 0.5
    cdx.TRANSPORT_OVERRIDE = FakeArchive().transport()
    yield
    cdx.TRANSPORT_OVERRIDE = None


def test_operator_flow_in_admin(archive, fakes, admin_client):
    domain = Domain.objects.create(name="glow.test", registrar=fakes["registrar"], source=Domain.Source.OWNED)
    site = Site.objects.create(domain=domain, kind=Site.Kind.WAYBACK)
    # 1. operator creates the plan with a manual timestamp
    resp = admin_client.post(reverse("admin:wayback_waybacksnapshotplan_add"), {
        "site": site.pk, "source_host": "glow.test", "target_timestamp": "20160301",
        "timestamp_set_manually": "on", "rights_status": "unverified", "review_status": "pending",
        "outbound_links": "remove",
        "selection_report": "{}", "cdx_stats": "{}", "quality_report": "{}",
    })  # fmt: skip
    assert resp.status_code == 302, resp.content[:2000]
    plan = WaybackSnapshotPlan.objects.get(site=site)
    changelist = reverse("admin:wayback_waybacksnapshotplan_changelist")
    # 2. restore without rights is refused
    admin_client.post(changelist, {"action": "restore", "_selected_action": [plan.pk]})
    assert not plan.files.exists()
    # 3. verify rights in the change form
    resp = admin_client.post(reverse("admin:wayback_waybacksnapshotplan_change", args=[plan.pk]), {
        "site": site.pk, "source_host": "glow.test", "target_timestamp": "20160301",
        "timestamp_set_manually": "on", "rights_status": "verified", "rights_basis": "own_content",
        "rights_evidence": "company archive", "review_status": "pending", "outbound_links": "remove",
    })  # fmt: skip
    assert resp.status_code == 302, resp.content[:2000]
    plan.refresh_from_db()
    assert plan.rights_ok and plan.approved_by is not None
    # 4. restore
    admin_client.post(changelist, {"action": "restore", "_selected_action": [plan.pk]})
    plan.refresh_from_db()
    assert plan.cutoff_timestamp == "20160302000000"
    assert plan.files.filter(status="saved").count() >= 5
    assert plan.review_status == "passed"
