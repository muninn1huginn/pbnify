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


def test_telegram_failures_do_not_log_the_bot_token(db, settings, monkeypatch, caplog):
    import httpx

    from apps.notifications.channels import PermanentError, telegram
    from apps.notifications.models import NotificationChannelConfig

    settings.TELEGRAM_BOT_TOKEN = "123:SECRET"

    def post(url, **kw):
        return httpx.Response(401, request=httpx.Request("POST", url))

    monkeypatch.setattr(telegram.httpx, "post", post)
    with pytest.raises(PermanentError) as exc:
        telegram.call(NotificationChannelConfig.of("telegram"), "getMe")
    assert "SECRET" not in str(exc.value) and "SECRET" not in caplog.text and "token" in str(exc.value)


def test_remote_calls_return_results_and_raise_declared_errors(settings, monkeypatch):
    from celery.exceptions import TimeoutError as CeleryTimeout

    from apps.core import remote

    class Busy(Exception):
        pass

    @remote.remote_task(Busy)
    def work(x):
        if x == "busy":
            raise Busy("still running")
        if x == "boom":
            raise RuntimeError("unexpected")
        return {"got": x}

    settings.CELERY_TASK_ALWAYS_EAGER = True
    assert remote.call(work, "a", queue="deploy") == {"got": "a"}
    with pytest.raises(Busy, match="still running"):
        remote.call(work, "busy", queue="deploy")
    with pytest.raises(remote.RemoteFailed, match="RuntimeError: unexpected"):
        remote.call(work, "boom", queue="deploy")

    settings.CELERY_TASK_ALWAYS_EAGER = False  # through the broker: the queue is named, the wait is bounded
    sent = {}

    class Pending:
        def get(self, timeout):
            sent["timeout"] = timeout
            raise CeleryTimeout()

    monkeypatch.setattr(work, "apply_async", lambda args, queue: sent.update(args=args, queue=queue) or Pending())
    with pytest.raises(remote.RemoteFailed, match="deploy worker"):
        remote.call(work, "a", queue="deploy", timeout=5)
    assert sent == {"args": ("a",), "queue": "deploy", "timeout": 5}


def test_encryption_key_rotation(settings, db):
    from cryptography.fernet import Fernet
    from django.core.exceptions import ImproperlyConfigured
    from django.core.management import call_command
    from django.db import connection

    from apps.domains.models import Registrar

    def raw(pk):
        with connection.cursor() as c:
            c.execute(f"SELECT credentials FROM {Registrar._meta.db_table} WHERE id = %s", [pk])
            return c.fetchone()[0]

    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    settings.FIELD_ENCRYPTION_KEY = old
    reg = Registrar.objects.create(name="nc", api_type="namecheap", credentials={"api_key": "k-1"})
    Registrar.objects.create(name="empty", api_type="fake")
    before = raw(reg.pk)

    settings.FIELD_ENCRYPTION_KEY = f"{new},{old}"  # the new key first: both read, the new one writes
    assert Registrar.objects.get(pk=reg.pk).credentials == {"api_key": "k-1"}
    call_command("rotate_encryption_key", stdout=open("/dev/null", "w"))
    assert raw(reg.pk) != before and "k-1" not in raw(reg.pk)

    settings.FIELD_ENCRYPTION_KEY = new  # the old key dropped: everything still reads
    assert Registrar.objects.get(pk=reg.pk).credentials == {"api_key": "k-1"}
    assert Registrar.objects.get(name="empty").credentials == {}
    settings.FIELD_ENCRYPTION_KEY = old  # and the old key alone no longer can
    with pytest.raises(ImproperlyConfigured):
        Registrar.objects.get(pk=reg.pk)


def test_old_finished_jobs_are_purged_but_the_newest_of_each_kind_stays(make_site):
    from datetime import timedelta

    from django.utils import timezone

    from apps.core.jobs import create_job, purge_finished_jobs
    from apps.core.models import Job, JobStep

    site = make_site()
    long_ago = timezone.now() - timedelta(days=400)

    def job(kind, status, age_days):
        j = create_job(kind, site)
        when = timezone.now() - timedelta(days=age_days)
        Job.objects.filter(pk=j.pk).update(status=status, created_at=when, finished_at=when)
        return j.pk

    old = job("redeploy_site", "succeeded", 400)
    old_failed = job("redeploy_site", "failed", 300)
    newest_redeploy = job("redeploy_site", "succeeded", 1)
    only_launch = job("launch_site", "failed", 400)  # the newest (and only) launch: kept, however old
    stuck = create_job("move_site", site)  # never finished: untouched
    Job.objects.filter(pk=stuck.pk).update(status="waiting", created_at=long_ago)
    steps_before = JobStep.objects.filter(job_id__in=[old, old_failed]).count()
    assert steps_before > 0
    assert purge_finished_jobs(180) == 2
    assert set(Job.objects.values_list("pk", flat=True)) == {newest_redeploy, only_launch, stuck.pk}
    assert not JobStep.objects.filter(job_id__in=[old, old_failed]).exists()
    assert purge_finished_jobs(0) == 0, "0 keeps everything"


def test_each_provider_account_has_a_budget_of_its_own_and_its_own_pause(settings, monkeypatch):
    import httpx

    from apps.core import http
    from apps.dns.adapters import CloudflareDns

    settings.API_RATE_LIMITS = {"dns": 2}
    answers = {"a": 200, "b": 200}

    def cloudflare(request):
        token = request.headers["Authorization"].split()[-1]
        return httpx.Response(answers[token], json={"success": True, "result": {}}, headers={"retry-after": "30"})

    monkeypatch.setattr(http, "TRANSPORT_OVERRIDE", httpx.MockTransport(cloudflare))
    one = CloudflareDns(DnsProvider.objects.create(name="a", api_type="cloudflare", credentials={"api_token": "a"}))
    two = CloudflareDns(DnsProvider.objects.create(name="b", api_type="cloudflare", credentials={"api_token": "b"}))
    one._req("GET", "/zones")
    one._req("GET", "/zones")
    with pytest.raises(ratelimit.RateLimited, match=f"dns@{one.provider.pk}"):
        one._req("GET", "/zones")
    two._req("GET", "/zones")  # the first account's budget is spent, not the second's

    ratelimit.reset_memory()
    answers["a"] = 429
    one._req("GET", "/zones")  # answered 429
    with pytest.raises(ratelimit.RateLimited) as paused:
        one._req("GET", "/zones")
    assert 25 < paused.value.retry_after <= 30, "as long as the provider asked"
    two._req("GET", "/zones")
    two._req("GET", "/zones")


def test_the_demo_launches_again_and_two_sites_may_share_a_brand_name(settings, tmp_path):
    from django.core.management import call_command

    from apps.sites.models import BrandProfile

    call_command("launch_demo", "one.test", stdout=open(tmp_path / "out", "w"))
    call_command("launch_demo", "two.test", stdout=open(tmp_path / "out", "w"))
    call_command("launch_demo", "two.test", stdout=open(tmp_path / "out", "w"))  # again: nothing new
    assert sorted(BrandProfile.objects.values_list("slug", flat=True)) == ["lumiere-skin-notes", "lumiere-skin-notes-2"]
