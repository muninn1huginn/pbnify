"""Turn the access log on for every deployed site: one Crawler Access rollout (docs/TRAFFIC.md, section 5).

The sites' snippets now always carry the log, so every site whose server has the old one is "pending" in
Crawler Access; this applies them the way any policy change is applied: a canary server, then waves, each
site checked as a visitor and as a search engine and put back if it fails.
"""

from django.core.management.base import BaseCommand

from apps.crawlers.services import pending_site_ids, start_rollout


class Command(BaseCommand):
    help = "Apply the sites whose Caddy snippet lacks the access log (a Crawler Access rollout)"

    def handle(self, *args, **options):
        ids = pending_site_ids()
        if not ids:
            self.stdout.write("Every deployed site is up to date.")
            return
        rollout = start_rollout(ids, "Traffic: the access log on every site")
        self.stdout.write(
            f"Rollout #{rollout.pk}: {len(ids)} sites, status {rollout.status} (Crawler Access → Rollouts)."
        )
