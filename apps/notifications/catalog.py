"""Every event type the platform emits: its module, default severity and, for an incident, the event that closes it.

The catalog is the contract between the modules and the Notification Center: `emit()` refuses an unknown type, and
the Preferences page is built from it. Adding an event is one line here plus the `emit()` call in the module.
"""

from dataclasses import dataclass

from .models import Severity

MODULES = {
    "monitoring": "Server Monitoring",
    "ssl": "SSL Monitoring",
    "domains": "Domain Lifecycle",
    "deploy": "Deployment Pipeline",
    "ai_generator": "AI Generator",
    "wayback": "Wayback",
    "link_placement": "Link Placement",
    "indexing": "Indexing",
    "publishing": "Publishing",
    "traffic": "Traffic",
    "redirects": "Redirects",
    "interlinking": "Internal Linking",
    "jobs": "Celery Jobs",
    "billing": "API / Billing",
    "system": "System",
}


@dataclass(frozen=True)
class EventType:
    key: str
    label: str
    severity: str
    # An incident stays open (one event, repeats only counted) until resolve() closes it with `recovery`.
    recovery: str = ""

    @property
    def module(self) -> str:
        return self.key.split(".", 1)[0]

    @property
    def incident(self) -> bool:
        return bool(self.recovery)


S = Severity
_TYPES = [
    EventType("monitoring.site_down", "Site is down", S.WARNING, recovery="monitoring.site_recovered"),
    EventType("monitoring.site_recovered", "Site is back up", S.SUCCESS),
    EventType(
        "monitoring.server_down", "All sites of a server are down", S.CRITICAL, recovery="monitoring.server_recovered"
    ),  # fmt: skip
    EventType("monitoring.server_recovered", "Server's sites are back up", S.SUCCESS),
    EventType(
        "monitoring.server_resources",
        "Server is short of disk or memory",
        S.WARNING,
        recovery="monitoring.server_resources_ok",
    ),  # fmt: skip
    EventType("monitoring.server_resources_ok", "Server's resources are back to normal", S.SUCCESS),
    EventType(
        "monitoring.server_insecure",
        "Server fails its security audit",
        S.CRITICAL,
        recovery="monitoring.server_secure",
    ),  # fmt: skip
    EventType("monitoring.server_secure", "Server passes its security audit again", S.SUCCESS),
    EventType("monitoring.site_failover", "Site moved off a dead server", S.WARNING),
    EventType("monitoring.failover_blocked", "Sites of a dead server cannot be moved", S.CRITICAL),
    EventType("ssl.expiring", "Certificate expires soon", S.WARNING, recovery="ssl.renewed"),
    EventType("ssl.renewed", "Certificate renewed", S.SUCCESS),
    EventType("indexing.deindexed", "Site dropped out of Google's index", S.CRITICAL, recovery="indexing.reindexed"),
    EventType("indexing.reindexed", "Site is back in Google's index", S.SUCCESS),
    EventType("indexing.not_indexed", "Live site not indexed yet", S.WARNING, recovery="indexing.first_indexed"),
    EventType("indexing.first_indexed", "Site is in Google's index", S.SUCCESS),
    EventType("indexing.dropped", "Indexed pages fell by half or more", S.WARNING),
    EventType("publishing.failed", "A post went wrong", S.WARNING, recovery="publishing.recovered"),
    EventType("publishing.recovered", "The post is fine again", S.SUCCESS),
    EventType("publishing.review_needed", "A post waits for review", S.INFO),
    EventType("publishing.published", "New posts are live", S.SUCCESS),
    EventType(
        "traffic.googlebot_gone", "Googlebot stopped visiting a site", S.WARNING, recovery="traffic.googlebot_back"
    ),  # fmt: skip
    EventType("traffic.googlebot_back", "Googlebot visits the site again", S.SUCCESS),
    EventType("traffic.zero", "A site's traffic dropped to zero", S.WARNING, recovery="traffic.recovered"),
    EventType("traffic.recovered", "The site has visitors again", S.SUCCESS),
    EventType("traffic.not_found_spike", "Many 404s on a site", S.WARNING),
    EventType(
        "traffic.search_engine_refused",
        "A verified search engine is turned away",
        S.WARNING,
        recovery="traffic.search_engine_served",
    ),  # fmt: skip
    EventType("traffic.search_engine_served", "The search engine gets the site again", S.SUCCESS),
    EventType(
        "traffic.collection_stale",
        "A server's traffic is not being collected",
        S.WARNING,
        recovery="traffic.collection_ok",
    ),  # fmt: skip
    EventType("traffic.collection_ok", "The server's traffic is collected again", S.SUCCESS),
    EventType("redirects.deploy_failed", "Redirect deployment failed", S.CRITICAL, recovery="redirects.deployed"),
    EventType("redirects.deployed", "Redirects deployed after a failure", S.SUCCESS),
    EventType("redirects.deploy_succeeded", "Redirects deployed", S.SUCCESS),
    EventType("redirects.loop", "Redirect loop detected", S.WARNING),
    EventType("redirects.verify_failed", "Redirect verification failed", S.WARNING),
    EventType("redirects.batch_completed", "Redirect batch completed", S.INFO),
    EventType("interlinking.run_failed", "Internal linking run failed", S.WARNING),
    EventType("domains.expiring", "Domains expire soon", S.WARNING),
    EventType("domains.purchased", "Domain purchased", S.SUCCESS),
    EventType("domains.renewed", "Domain renewed", S.SUCCESS),
    EventType(
        "domains.at_risk",
        "Domain at risk: hold, redemption, wrong delegation or expired",
        S.CRITICAL,
        recovery="domains.recovered",
    ),  # fmt: skip
    EventType("domains.recovered", "Domain is healthy again", S.SUCCESS),
    EventType("domains.sync_failed", "Registrar sync failed", S.WARNING, recovery="domains.sync_recovered"),
    EventType("domains.sync_recovered", "Registrar sync works again", S.SUCCESS),
    EventType("deploy.failed", "Deployment failed", S.CRITICAL, recovery="deploy.recovered"),
    EventType("deploy.recovered", "Deployment succeeded after a failure", S.SUCCESS),
    EventType("deploy.succeeded", "Deployment succeeded", S.SUCCESS),
    EventType("ai_generator.review_needed", "AI run waits for a review", S.INFO),
    EventType("ai_generator.draft_ready", "AI draft ready", S.INFO),
    EventType("ai_generator.deployed", "AI site deployed", S.SUCCESS),
    EventType("ai_generator.budget_paused", "AI run paused: budget", S.WARNING),
    EventType("ai_generator.failed", "AI run failed", S.CRITICAL),
    EventType("wayback.failed", "Wayback restore failed", S.WARNING, recovery="wayback.restored_after_failure"),
    EventType("wayback.restored_after_failure", "Wayback restore succeeded after a failure", S.SUCCESS),
    EventType("wayback.restored", "Wayback restore finished", S.SUCCESS),
    EventType("wayback.needs_review", "Restored site needs a manual review", S.WARNING),
    EventType("link_placement.ready_for_review", "Placement ready for review", S.INFO),
    EventType("link_placement.published", "Placement published", S.SUCCESS),
    EventType("link_placement.failed", "Placement failed", S.WARNING),
    EventType(
        "link_placement.verify_failed",
        "Published placement failed its live check",
        S.WARNING,
        recovery="link_placement.verify_recovered",
    ),  # fmt: skip
    EventType("link_placement.verify_recovered", "Placement passes its live check again", S.SUCCESS),
    EventType("jobs.failed", "Job failed", S.WARNING, recovery="jobs.recovered"),
    EventType("jobs.recovered", "Job succeeded after a failure", S.SUCCESS),
    EventType("billing.budget_exceeded", "Budget exhausted: purchase refused", S.CRITICAL),
    EventType("billing.sync_failed", "Hosting billing sync failed", S.WARNING, recovery="billing.sync_recovered"),
    EventType("billing.sync_recovered", "Hosting billing sync works again", S.SUCCESS),
    EventType("system.test", "Test notification", S.INFO),
    EventType("system.backup_missing", "No fresh database backup", S.CRITICAL, recovery="system.backup_ok"),
    EventType("system.backup_ok", "Database backups are fresh again", S.SUCCESS),
    EventType(
        "system.offsite_backup_missing",
        "No fresh backup off this host",
        S.CRITICAL,
        recovery="system.offsite_backup_ok",
    ),  # fmt: skip
    EventType("system.offsite_backup_ok", "Backups reach their copy off this host again", S.SUCCESS),
]
EVENT_TYPES: dict[str, EventType] = {t.key: t for t in _TYPES}
assert all(t.module in MODULES for t in _TYPES), "every event type belongs to a known module"
assert all(EVENT_TYPES.get(t.recovery) for t in _TYPES if t.recovery), "every recovery is a known event type"


def get(key: str) -> EventType:
    try:
        return EVENT_TYPES[key]
    except KeyError:
        raise ValueError(f"Unknown notification event type: {key}") from None


def as_choices() -> list[dict]:
    """For the Preferences page: modules with their event types."""
    return [
        {"module": m, "label": label,
         "events": [{"key": t.key, "label": t.label, "severity": t.severity, "incident": t.incident}
                    for t in _TYPES if t.module == m]}
        for m, label in MODULES.items()
    ]  # fmt: skip
