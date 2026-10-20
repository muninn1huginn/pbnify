import time

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from apps.core.jobs import create_job, run_job
from apps.core.models import Job
from apps.domains.models import Domain, Registrar
from apps.sites.models import Site
from apps.wayback.models import WaybackSnapshotPlan
from apps.wayback.services import ensure_plan


class Command(BaseCommand):
    help = (
        "Trial restore of a list of domains through the regular wayback_restore pipeline (no deploy). "
        "Rights are confirmed explicitly: --basis, --evidence and --approver are required."
    )

    def add_arguments(self, parser):
        parser.add_argument("domains", nargs="+")
        parser.add_argument("--basis", required=True, choices=WaybackSnapshotPlan.RightsBasis.values)
        parser.add_argument("--evidence", required=True)
        parser.add_argument("--approver", required=True, help="User confirming the rights")
        parser.add_argument("--max-waits", type=int, default=30)

    def handle(self, *args, domains, basis, evidence, approver, max_waits, **opts):
        user = get_user_model().objects.filter(username=approver).first()
        if user is None:
            raise CommandError(f"User {approver} does not exist")
        call_command("seed_fake", verbosity=0)
        registrar = Registrar.objects.get(api_type="fake")
        rows = []
        for name in domains:
            domain, _ = Domain.objects.get_or_create(
                name=name, defaults={"registrar": registrar, "source": Domain.Source.OWNED}
            )
            site, _ = Site.objects.get_or_create(domain=domain, defaults={"kind": Site.Kind.WAYBACK})
            plan = ensure_plan(site)
            if not plan.rights_ok:
                plan.verify_rights(user, basis, evidence)
            job = create_job("wayback_restore", site, user=user)
            started = time.monotonic()
            for _ in range(max_waits):
                result = run_job(job.pk)
                if result.retry_in is None:
                    break
                self.stdout.write(
                    f"  {name}: waiting {result.retry_in:.0f}s ({job.steps.filter(status='pending').first()})"
                )
                time.sleep(min(result.retry_in, 300))
            job.refresh_from_db()
            plan.refresh_from_db()
            summary = plan.quality_report.get("summary", {})
            failed = job.steps.filter(status="failed").first()
            rows.append(
                {
                    "domain": name,
                    "ok": job.status == Job.Status.SUCCEEDED,
                    "failed_step": failed.name if failed else "",
                    "error": job.error.splitlines()[0][:110] if job.error else "",
                    "target": plan.target_timestamp,
                    "cutoff": plan.cutoff_timestamp or "—",
                    "pages": f"{summary.get('pages_restored', 0)}/{summary.get('pages_total', 0)}",
                    "assets_missing": f"{summary.get('assets_missing', 0)}/{summary.get('assets_total', 0)}",
                    "broken": summary.get("broken_links_pct"),
                    "score": summary.get("score"),
                    "review": plan.review_status,
                    "seconds": int(time.monotonic() - started),
                }
            )
            r = rows[-1]
            self.stdout.write(
                f"{'OK ' if r['ok'] else 'FAIL'} {name:24} snap={r['target']} cutoff={r['cutoff']} pages={r['pages']} "
                f"assets_missing={r['assets_missing']} broken%={r['broken']} score={r['score']} {r['review']} "
                f"{r['seconds']}s {r['failed_step']} {r['error']}"
            )
        ok = sum(r["ok"] for r in rows)
        self.stdout.write(self.style.SUCCESS(f"\nRestored without manual edits: {ok} of {len(rows)}"))
