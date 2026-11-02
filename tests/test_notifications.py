"""Notification Center: events from the modules, recipients, preferences, channels, retries, deduplication,
recovery, digest, escalation, security and the API."""

import io
from datetime import time, timedelta

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.jobs import create_job, register_pipeline, run_job
from apps.core.models import AuditLog, Job
from apps.core.signals import job_finished
from apps.infra.models import Server
from apps.notifications import delivery, events, maintenance, redact, tasks, telegram_link
from apps.notifications.channels import telegram
from apps.notifications.models import (
    Notification,
    NotificationChannelConfig,
    NotificationDelivery,
    NotificationEvent,
    NotificationPreference,
    NotificationProfile,
    NotificationSettings,
)
from apps.notifications.targets import absolute, safe_path
from apps.projects.models import Project, ProjectMember
from apps.sites.models import Site

pytestmark = pytest.mark.django_db
User = get_user_model()
D = NotificationDelivery.Status


class FakeTelegram:
    """The Bot API: records sendMessage, answers getMe/getUpdates; `script[chat_id]` holds the next answers (or
    errors) for messages to that chat."""

    def __init__(self):
        self.sent, self.updates, self.script, self.answers = [], [], {}, []

    def __call__(self, url, json=None, timeout=None):
        method = url.rsplit("/", 1)[1]
        request = httpx.Request("POST", url)
        steps = self.script.get(str((json or {}).get("chat_id")))
        if steps and method == "sendMessage":
            step = steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return httpx.Response(step[0], json=step[1], request=request)
        if method == "sendMessage":
            self.sent.append(json)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}}, request=request)
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "pbnify_bot"}}, request=request)
        if method == "getUpdates":
            updates = [u for u in self.updates if u["update_id"] >= (json or {}).get("offset", 0)]
            return httpx.Response(200, json={"ok": True, "result": updates}, request=request)
        if method in ("answerCallbackQuery", "editMessageReplyMarkup"):
            self.answers.append((method, json))
            return httpx.Response(200, json={"ok": True, "result": True}, request=request)
        raise AssertionError(method)


@pytest.fixture
def tg(monkeypatch):
    fake = FakeTelegram()
    monkeypatch.setattr(telegram.httpx, "post", fake)
    return fake


@pytest.fixture(autouse=True)
def channels(db, settings):
    settings.NOTIFICATIONS_EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PLATFORM_URL = "https://pbnify.test"
    cache.clear()
    NotificationChannelConfig.objects.create(channel_type="telegram", enabled=True,
                                             encrypted_credentials={"bot_token": "123456:" + "A" * 35},
                                             options={"bot_username": "pbnify_bot"})  # fmt: skip
    NotificationChannelConfig.objects.create(
        channel_type="email", enabled=True, options={"host": "smtp.test", "port": 587, "from_email": "pb@pbnify.test"}
    )


@pytest.fixture
def admin():
    user = User.objects.create_superuser("root", "root@pbnify.test", "pw-12345")
    profile = NotificationProfile.of(user)
    profile.telegram_chat_id = "1001"
    profile.save()
    return user


@pytest.fixture
def owner(admin):
    user = User.objects.create_user("olga", "olga@pbnify.test", "pw-12345", is_staff=True)
    NotificationProfile.objects.filter(user=user).delete()
    profile = NotificationProfile.of(user)
    profile.telegram_chat_id = "2002"
    profile.save()
    return user


@pytest.fixture
def site(make_site, owner):
    site = make_site("glow.test")
    project = Project.objects.create(name="Olga's", owner=owner)
    site.domain.project = project
    site.domain.save()
    return site


@pytest.fixture
def stranger():
    return User.objects.create_user("sam", "sam@pbnify.test", "pw-12345", is_staff=True)


@pytest.fixture
def commit(django_capture_on_commit_callbacks):
    """Run what the code queues on commit (dispatch, deliveries), as a real commit would."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


def api(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


def mine(user):
    return Notification.objects.filter(recipient=user)


# --- events and recipients ------------------------------------------------------------------------------------------
def test_a_module_event_reaches_the_people_who_may_see_the_object(site, admin, owner, stranger, tg, commit):
    member = User.objects.create_user("mia", "mia@pbnify.test", "pw", is_staff=True)
    ProjectMember.objects.create(project=site.domain.project, user=member)
    from apps.monitoring.alerts import open_alert

    with commit():
        alert = open_alert(f"site:{site.pk}:down", "Site glow.test is down", ["glow.test"],
                           event_type="monitoring.site_down", obj=site)  # fmt: skip
    event = NotificationEvent.objects.get()
    assert alert.notified and event.event_type == "monitoring.site_down" and event.source_module == "monitoring"
    assert event.target_url == f"/sites/{site.pk}" and event.object_type == "sites.site"
    assert set(event.notifications.values_list("recipient__username", flat=True)) == {"root", "olga", "mia"}
    assert not mine(stranger).exists()
    # Warning: Telegram by default for those who linked it, email only for Critical
    assert sorted(m["chat_id"] for m in tg.sent) == ["1001", "2002"] and mail.outbox == []
    assert f"https://pbnify.test/sites/{site.pk}" in tg.sent[0]["text"]


def test_platform_wide_objects_go_to_admins_only(fakes, admin, owner, tg, commit):
    server = Server.objects.create(provider=fakes["hosting"], name="node-1", status=Server.Status.ACTIVE)
    with commit():
        events.emit("monitoring.server_resources", obj=server, message="Disk 95% full")
    assert list(NotificationEvent.objects.get().notifications.values_list("recipient", flat=True)) == [admin.pk]
    assert NotificationEvent.objects.get().target_url == "/servers"


def test_unknown_event_type_is_a_programming_error_and_failures_never_reach_the_caller(site, monkeypatch):
    with pytest.raises(ValueError):
        events.emit("nope.nothing", obj=site)
    monkeypatch.setattr(events, "_record", lambda *a, **k: 1 / 0)
    assert events.emit("deploy.failed", obj=site) is None  # logged, not raised


# --- deduplication, grouping, recovery ------------------------------------------------------------------------------
def test_a_failing_job_is_one_incident_and_its_success_recovers_it(site, admin, owner, tg, commit):
    job = create_job("redeploy_site", site)
    job.status, job.error = Job.Status.FAILED, "health check failed"
    for _ in range(3):  # the same job failing on every retry
        with commit():
            job_finished.send(sender=Job, job=job)
    incident = NotificationEvent.objects.get(event_type="deploy.failed")
    assert incident.occurrences == 3 and incident.is_open and incident.severity == "critical"
    assert mine(owner).count() == 1 and len([m for m in tg.sent if m["chat_id"] == "2002"]) == 1
    assert mail.outbox == [] or {m.to[0] for m in mail.outbox} <= {"root@pbnify.test", "olga@pbnify.test"}
    sent_before = len(tg.sent)
    job.status = Job.Status.SUCCEEDED
    with commit():
        job_finished.send(sender=Job, job=job)
    incident.refresh_from_db()
    recovery = NotificationEvent.objects.get(event_type="deploy.recovered")
    assert incident.resolved_at and recovery.recovers == incident and recovery.severity == "success"
    assert set(recovery.notifications.values_list("recipient", flat=True)) == {admin.pk, owner.pk}
    assert not NotificationEvent.objects.filter(event_type="deploy.succeeded").exists(), "the recovery says it"
    assert len(tg.sent) == sent_before, "Success is below the Telegram default (Warning)"
    with commit():  # it fails again: a new incident
        job.status = Job.Status.FAILED
        job_finished.send(sender=Job, job=job)
    assert NotificationEvent.objects.filter(event_type="deploy.failed").count() == 2


def test_a_launch_that_works_ends_a_failed_redeploy_of_the_same_site(site, admin, owner, commit):
    failed = create_job("redeploy_site", site)
    failed.status, failed.error = Job.Status.FAILED, "The migrated site has no approved build"
    with commit():
        job_finished.send(sender=Job, job=failed)
    dns = create_job("change_dns", site)
    dns.status = Job.Status.SUCCEEDED
    with commit():
        job_finished.send(sender=Job, job=dns)
    assert NotificationEvent.objects.get(event_type="deploy.failed").is_open, "DNS alone does not put the site out"
    launch = create_job("launch_site", site)
    launch.status = Job.Status.SUCCEEDED
    with commit():
        job_finished.send(sender=Job, job=launch)
    assert not NotificationEvent.objects.get(event_type="deploy.failed").is_open
    assert NotificationEvent.objects.filter(event_type="deploy.recovered").count() == 1


def test_a_failure_its_module_reported_is_not_told_again_as_a_failed_job(site, commit):
    from apps.interlinking.models import LinkRun

    run = LinkRun.objects.create(site=site, kind=LinkRun.Kind.ANALYZE, status=LinkRun.Status.FAILED)
    linking = create_job("internal_linking", run)
    redirects = create_job("redirects_deploy", site)
    with commit():
        events.emit("redirects.deploy_failed", obj=site, dedup_key=f"redirects.deploy:site:{site.pk}")
    for job in (linking, redirects):
        job.status = Job.Status.FAILED
        with commit():
            job_finished.send(sender=Job, job=job)
    assert not NotificationEvent.objects.filter(event_type="jobs.failed").exists()
    waited = create_job("internal_linking", LinkRun.objects.create(site=site, kind=LinkRun.Kind.APPLY))
    waited.status = Job.Status.FAILED  # its wait ran out of retries: the run never got to say it
    with commit():
        job_finished.send(sender=Job, job=waited)
    assert NotificationEvent.objects.filter(event_type="jobs.failed").count() == 1


def test_repeats_inside_the_window_are_grouped_and_surface_again(site, owner, commit):
    with commit():
        events.emit("ai_generator.draft_ready", obj=site, dedup_key="draft:1")
    n = mine(owner).get()
    n.read_at = timezone.now()
    n.save()
    with commit():
        events.emit("ai_generator.draft_ready", obj=site, dedup_key="draft:1")
    n.refresh_from_db()
    assert NotificationEvent.objects.get().occurrences == 2 and n.read_at is None and mine(owner).count() == 1
    NotificationEvent.objects.update(created_at=timezone.now() - timedelta(hours=2))  # outside the window
    with commit():
        events.emit("ai_generator.draft_ready", obj=site, dedup_key="draft:1")
    assert NotificationEvent.objects.count() == 2


def test_monitoring_opens_and_closes_incidents(site, fakes, admin, owner, tg, commit, monkeypatch):
    from apps.monitoring import tasks as monitoring

    server = Server.objects.create(provider=fakes["hosting"], name="node-1", status=Server.Status.ACTIVE)
    other = Site.objects.create(domain=site.domain.__class__.objects.create(name="two.test",
                                registrar=fakes["registrar"], project=site.domain.project), template=site.template,
                                server=server, status=Site.Status.LIVE)  # fmt: skip
    Site.objects.filter(pk=site.pk).update(server=server, status=Site.Status.LIVE)
    state = {"glow.test": False}
    monkeypatch.setattr(monitoring, "probe", lambda s, read_cert=True: {
        "ok": state.get(s.domain.name, True), "status_code": 200, "problems": [], "ssl_days_left": 60,
        "checked_at": timezone.now().isoformat()})  # fmt: skip
    for _ in range(2):
        with commit():
            monitoring.check_all_sites()
    down = NotificationEvent.objects.get(event_type="monitoring.site_down")
    assert down.occurrences == 2 and down.object_id == str(site.pk) and other.pk
    state["glow.test"] = True
    with commit():
        monitoring.check_all_sites()
    down.refresh_from_db()
    assert down.resolved_at and NotificationEvent.objects.filter(event_type="monitoring.site_recovered").exists()


def test_closing_an_alert_by_hand_closes_its_incident(site, admin, commit):
    from apps.monitoring.alerts import open_alert
    from apps.monitoring.models import Alert

    with commit():
        open_alert(f"site:{site.pk}:down", "down", ["glow.test"], event_type="monitoring.site_down", obj=site)
        r = api(admin).post(f"/api/monitoring/alerts/{Alert.objects.get().pk}/resolve/")
    assert r.status_code == 200 and NotificationEvent.objects.get(event_type="monitoring.site_down").resolved_at


# --- preferences, quiet hours, digest -------------------------------------------------------------------------------
def test_preferences_decide_the_channels(site, owner, tg, commit):
    NotificationPreference.objects.create(user=owner, event_type="deploy.*", channel="telegram",
                                          minimum_severity="critical")  # fmt: skip
    NotificationPreference.objects.create(user=owner, event_type="*", channel="email", minimum_severity="info")
    NotificationPreference.objects.create(user=owner, event_type="wayback.needs_review", channel="in_app",
                                          enabled=False)  # fmt: skip
    with commit():
        events.emit("deploy.succeeded", obj=site)  # success: email (info+), not Telegram (critical only)
        events.emit("wayback.needs_review", obj=site)  # warning: no bell, Telegram by default, email
    owner_msgs = [m for m in tg.sent if m["chat_id"] == "2002"]
    assert len(owner_msgs) == 1 and "needs a manual review" in owner_msgs[0]["text"]
    assert sorted(m.subject for m in mail.outbox if m.to == ["olga@pbnify.test"]) == [
        "[PBNify] Deployment succeeded: glow.test",
        "[PBNify] Restored site needs a manual review: glow.test",
    ]
    hidden = mine(owner).get(event__event_type="wayback.needs_review")
    assert hidden.in_app is False
    assert [n["event_type"] for n in api(owner).get("/api/notifications/").json()["results"]] == ["deploy.succeeded"]


def test_quiet_hours_hold_all_but_critical_and_the_digest_collects(site, owner, tg, commit, monkeypatch):
    profile = NotificationProfile.of(owner)
    now = timezone.localtime()
    profile.quiet_start = (now - timedelta(hours=1)).time().replace(second=0, microsecond=0)
    profile.quiet_end = (now + timedelta(hours=1)).time().replace(second=0, microsecond=0)
    profile.save()
    with commit():
        events.emit("wayback.needs_review", obj=site)
        events.emit("deploy.failed", obj=site, dedup_key="x")
    held = NotificationDelivery.objects.get(
        notification__recipient=owner, notification__event__event_type="wayback.needs_review"
    )
    assert held.status == D.SCHEDULED and held.next_attempt_at > timezone.now()
    assert [m["text"].split("\n")[:2] for m in tg.sent if m["chat_id"] == "2002"] == [
        ["🔴 <b>CRITICAL</b> · Deployment Pipeline", "<b>Deployment failed: glow.test</b>"]
    ]
    # the end of the quiet hours: the sweep sends what was held
    NotificationDelivery.objects.filter(pk=held.pk).update(next_attempt_at=timezone.now() - timedelta(seconds=5))
    tasks.sweep_task()
    held.refresh_from_db()
    assert held.status == D.SENT

    profile.quiet_start = profile.quiet_end = None
    profile.digest_hour = timezone.localtime().hour
    profile.save()
    NotificationPreference.objects.create(user=owner, event_type="*", channel="telegram", mode="digest")
    with commit():
        events.emit("link_placement.failed", obj=site, dedup_key="a")
        events.emit("link_placement.failed", obj=site, dedup_key="b", title="Second placement failed")
    assert NotificationDelivery.objects.filter(status=D.DIGEST).count() == 2
    before = len(tg.sent)
    assert delivery.send_digests() == 1
    assert len(tg.sent) == before + 1 and "daily digest: 2 notification(s)" in tg.sent[-1]["text"]
    assert not NotificationDelivery.objects.filter(status=D.DIGEST).exists()


def test_the_hourly_cap_moves_the_rest_to_the_digest(site, owner, tg, commit):
    cfg = NotificationSettings.current()
    cfg.max_per_user_hour = 2
    cfg.save()
    with commit():
        for i in range(4):
            events.emit("link_placement.failed", obj=site, dedup_key=f"p{i}")
    statuses = list(NotificationDelivery.objects.filter(notification__recipient=owner, channel="telegram")
                    .order_by("pk").values_list("status", flat=True))  # fmt: skip
    assert statuses == [D.SENT, D.SENT, D.DIGEST, D.DIGEST]


# --- channels: independence, retries, dead letters, idempotency -----------------------------------------------------
def test_channels_fail_independently_retry_with_backoff_and_end_as_dead_letters(site, admin, owner, tg, commit):
    NotificationPreference.objects.create(user=owner, event_type="*", channel="email", minimum_severity="warning")
    tg.script["2002"] = [(502, {"ok": False, "description": "Bad Gateway"})]
    with commit():
        events.emit("link_placement.failed", obj=site)
    tg_delivery = NotificationDelivery.objects.get(notification__recipient=owner, channel="telegram")
    assert tg_delivery.status == D.RETRYING and tg_delivery.attempts == 1 and "502" in tg_delivery.last_error
    assert 25 <= (tg_delivery.next_attempt_at - timezone.now()).total_seconds() <= 35
    assert NotificationDelivery.objects.get(notification__recipient=owner, channel="email").status == D.SENT
    assert [m.to for m in mail.outbox] == [["olga@pbnify.test"]]
    # Telegram's own rate limit: the wait it names, not counted as an attempt
    NotificationDelivery.objects.filter(pk=tg_delivery.pk).update(next_attempt_at=None)
    tg.script["2002"] = [(429, {"ok": False, "parameters": {"retry_after": 7}})]
    assert delivery.deliver(tg_delivery.pk) == delivery.Outcome(D.RETRYING, 7.0)
    tg_delivery.refresh_from_db()
    assert tg_delivery.attempts == 1
    # down for good: dead letter after max_attempts
    cfg = NotificationSettings.current()
    cfg.max_attempts = 3
    cfg.save()
    from apps.core import ratelimit

    ratelimit.reset_memory()
    tg.script["2002"] = [httpx.ConnectError("down"), httpx.ConnectError("down")]
    for _ in range(2):
        NotificationDelivery.objects.filter(pk=tg_delivery.pk).update(next_attempt_at=None)
        delivery.deliver(tg_delivery.pk)
    tg_delivery.refresh_from_db()
    assert tg_delivery.status == D.DEAD and tg_delivery.attempts == 3 and "gave up" in tg_delivery.last_error
    # the admin sends it again: audited, delivered
    r = api(admin).post("/api/notifications/deliveries/resend/", {"ids": [tg_delivery.pk]}, format="json")
    tg_delivery.refresh_from_db()
    assert r.json()["queued"] == [tg_delivery.pk] and tg_delivery.status == D.SENT
    assert AuditLog.objects.filter(details__action="notification_resent").exists()
    assert api(owner).post("/api/notifications/deliveries/resend/", {"ids": [tg_delivery.pk]}).status_code == 403


def test_a_permanent_refusal_is_a_dead_letter_at_once(site, owner, tg, commit):
    tg.script["2002"] = [(403, {"ok": False, "description": "Forbidden: bot was blocked by the user"})]
    with commit():
        events.emit("link_placement.failed", obj=site)
    d = NotificationDelivery.objects.get(notification__recipient=owner, channel="telegram")
    assert d.status == D.DEAD and "blocked" in d.last_error


def test_retries_and_repeated_dispatch_never_duplicate(site, owner, tg, commit):
    with commit():
        event = events.emit("link_placement.failed", obj=site)
    d = NotificationDelivery.objects.get(notification__recipient=owner, channel="telegram")
    sent = len(tg.sent)
    assert delivery.deliver(d.pk).status == D.SENT  # a redelivered task
    tasks.dispatch_event_task(event.pk)  # a second dispatch (sweep and on-commit racing)
    tasks.sweep_task()
    assert len(tg.sent) == sent and NotificationDelivery.objects.count() == 2 and Notification.objects.count() == 2


@register_pipeline("notify_test")
def notify_test_steps():
    return [("work", lambda ctx: {"done": True})]


def test_a_dead_channel_never_affects_the_job(site, owner, tg, commit, monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("telegram is down")

    monkeypatch.setattr(telegram.httpx, "post", down)
    monkeypatch.setattr("apps.notifications.channels.email.EmailMultiAlternatives.send", down)
    job = create_job("redeploy_site", site)
    job.status, job.error = Job.Status.FAILED, "boom"
    with commit():
        job_finished.send(sender=Job, job=job)  # deliveries fail inside the fan-out...
    assert NotificationDelivery.objects.filter(status=D.RETRYING).exists()
    job2 = create_job("notify_test", site)
    with commit():
        assert run_job(job2.pk).status == Job.Status.SUCCEEDED  # ...and the job runs as ever


def test_the_outbox_relays_events_whose_dispatch_was_lost(site, owner, tg):
    event = events.emit("link_placement.failed", obj=site)  # on-commit never ran (as if the broker were down)
    assert event.dispatched_at is None and not Notification.objects.exists()
    NotificationEvent.objects.update(created_at=timezone.now() - timedelta(minutes=1))
    assert tasks.sweep_task()["relayed"] == 1
    event.refresh_from_db()
    assert event.dispatched_at and mine(owner).exists() and tg.sent


def test_an_event_rolled_back_with_its_operation_is_never_sent(site, owner, tg):
    from django.db import transaction

    with pytest.raises(RuntimeError), transaction.atomic():
        events.emit("link_placement.failed", obj=site)
        raise RuntimeError("the operation failed")
    assert not NotificationEvent.objects.exists()


# --- escalation -----------------------------------------------------------------------------------------------------
def test_unacknowledged_critical_incidents_escalate_to_admins_once(site, admin, owner, tg, commit):
    NotificationPreference.objects.create(user=admin, event_type="*", channel="telegram", enabled=False)
    with commit():
        events.emit("deploy.failed", obj=site)
    assert not [m for m in tg.sent if m["chat_id"] == "1001"], "the admin muted Telegram"
    assert tasks.sweep_task()["escalated"] == 0, "not yet"
    NotificationEvent.objects.update(created_at=timezone.now() - timedelta(minutes=31))
    assert tasks.sweep_task()["escalated"] == 1
    escalation = [m for m in tg.sent if m["chat_id"] == "1001"]
    assert len(escalation) == 1 and "ESCALATION" in escalation[0]["text"]
    assert tasks.sweep_task()["escalated"] == 0, "once"


def test_acknowledging_stops_the_escalation(site, admin, owner, tg, commit):
    with commit():
        events.emit("deploy.failed", obj=site)
    n = mine(owner).get()
    r = api(owner).post(f"/api/notifications/{n.pk}/acknowledge/")
    assert r.status_code == 200 and r.json()["acknowledged_at"] and not r.json()["needs_ack"]
    NotificationEvent.objects.update(created_at=timezone.now() - timedelta(hours=1))
    assert tasks.sweep_task()["escalated"] == 0
    assert AuditLog.objects.filter(details__action="notification_acknowledged", actor=owner).exists()


# --- security -------------------------------------------------------------------------------------------------------
def test_secrets_and_addresses_never_leave_in_a_message(site, owner, tg, commit):
    leak = ("Claude said sk-ant-api03-abcdefghijklmnop to olga@pbnify.test; bot 123456789:" + "B" * 35
            + " password=hunter2 https://user:pw@registrar.example/api"
            + " Authorization: Bearer abc.def.ghi123")  # fmt: skip
    with commit():
        events.emit("link_placement.failed", obj=site, message=leak, metadata={"api_key": "k", "nested": {"token": 1},
                                                                                "ok": "x"})  # fmt: skip
    event = NotificationEvent.objects.get()
    for secret in ("sk-ant-api03", "olga@pbnify", "B" * 35, "hunter2", "user:pw", "abc.def.ghi123"):
        assert secret not in event.message and secret not in tg.sent[0]["text"], secret
    assert event.metadata == {"api_key": "***", "nested": {"token": "***"}, "ok": "x"}
    assert redact.text("o***@pbnify.test") == "o***@pbnify.test"


@pytest.mark.parametrize("url", ["https://evil.test/", "//evil.test", "/\\evil.test", "javascript:alert(1)",
                                 "sites/1", "/sites/1\n//evil.test"])  # fmt: skip
def test_links_only_lead_inside_pbnify(url):
    assert safe_path(url) == "" and absolute(url) == ""


def test_an_outside_link_from_a_module_is_dropped(site, owner, commit):
    with commit():
        events.emit("link_placement.failed", obj=site, target_url="https://evil.test/")
    assert api(owner).get("/api/notifications/").json()["results"][0]["target_url"] == f"/sites/{site.pk}"
    assert safe_path("/link-placement?placement=3") == "/link-placement?placement=3"


def test_people_see_and_change_only_their_own(site, admin, owner, stranger, tg, commit):
    with commit():
        events.emit("deploy.failed", obj=site)
    theirs = mine(owner).get()
    s = api(stranger)
    assert s.get("/api/notifications/").json()["count"] == 0
    assert s.get("/api/notifications/deliveries/").json()["count"] == 0
    assert s.post(f"/api/notifications/{theirs.pk}/acknowledge/").status_code == 404
    s.post("/api/notifications/read/", {"ids": [theirs.pk]}, format="json")
    theirs.refresh_from_db()
    assert theirs.read_at is None
    assert api(owner).get("/api/notifications/deliveries/").json()["count"] == 2  # own: Telegram and email
    assert api(admin).get("/api/notifications/deliveries/").json()["count"] == 4  # everyone's
    assert s.get("/api/notifications/channels/").status_code == 403


# --- the API the UI uses --------------------------------------------------------------------------------------------
def test_bell_list_filters_read_and_pagination(site, owner, commit):
    with commit():
        for i in range(30):
            events.emit("link_placement.ready_for_review", obj=site, dedup_key=f"r{i}", title=f"Ready {i}")
        events.emit("deploy.failed", obj=site)
    c = api(owner)
    count = c.get("/api/notifications/unread-count/").json()
    assert count["unread"] == 31 and count["critical"] == 1 and len(count["latest"]) == 8
    page = c.get("/api/notifications/?page=2").json()
    assert page["count"] == 31 and len(page["results"]) == 6
    assert c.get("/api/notifications/?severity=critical").json()["count"] == 1
    assert c.get("/api/notifications/?module=link_placement").json()["count"] == 30
    assert c.get("/api/notifications/?status=unacknowledged").json()["count"] == 1
    first = c.get("/api/notifications/").json()["results"][0]
    assert first["event_type"] == "deploy.failed" and first["needs_ack"] and first["target_url"] == f"/sites/{site.pk}"
    c.post("/api/notifications/read/", {"ids": [first["id"]]}, format="json")
    assert c.get("/api/notifications/unread-count/").json()["unread"] == 30
    assert c.get("/api/notifications/?status=read").json()["count"] == 1
    assert (
        c.post(f"/api/notifications/{mine(owner).exclude(pk=first['id']).first().pk}/acknowledge/").status_code == 400
    )
    c.post("/api/notifications/read/", {"all": True}, format="json")
    assert c.get("/api/notifications/unread-count/").json()["unread"] == 0


def test_preferences_api_checks_everything_before_saving(owner):
    c = api(owner)
    good = {
        "rules": [
            {"event_type": "deploy.*", "channel": "telegram", "minimum_severity": "critical"},
            {"event_type": "*", "channel": "email", "enabled": False},
        ],
        "profile": {"quiet_start": "22:00", "quiet_end": "07:30", "digest_hour": 8, "email": "o@pbnify.test"},
    }
    r = c.put("/api/notifications/preferences/", good, format="json")
    assert r.status_code == 200 and len(r.json()["rules"]) == 2 and r.json()["profile"]["quiet_end"] == "07:30"
    for bad in ({"rules": [{"event_type": "nope.*", "channel": "email"}]},
                {"rules": [{"event_type": "*", "channel": "in_app", "mode": "digest"}]},
                {"rules": [{"event_type": "*", "channel": "fax"}]},
                {"profile": {"quiet_start": "22:00"}}, {"profile": {"email": "not-an-address"}}):  # fmt: skip
        assert c.put("/api/notifications/preferences/", bad, format="json").status_code == 400, bad
    assert NotificationPreference.objects.filter(user=owner).count() == 2, "a refused request changes nothing"
    assert NotificationProfile.of(owner).quiet_start == time(22, 0)


def test_channels_are_configured_by_admins_and_secrets_never_come_back(admin, tg):
    c = api(admin)
    r = c.put("/api/notifications/channels/telegram/", {"bot_token": "654321:" + "Z" * 35, "enabled": True},
              format="json")  # fmt: skip
    tele = next(ch for ch in r.json() if ch["channel"] == "telegram")
    assert (
        tele["bot_username"] == "pbnify_bot" and tele["token_hint"] == "654321:…ZZZZ" and "Z" * 35 not in str(r.json())
    )
    r = c.put("/api/notifications/channels/email/", {"host": "smtp.pbnify.test", "port": 465, "use_ssl": True,
              "use_tls": False, "from_email": "pb@pbnify.test", "password": "s3cret"}, format="json")  # fmt: skip
    smtp = next(ch for ch in r.json() if ch["channel"] == "email")
    assert smtp["password_set"] and "s3cret" not in str(r.json())
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT encrypted_credentials FROM notifications_notificationchannelconfig")
        assert all("s3cret" not in row[0] for row in cursor.fetchall()), "encrypted at rest"
    assert c.put("/api/notifications/channels/email/", {"use_tls": True}, format="json").status_code == 400
    assert AuditLog.objects.filter(details__action="notification_channel_updated").count() == 2
    assert c.post("/api/notifications/channels/email/check/").json()["last_check"]["ok"] is True


def test_linking_telegram_binds_only_the_private_chat_that_sent_the_code(owner, tg):
    profile = NotificationProfile.of(owner)
    profile.telegram_chat_id = ""
    profile.save()
    c = api(owner)
    link = c.post("/api/notifications/telegram/link/").json()["url"]
    assert link.startswith("https://t.me/pbnify_bot?start=")
    code = link.split("start=")[1]
    assert code not in str(NotificationProfile.objects.filter(user=owner).values().first()), "only a hash is kept"
    tg.updates = [
        {"update_id": 5, "message": {"text": "/start wrong", "chat": {"id": 1, "type": "private"}}},
        {"update_id": 6, "message": {"text": f"/start {code}", "chat": {"id": -9, "type": "group"}}},
        {
            "update_id": 7,
            "message": {
                "text": f"/start {code}",
                "chat": {"id": 777, "type": "private"},
                "from": {"username": "olga_tg"},
            },
        },  # fmt: skip
    ]
    profile_out = c.post("/api/notifications/telegram/link/check/").json()
    assert profile_out["telegram_linked"] and profile_out["telegram_username"] == "olga_tg"
    assert NotificationProfile.of(owner).telegram_chat_id == "777" and tg.sent[-1]["chat_id"] == 777
    assert NotificationChannelConfig.of("telegram").options["update_offset"] == 8
    other = User.objects.create_user("eve", password="pw", is_staff=True)
    tg.updates.append({"update_id": 8, "message": {"text": f"/start {code}", "chat": {"id": 888, "type": "private"}}})
    api(other).post("/api/notifications/telegram/link/")
    api(other).post("/api/notifications/telegram/link/check/")
    assert NotificationProfile.of(other).telegram_chat_id == "", "a code works once"
    assert c.delete("/api/notifications/telegram/link/").json()["telegram_linked"] is False


def test_test_message_goes_through_the_whole_pipeline(owner, tg, django_capture_on_commit_callbacks):
    c = api(owner)
    with django_capture_on_commit_callbacks(execute=True):
        r = c.post("/api/notifications/test/", {"channels": ["in_app", "telegram", "email"]}, format="json")
    assert r.status_code == 202
    assert tg.sent[-1]["chat_id"] == "2002" and mail.outbox[-1].to == ["olga@pbnify.test"]
    assert c.get("/api/notifications/").json()["results"][0]["event_type"] == "system.test"
    assert {d["status"] for d in c.get("/api/notifications/deliveries/").json()["results"]} == {"sent"}
    assert c.post("/api/notifications/test/", {"channels": ["telegram"]}, format="json").status_code == 429


def test_settings_and_retention(admin, site, owner, commit):
    c = api(admin)
    assert c.put("/api/notifications/settings/", {"retention_days": 30, "public_url": "ftp://x"},
                 format="json").status_code == 400  # fmt: skip
    assert c.put("/api/notifications/settings/", {"retention_days": 30}, format="json").json()["retention_days"] == 30
    with commit():
        events.emit("link_placement.failed", obj=site)
        events.emit("deploy.failed", obj=site)  # an open incident is kept whatever its age
    NotificationEvent.objects.update(created_at=timezone.now() - timedelta(days=31))
    assert maintenance.purge() > 0
    assert list(NotificationEvent.objects.values_list("event_type", flat=True)) == ["deploy.failed"]


# --- every connected module emits its events ------------------------------------------------------------------------
def test_each_connected_module_reports_its_own_events(site, fakes, admin, owner, commit, monkeypatch):
    from decimal import Decimal

    from apps.aigen.models import GenerationRun, GenerationSpec
    from apps.core.models import ApiQuota
    from apps.core.paid import PaidOperationBlocked
    from apps.costs.charges import ensure_budget
    from apps.domains import sync
    from apps.infra import billing, resources
    from apps.linkplacement.models import Acceptor, AnchorPlan, Placement

    with commit():
        # AI Generator: the run's state machine
        spec = GenerationSpec.objects.create(site=site, owner=owner, brand_name="B", topic="t")
        run = GenerationRun.objects.create(site=site, spec=spec, idempotency_key="k", snapshot={"spec": {}})
        run.transition(GenerationRun.Status.FAILED, error="Claude refused")
        # Link Placement: the placement's status
        placement = Placement.objects.create(
            plan=AnchorPlan.objects.create(name="P", created_by=owner), donor_site=site, anchor_text="shop",
            acceptor=Acceptor.objects.create(name="Shop", target_url="https://shop.example.com/"),
            placement_type="homepage", created_by=owner)  # fmt: skip
        placement.set_status(Placement.Status.READY_FOR_REVIEW)
        # API / Billing: a refused purchase, a failing billing sync
        ApiQuota.objects.create(bucket="domains", monthly_limit=Decimal("5"))
        with pytest.raises(PaidOperationBlocked):
            ensure_budget("domains", Decimal("10"))
        monkeypatch.setattr(fakes["hosting"].__class__, "adapter",
                            lambda self: type("A", (), {"billing": lambda s: {}["api_token"]})())  # fmt: skip
        billing.sync_provider(fakes["hosting"])
        # Domain lifecycle: a failing registrar sync
        monkeypatch.setattr(fakes["registrar"].__class__, "adapter",
                            lambda self: type("A", (), {"portfolio": lambda s: 1 / 0})())  # fmt: skip
        sync.sync_registrar(fakes["registrar"])
        # Server Monitoring: resources
        server = Server.objects.create(provider=fakes["hosting"], name="node-1", status=Server.Status.ACTIVE)
        monkeypatch.setattr(resources, "snapshot", lambda s: {"ok": False, "warnings": ["Disk 97% full"]})
        resources.collect(server)
    got = dict(NotificationEvent.objects.values_list("event_type", "source_module"))
    assert got == {
        "ai_generator.failed": "ai_generator", "link_placement.ready_for_review": "link_placement",
        "billing.budget_exceeded": "billing", "billing.sync_failed": "billing", "domains.sync_failed": "domains",
        "monitoring.server_resources": "monitoring",
    }  # fmt: skip
    ai = NotificationEvent.objects.get(event_type="ai_generator.failed")
    assert ai.message == "Claude refused" and ai.target_url == f"/sites/{site.pk}?tab=ai"
    assert mine(owner).filter(event__event_type="link_placement.ready_for_review").exists()
    assert not mine(owner).filter(event__source_module="billing").exists(), "platform-wide: admins only"
    with commit():
        monkeypatch.setattr(resources, "snapshot", lambda s: {"ok": True, "warnings": []})
        resources.collect(server)
    assert NotificationEvent.objects.filter(event_type="monitoring.server_resources_ok").exists()


def test_a_dead_server_reaches_everyone_whose_site_is_on_it(site, fakes, admin, owner, stranger, commit, monkeypatch):
    from apps.monitoring import tasks as monitoring

    server = Server.objects.create(provider=fakes["hosting"], name="node-1", status=Server.Status.ACTIVE)
    Site.objects.filter(pk=site.pk).update(server=server, status=Site.Status.LIVE)
    monkeypatch.setattr(
        monitoring,
        "probe",
        lambda s, read_cert=True: {
            "ok": False,
            "status_code": 502,
            "problems": ["HTTP 502"],
            "checked_at": timezone.now().isoformat(),
        },
    )
    with commit():
        monitoring.check_all_sites()
    event = NotificationEvent.objects.get(event_type="monitoring.server_down")
    assert set(event.notifications.values_list("recipient", flat=True)) == {admin.pk, owner.pk}
    assert event.target_url == "/monitoring", "a page operators can open too (Servers is for admins)"


def test_a_missing_or_empty_database_backup_is_a_critical_incident(admin, settings, tmp_path, commit):
    import os

    from apps.monitoring.tasks import check_backups

    settings.BACKUP_DIR = str(tmp_path)
    (tmp_path / "pbnify-2026-10-21.dump").write_bytes(b"")  # what a failed pg_dump left
    with commit():
        assert check_backups()["ok"] is False
    incident = NotificationEvent.objects.get(event_type="system.backup_missing")
    assert incident.severity == "critical" and "all empty" in incident.message
    assert list(incident.notifications.values_list("recipient", flat=True)) == [admin.pk], "admins only"
    with commit():
        check_backups()  # still missing: the same incident, counted
    incident.refresh_from_db()
    assert incident.occurrences == 2
    stale = tmp_path / "pbnify-2026-10-20.dump"
    stale.write_bytes(b"PGDMP")
    os.utime(stale, (time_now := timezone.now().timestamp() - 30 * 3600, time_now))
    with commit():
        assert "30 h old" in check_backups()["why"]
    (tmp_path / "pbnify-2026-10-23.dump").write_bytes(b"PGDMP")
    with commit():
        assert check_backups()["ok"] is True
    incident.refresh_from_db()
    assert incident.resolved_at and NotificationEvent.objects.filter(event_type="system.backup_ok").exists()
    settings.BACKUP_DIR = str(tmp_path / "absent")
    assert check_backups() == {"checked": False}


def test_the_copy_off_this_host_is_watched_unset_stale_and_unchecked(admin, settings, tmp_path, commit):
    import json

    from apps.monitoring.tasks import check_backups

    settings.BACKUP_DIR = str(tmp_path)
    (tmp_path / "pbnify-2026-10-29.dump").write_bytes(b"PGDMP")
    assert check_backups()["offsite"] == {"checked": False}, "no backup-offsite service here: nothing said"

    def state(**fields):
        (tmp_path / "offsite.json").write_text(json.dumps({"configured": True, "error": "", **fields}))

    def iso(hours_ago):
        return (timezone.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")

    events.emit("system.offsite_backup_missing", dedup_key="offsite-backups", title="from before")
    (tmp_path / "offsite.json").write_text(json.dumps({"configured": False}))
    with commit():
        assert "not set up" in check_backups()["offsite"]["why"]
    still_open = NotificationEvent.objects.filter(event_type="system.offsite_backup_missing", resolved_at__isnull=True)
    assert not still_open.exists(), "not set up: never notified"
    assert not NotificationEvent.objects.filter(event_type="system.offsite_backup_ok").exists(), "closed quietly"
    state(last_ok=iso(40), verified_at=iso(40), error="repository: connection refused")
    with commit():
        why = check_backups()["offsite"]["why"]
    incident = NotificationEvent.objects.get(event_type="system.offsite_backup_missing", resolved_at__isnull=True)
    assert "40 h old: repository: connection refused" in why and incident.severity == "critical", "set up, failing"
    state(last_ok=iso(2), verified_at=iso(24 * 9))
    with commit():
        assert "not been checked for 9 days" in check_backups()["offsite"]["why"]
    state(last_ok=iso(2), verified_at=iso(30), dump="pbnify-2026-10-29.dump")
    with commit():
        assert check_backups()["offsite"] == {"checked": True, "ok": True, "copied": "pbnify-2026-10-29.dump"}
    incident.refresh_from_db()
    assert incident.resolved_at and NotificationEvent.objects.filter(event_type="system.offsite_backup_ok").exists()


# --- Telegram: buttons, mutes, the daily report ------------------------------------------------------------------
def press(tg, chat_id: str, data: str, update_id: int):
    tg.updates.append({"update_id": update_id, "callback_query": {
        "id": f"q{update_id}", "data": data, "from": {"id": int(chat_id)},
        "message": {"message_id": 7, "chat": {"id": int(chat_id)}}}})  # fmt: skip
    return telegram_link.poll()


def test_an_older_messages_buttons_act_only_for_its_recipient_and_new_ones_have_none(site, owner, tg, commit):
    from apps.notifications import telegram_link  # noqa: F401 - the poller the buttons come through

    with commit():
        events.emit("deploy.failed", obj=site, message="health check failed")
    sent = next(m for m in tg.sent if m["chat_id"] == "2002")
    n = mine(owner).get()
    assert "reply_markup" not in sent, "no buttons: the link is in the text"
    assert sent["parse_mode"] == "HTML" and "<blockquote>health check failed</blockquote>" in sent["text"]
    assert f'<a href="https://pbnify.test/sites/{site.pk}">' in sent["text"]

    assert press(tg, "1001", f"ack:{n.pk}", 1) == 0, "the admin's chat cannot press Olga's"
    n.refresh_from_db()
    assert n.awaiting_ack and tg.answers[-1][1]["text"].startswith("Not your notification")
    assert press(tg, "2002", f"ack:{n.pk}", 2) == 1
    n.refresh_from_db()
    assert not n.awaiting_ack and n.acknowledged_at and n.read_at
    edit = next(a for m, a in tg.answers if m == "editMessageReplyMarkup")
    assert [b["callback_data"] for b in edit["reply_markup"]["inline_keyboard"][0]] == [f"mute:{n.pk}"], (
        "the pressed button leaves the row, and read goes with the acknowledgement"
    )
    assert AuditLog.objects.filter(details__action="notification_acknowledged").exists()


def test_mute_silences_the_event_type_on_telegram_but_not_critical_nor_the_bell(site, owner, tg, commit):
    with commit():
        events.emit("redirects.loop", obj=site)  # warning: Telegram by default
    n = mine(owner).get()
    assert press(tg, "2002", f"mute:{n.pk}", 1) == 1
    before = len([m for m in tg.sent if m["chat_id"] == "2002"])
    with commit():
        events.emit("redirects.loop", obj=site, dedup_key="another loop")
    assert len([m for m in tg.sent if m["chat_id"] == "2002"]) == before, "muted: no Telegram"
    assert mine(owner).count() == 2, "the bell still has it"
    with commit():
        events.emit("redirects.loop", obj=site, dedup_key="a third", severity="critical")
    assert len([m for m in tg.sent if m["chat_id"] == "2002"]) == before + 1, "Critical comes through"
    prefs = api(owner).get("/api/notifications/preferences/").json()
    assert [m["event_type"] for m in prefs["mutes"]] == ["redirects.loop"]
    r = api(owner).delete(f"/api/notifications/mutes/{prefs['mutes'][0]['id']}/")
    assert r.status_code == 200 and r.json()["mutes"] == []


def test_the_daily_report_goes_once_a_day_at_the_digest_hour(site, owner, tg, commit):
    from datetime import datetime

    from apps.notifications import delivery

    with commit():
        events.emit("deploy.failed", obj=site, message="health check failed")
        events.emit("redirects.loop", obj=site)
    NotificationProfile.objects.filter(user=owner).update(digest_hour=9)
    tz = timezone.get_current_timezone()
    early = timezone.make_aware(datetime.combine(timezone.localdate(), time(8, 0)), tz)
    late = early + timedelta(hours=2)
    assert delivery.send_daily_reports(early) == 0, "before the person's hour"
    sent = len(tg.sent)
    assert delivery.send_daily_reports(late) >= 1
    report = [m for m in tg.sent[sent:] if m["chat_id"] == "2002"][0]["text"]
    assert "the last 24 h" in report and "Still open: 1" in report and "Deployment failed" in report
    assert delivery.send_daily_reports(late + timedelta(minutes=15)) == 0, "once a day"
    NotificationProfile.objects.filter(user=owner).update(daily_report=False, daily_report_sent_on=None)
    sent = len(tg.sent)
    delivery.send_daily_reports(late)
    assert not [m for m in tg.sent[sent:] if m["chat_id"] == "2002"], "switched off"


def test_samples_of_every_type_go_to_ones_chat_and_nothing_is_stored(owner, tg, monkeypatch):
    from django.core.management import call_command

    from apps.notifications import catalog
    from apps.notifications.management.commands import notification_samples
    from apps.notifications.models import NotificationEvent

    monkeypatch.setattr(notification_samples.time, "sleep", lambda s: None)
    monkeypatch.setattr(notification_samples, "PAUSE", 0)
    call_command("notification_samples", "olga", stdout=io.StringIO())
    texts = [m["text"] for m in tg.sent if m["chat_id"] == "2002"]
    assert len(texts) == len(catalog.EVENT_TYPES) + 3, "every type, an escalation, a digest, the daily report"
    assert any("<b>CRITICAL</b>" in t for t in texts) and "ESCALATION" in texts[-3] and "the last 24 h" in texts[-1]
    assert not NotificationEvent.objects.exists(), "made up: no incident opens"
    tg.sent.clear()
    call_command("notification_samples", "olga", only="traffic", stdout=io.StringIO())
    assert len(tg.sent) == len([k for k in catalog.EVENT_TYPES if k.startswith("traffic.")])


def test_a_message_escapes_what_the_event_says_and_the_email_says_the_same(site, owner, tg, commit):
    with commit():
        events.emit("deploy.failed", obj=site, message="<b>boom</b> & <a href='x'>")
    sent = [m for m in tg.sent if m["chat_id"] == "2002"]
    assert len(sent) == 1
    assert "&lt;b&gt;boom&lt;/b&gt; &amp; &lt;a href='x'&gt;" in sent[0]["text"], "escaped, not markup"
    assert f'<a href="https://pbnify.test/sites/{site.pk}">' in sent[0]["text"]
    email = next(m for m in mail.outbox if "olga" in m.to[0])
    assert "<b>boom</b> & <a href='x'>" in email.body and "Open in PBNify → https://pbnify.test" in email.body
    assert "&lt;b&gt;boom" in email.alternatives[0][0] and "#deploy #failed" in email.body


# --- who gets what over Telegram: projects and rights -----------------------------------------------------------------
@pytest.fixture
def rival(make_site):
    """Another operator with a project and a site of their own, and Telegram linked."""
    user = User.objects.create_user("rita", "rita@pbnify.test", "pw-12345", is_staff=True)
    profile = NotificationProfile.of(user)
    profile.telegram_chat_id = "4004"
    profile.save()
    site = make_site("other.test")
    site.domain.project = Project.objects.create(name="Rita's", owner=user)
    site.domain.save()
    return user


def _member(project, name="mia", chat="3003"):
    user = User.objects.create_user(name, f"{name}@pbnify.test", "pw", is_staff=True)
    ProjectMember.objects.create(project=project, user=user)
    profile = NotificationProfile.of(user)
    profile.telegram_chat_id = chat
    profile.save()
    return user


def test_every_kind_of_project_object_reaches_its_project_over_telegram_and_no_other(site, admin, owner, rival, tg,
                                                                                    commit):  # fmt: skip
    from apps.linkplacement.models import Acceptor, AnchorPlan, Placement

    _member(site.domain.project)
    plan = AnchorPlan.objects.create(name="P", created_by=owner)
    placement = Placement.objects.create(plan=plan, acceptor=Acceptor.objects.create(
        name="Shop", target_url="https://shop.example/"), donor_site=site, anchor_text="shop",
        placement_type="homepage", created_by=owner)  # fmt: skip
    objects = {
        "site": site,
        "domain": site.domain,
        "job on the site": create_job("redeploy_site", site),
        "placement": placement,
        "job on the placement": create_job("link_placement_verify", placement),
    }
    for what, obj in objects.items():
        tg.sent.clear()
        with commit():
            events.emit("deploy.failed", obj=obj, severity="warning", dedup_key=f"matrix:{what}")
        assert sorted(m["chat_id"] for m in tg.sent) == ["1001", "2002", "3003"], what  # not Rita's 4004


def test_access_lost_before_a_waiting_message_goes_out_stops_it(site, admin, owner, tg):
    from apps.notifications.dispatch import dispatch

    member = _member(site.domain.project)
    NotificationPreference.objects.create(user=member, event_type="*", channel="telegram", enabled=True,
                                          minimum_severity="info", mode="digest")  # fmt: skip
    event = events.emit("deploy.failed", obj=site, severity="warning")
    ready = dispatch(event.pk)  # admin and owner now, the member's waits for the digest
    ProjectMember.objects.filter(user=member).delete()  # taken off the project meanwhile
    User.objects.filter(pk=owner.pk).update(is_active=False)  # and the owner's account switched off
    outcomes = {NotificationDelivery.objects.get(pk=d).notification.recipient.username: delivery.deliver(d).status
                for d in ready}  # fmt: skip
    assert outcomes == {"root": "sent", "olga": "skipped"}
    delivery.send_digests(now=timezone.now() + timedelta(hours=26))
    assert [m["chat_id"] for m in tg.sent] == ["1001"]
    waiting = NotificationDelivery.objects.get(notification__recipient=member)
    assert waiting.status == "skipped" and "no longer" in waiting.last_error


def test_operators_hear_of_their_own_expiring_domains_only(site, admin, owner, rival, tg, commit):
    from apps.domains.models import Domain
    from apps.monitoring.tasks import check_domain_expiry

    soon = timezone.localdate() + timedelta(days=5)
    Domain.objects.filter(name__in=["glow.test", "other.test"]).update(status=Domain.Status.LIVE, expires_at=soon,
                                                                       auto_renew=False)  # fmt: skip
    with commit():
        check_domain_expiry()
    got = {}
    for m in tg.sent:
        got.setdefault(m["chat_id"], []).append(m["text"])
    olga, rita = " ".join(got["2002"]), " ".join(got["4004"])
    assert "glow.test" in olga and "other.test" not in olga
    assert "other.test" in rita and "glow.test" not in rita
    assert "glow.test" in " ".join(got["1001"]) and "other.test" in " ".join(got["1001"]), "admins: all of them"
