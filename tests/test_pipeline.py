from decimal import Decimal

import pytest

from apps.builder.look import Look
from apps.core.jobs import create_job, reset_step, run_job
from apps.core.models import AuditLog, Job
from apps.core.paid import PaidOperationBlocked, ensure_paid_allowed
from apps.deploy.services import rollback
from apps.dns.models import DnsRecord
from apps.domains.adapters import FakeRegistrar
from apps.domains.models import Domain
from apps.infra.models import Server
from apps.sites.models import Site

pytestmark = pytest.mark.django_db


def launch(site):
    job = create_job("launch_site", site)
    result = run_job(job.pk)
    job.refresh_from_db()
    site.refresh_from_db()
    return job, result


def test_launch_end_to_end(make_site, settings):
    site = make_site()
    job, result = launch(site)
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert site.status == Site.Status.LIVE
    assert site.domain.status == Domain.Status.LIVE
    assert DnsRecord.objects.filter(domain=site.domain).count() == 2
    current = settings.LOCAL_DEPLOY_ROOT / site.server.name / "sites" / "glow.test" / "current"
    assert (current / "index.html").is_file()
    look = Look.for_site(site)
    assert (current / look.slugs["privacy"] / "index.html").is_file()
    assert not (current / look.slugs["contacts"]).exists(), "no contacts provided -> page must not be invented"
    assert AuditLog.objects.filter(kind=AuditLog.Kind.PURCHASE).count() == 1


def test_rerun_does_not_buy_twice_or_duplicate_resources(make_site):
    site = make_site()
    launch(site)
    job2 = create_job("launch_site", site)
    assert run_job(job2.pk).status == Job.Status.SUCCEEDED
    assert AuditLog.objects.filter(kind=AuditLog.Kind.PURCHASE).count() == 1
    assert Server.objects.count() == 1
    assert DnsRecord.objects.count() == 2


def test_crash_after_purchase_is_logged_once(make_site):
    site = make_site()
    FakeRegistrar(site.domain.registrar).register(site.domain.name, max_price=Decimal("10"))  # bought, then crash
    launch(site)
    assert AuditLog.objects.filter(kind=AuditLog.Kind.PURCHASE).count() == 1


def test_active_job_is_reused(make_site):
    site = make_site()
    assert create_job("launch_site", site).pk == create_job("launch_site", site).pk


def test_unapproved_brand_blocks_launch(make_site):
    site = make_site(approved=False)
    job, result = launch(site)
    assert result.status == Job.Status.FAILED
    assert "not approved" in job.error
    assert not AuditLog.objects.filter(kind=AuditLog.Kind.PURCHASE).exists()


def test_unapproved_domain_is_not_bought(make_site):
    site = make_site(status=Domain.Status.CANDIDATE)
    job, result = launch(site)
    assert result.status == Job.Status.FAILED
    assert FakeRegistrar._owned == {}


def test_domain_already_in_the_registrar_account_launches_without_buying(make_site):
    from apps.domains.adapters import DomainInfo

    site = make_site(name="mine.test", status=Domain.Status.CANDIDATE)
    FakeRegistrar._owned["mine.test"] = DomainInfo(True, None, ["ns1.old.test", "ns2.old.test"], None)
    try:
        job, result = launch(site)
    finally:
        FakeRegistrar._owned.pop("mine.test", None)
    assert result.status == Job.Status.SUCCEEDED, job.error
    assert site.domain.status != Domain.Status.CANDIDATE
    assert not AuditLog.objects.filter(kind=AuditLog.Kind.PURCHASE).exists()


def test_retry_failed_step(make_site):
    site = make_site(approved=False)
    job, _ = launch(site)
    site.brand.approval_status = "approved"
    site.brand.save()
    reset_step(job)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED
    assert job.steps.get(name="validate").attempts == 2


def test_placement_respects_capacity(make_site):
    sites = [make_site(f"s{i}.test") for i in range(5)]
    for s in sites:
        launch(s)
    counts = sorted(Server.objects.with_load().values_list("site_count", flat=True))
    assert counts == [1, 2, 2]  # capacity=2 -> 3 servers


def test_real_provider_blocked_without_flags(fakes, settings):
    registrar = fakes["registrar"]
    registrar.api_type = "namecheap"
    with pytest.raises(PaidOperationBlocked):
        ensure_paid_allowed(registrar, "test")
    settings.PAID_OPERATIONS_ENABLED = True
    with pytest.raises(PaidOperationBlocked):
        ensure_paid_allowed(registrar, "test")
    registrar.paid_operations_enabled = True
    ensure_paid_allowed(registrar, "test")


def test_redeploy_and_rollback(make_site):
    site = make_site()
    launch(site)
    first = site.current_release
    job = create_job("redeploy_site", site)
    assert run_job(job.pk).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    assert site.current_release != first
    assert rollback(site) == first


def test_a_redeploy_keeps_the_time_of_files_that_did_not_change(make_site, settings):
    """Last-Modified is when a file last changed, not the deploy's time, and not one second for every file."""
    import os

    site = make_site()
    launch(site)
    live = settings.LOCAL_DEPLOY_ROOT / site.server.name / "sites" / site.domain.name / "current"
    files = [p for p in live.rglob("*") if p.is_file()]
    assert len({int(p.stat().st_mtime) for p in files}) > 1, "written one by one"
    page = next(p for p in files if p.name == "index.html")
    os.utime(page, (1_600_000_000, 1_600_000_000))  # as if it had been there since 2020
    build = settings.BUILD_ROOT / site.domain.name / site.current_release / page.relative_to(live)
    os.utime(build, (1_600_000_000, 1_600_000_000))
    assert run_job(create_job("redeploy_site", site).pk).status == Job.Status.SUCCEEDED
    site.refresh_from_db()
    assert (live / page.relative_to(live)).stat().st_mtime == 1_600_000_000


def _cut_short(job, step: str, *, ago_s: float = 3600, queue: str = "provisioning"):
    """A worker killed in the middle of `step`."""
    from datetime import timedelta

    from django.utils import timezone

    from apps.core.models import JobStep

    Job.objects.filter(pk=job.pk).update(status=Job.Status.RUNNING, queue=queue,
                                         heartbeat_at=timezone.now() - timedelta(seconds=ago_s))  # fmt: skip
    for s in job.steps.order_by("order"):
        if s.name == step:
            break
        s.status = JobStep.Status.DONE
        s.save(update_fields=["status"])
    job.steps.filter(name=step).update(status=JobStep.Status.RUNNING)


def test_a_job_its_worker_lost_resumes_from_the_step_it_was_on(make_site, django_capture_on_commit_callbacks):
    from django.utils import timezone

    from apps.core.jobs import reap_stale_jobs
    from apps.core.models import JobStep

    site = make_site()
    job = create_job("launch_site", site)
    _cut_short(job, "validate")
    fresh = create_job("redeploy_site", make_site("fresh.test"))
    Job.objects.filter(pk=fresh.pk).update(status=Job.Status.RUNNING, heartbeat_at=timezone.now())

    with django_capture_on_commit_callbacks(execute=False) as sent:
        assert reap_stale_jobs(stale_after=900) == [], "resumed, not failed"
    job.refresh_from_db()
    assert job.status == Job.Status.PENDING and job.params["resumes"] == 1
    assert job.steps.get(name="validate").status == JobStep.Status.PENDING
    assert "resumed from validate (1/3)" in job.log
    assert Job.objects.get(pk=fresh.pk).status == Job.Status.RUNNING, "live job untouched"
    for callback in sent:
        callback()  # eager: the resumed job runs to the end
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED and job.queue == "provisioning"


def test_a_step_that_may_have_spent_money_is_left_to_a_person_and_resumes_have_an_end(make_site):
    from apps.core.jobs import MAX_RESUMES, reap_stale_jobs

    job = create_job("launch_site", make_site())
    _cut_short(job, "assign_server")  # it may have ordered a VPS
    assert reap_stale_jobs(stale_after=900) == [job.pk]
    job.refresh_from_db()
    assert job.status == Job.Status.FAILED and "assign_server is not repeated by itself" in job.error

    again = create_job("redeploy_site", make_site("again.test"), params={"resumes": MAX_RESUMES})
    _cut_short(again, "build_and_upload")
    assert reap_stale_jobs(stale_after=900) == [again.pk]
    assert f"resumed {MAX_RESUMES} times already" in Job.objects.get(pk=again.pk).error


def test_a_starting_worker_takes_back_the_jobs_of_its_queues_at_once(make_site, django_capture_on_commit_callbacks):
    from types import SimpleNamespace

    from apps.core.tasks import take_back_interrupted_jobs

    mine = create_job("redeploy_site", make_site())
    other = create_job("redeploy_site", make_site("other.test"))
    _cut_short(mine, "build_and_upload", ago_s=5, queue="deploy")  # a heartbeat seconds old: the deploy just now
    _cut_short(other, "build_and_upload", ago_s=5, queue="wayback")
    worker = SimpleNamespace(task_consumer=SimpleNamespace(queues=[SimpleNamespace(name="deploy")]))
    with django_capture_on_commit_callbacks(execute=False):
        take_back_interrupted_jobs(worker)
    assert Job.objects.get(pk=mine.pk).status == Job.Status.PENDING
    assert Job.objects.get(pk=other.pk).status == Job.Status.RUNNING, "another queue's worker may be running it"


def test_a_job_keeps_its_queue_and_a_retry_goes_there_again(make_site, monkeypatch, settings):
    from apps.core import tasks

    job = create_job("aigen_run", make_site())
    sent = []
    settings.CELERY_TASK_ALWAYS_EAGER = False
    monkeypatch.setattr(tasks.run_job_task, "apply_async", lambda args, queue: sent.append((args[0], queue)))
    tasks.enqueue_job(job, queue="generation")
    assert Job.objects.get(pk=job.pk).queue == "generation" and sent == [(job.pk, "generation")]


def test_second_delivery_waits_for_the_running_worker(make_site, settings):
    from datetime import timedelta

    from django.utils import timezone

    from apps.core.models import JobStep

    settings.JOB_STALE_AFTER = 900
    site = make_site()
    job = create_job("launch_site", site)
    # A worker is in the middle of a step and heartbeating; the broker hands the same message to another one.
    Job.objects.filter(pk=job.pk).update(status=Job.Status.RUNNING, heartbeat_at=timezone.now() - timedelta(minutes=5))
    job.steps.filter(name="validate").update(status=JobStep.Status.RUNNING, attempts=1)

    result = run_job(job.pk)
    assert result.status == Job.Status.RUNNING
    assert 600 < result.retry_in < 660, "looks again once the first worker would count as lost"
    assert job.steps.get(name="validate").attempts == 1, "the step is not run a second time"

    # The first worker went silent: the second delivery resumes the job.
    Job.objects.filter(pk=job.pk).update(heartbeat_at=timezone.now() - timedelta(minutes=20))
    assert run_job(job.pk).status == Job.Status.SUCCEEDED


def test_dev_runner_retries_waiting_jobs(make_site):
    from datetime import timedelta

    from django.utils import timezone

    from apps.core import devrunner

    site = make_site()
    job = create_job("launch_site", site)
    Job.objects.filter(pk=job.pk).update(status=Job.Status.WAITING)
    assert devrunner.due_jobs() == []  # just went waiting: give the transient problem a minute
    Job.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(minutes=2))
    assert devrunner.run_due_once() == [job.pk]
    job.refresh_from_db()
    assert job.status == Job.Status.SUCCEEDED
