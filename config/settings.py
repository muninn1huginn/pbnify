"""Django settings for the PBNify platform (internal identifiers keep the original name "pbonica").

All environment-specific values come from environment variables; see .env.example.
"""

import json
import os
import sys
from decimal import Decimal
from pathlib import Path

import dj_database_url
from celery.schedules import crontab
from kombu import Queue

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.environ.get(name, default).split(",") if item.strip()]


DEV_SECRET_KEY = "dev-insecure-secret-key-change-me"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", DEV_SECRET_KEY)
DEBUG = env_bool("DJANGO_DEBUG", False)
TESTING = "pytest" in sys.modules
if not DEBUG and not TESTING and SECRET_KEY in (DEV_SECRET_KEY, "change-me", ""):
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY: the default key would let anyone forge sessions")
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")
# The console's public name when it is reached through Cloudflare Tunnel (docs/CONSOLE_TUNNEL.md), besides its own
# address (DJANGO_ALLOWED_HOSTS, the one deploy.sh sets): https://<this> is allowed, trusted for CSRF, and the
# address links in messages use.
PUBLIC_HOST = os.environ.get("PBNIFY_PUBLIC_HOST", "").strip().lower()
if PUBLIC_HOST:
    ALLOWED_HOSTS = [*ALLOWED_HOSTS, PUBLIC_HOST]
    CSRF_TRUSTED_ORIGINS = [*CSRF_TRUSTED_ORIGINS, f"https://{PUBLIC_HOST}"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.core",
    "apps.domains",
    "apps.dns",
    "apps.infra",
    "apps.sites",
    "apps.builder",
    "apps.deploy",
    "apps.pipeline",
    "apps.monitoring",
    "apps.wayback",
    "apps.projects",
    "apps.ai",
    "apps.aigen",
    "apps.seo",
    "apps.crawlers",
    "apps.linkplacement",
    "apps.notifications",
    "apps.costs",
    "apps.cms",
    "apps.indexing",
    "apps.publishing",
    "apps.redirects",
    "apps.interlinking",
    "apps.traffic",
    "apps.migration",
    "apps.aieditor",
    "apps.visualeditor",
    "rest_framework",
    "apps.api",
]

MIDDLEWARE = [
    "apps.core.middleware.HealthMiddleware",  # first: the proxy's and the deploy's /healthz, nothing else runs
    "django.middleware.security.SecurityMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    # before the session and the CSRF check: a request from outside the allowlist (or through the tunnel without
    # Cloudflare Access) is turned away before anything reads the database
    "apps.core.middleware.IPAllowlistMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.middleware.SecondFactorMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Dev default: SQLite inside the data dir (var/), production uses DATABASE_URL (PostgreSQL).
DATA_DIR = Path(os.environ.get("PBNIFY_DATA_DIR") or os.environ.get("PBONICA_DATA_DIR") or BASE_DIR / "var")
DATABASES = {
    "default": dj_database_url.config(
        default=os.environ.get("DATABASE_URL", f"sqlite:///{DATA_DIR / 'db.sqlite3'}"),
        conn_max_age=60,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Europe/Kyiv"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Security ---------------------------------------------------------------
# Key for encrypting secrets stored in the DB (Fernet, urlsafe base64, 32 bytes).
FIELD_ENCRYPTION_KEY = os.environ.get("FIELD_ENCRYPTION_KEY", "")
# The whole platform (admin, API, SPA, previews) is reachable only from these networks
# (empty = no restriction, dev only).
ADMIN_IP_ALLOWLIST = env_list("ADMIN_IP_ALLOWLIST")
# Reverse proxies in front of the app (CIDRs). A request from one of them is attributed to the client it names in
# X-Forwarded-For, and its X-Forwarded-Proto says whether the client used HTTPS. Empty = clients connect directly.
TRUSTED_PROXIES = env_list("TRUSTED_PROXIES")
# The console through Cloudflare Tunnel: the cloudflared container's fixed address (docker-compose.yml, profile
# "tunnel"). Requests the proxy took from it are the tunnel's: its X-Forwarded-For names the client Cloudflare saw,
# and each must carry a valid Cloudflare Access token (CF_ACCESS_*; without them configured the tunnel is shut)
# unless CF_ACCESS_REQUIRED is off.
TUNNEL_IP = os.environ.get("PBNIFY_TUNNEL_IP", "").strip()
if TUNNEL_IP and TRUSTED_PROXIES:
    TRUSTED_PROXIES = [*TRUSTED_PROXIES, f"{TUNNEL_IP}/32"]
CF_ACCESS_TEAM_DOMAIN = os.environ.get("CF_ACCESS_TEAM_DOMAIN", "").strip().lower()  # <team>.cloudflareaccess.com
CF_ACCESS_AUD = os.environ.get("CF_ACCESS_AUD", "").strip()  # the Access application's Audience (AUD) tag
# false: the tunnel lets anyone reach the console's own sign-in (password, second factor, lockout) without an Access
# token; honoured only with REQUIRE_2FA on, otherwise the tunnel stays shut. True (the default): Access is required.
CF_ACCESS_REQUIRED = env_bool("CF_ACCESS_REQUIRED", True)
# Networks that may use the tunnel, after Access (empty: any, Access decides); ADMIN_IP_ALLOWLIST is for the LAN.
TUNNEL_IP_ALLOWLIST = env_list("TUNNEL_IP_ALLOWLIST")
if TRUSTED_PROXIES:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- Paid operations guard ---------------------------------------------------
# Real purchases (domains, servers, paid API calls) are disabled unless explicitly enabled.
# Even when enabled, each purchase still requires an operator approval recorded in the DB.
PAID_OPERATIONS_ENABLED = env_bool("PAID_OPERATIONS_ENABLED", False)
# Outbound IP of the platform: shown on the providers page for API whitelists (Namecheap, Vultr).
PLATFORM_PUBLIC_IP = os.environ.get("PLATFORM_PUBLIC_IP", "")
# DNS-over-HTTPS JSON endpoint for live DNS checks (public view, not a local resolver cache).
DNS_CHECK_DOH_URL = os.environ.get("DNS_CHECK_DOH_URL", "https://cloudflare-dns.com/dns-query")

# --- Paths -------------------------------------------------------------------
BUILD_ROOT = DATA_DIR / "builds"
# Deploy target for the "local" deployer (fake mode): sites are written here instead of remote nodes.
LOCAL_DEPLOY_ROOT = DATA_DIR / "local_nodes"
SITE_TEMPLATES_DIR = BASE_DIR / "apps" / "builder" / "site_templates"
ANSIBLE_DIR = BASE_DIR / "deploy" / "ansible"

# --- Deploy ------------------------------------------------------------------
DEPLOY_SSH_USER = os.environ.get("DEPLOY_SSH_USER", "deploy")
# Two keys, each only where it is needed: the deploy key logs in as DEPLOY_SSH_USER (releases, Caddy snippets)
# and lives on the deploy and provisioning workers; the admin key logs in as the server's admin (root or sudo:
# setup, audits, removal) and lives on the provisioning worker only. The web app holds neither, just the
# public halves (<key>.pub). Unset, the admin key is the deploy key (one key, as before the split).
DEPLOY_SSH_KEY_PATH = os.environ.get("DEPLOY_SSH_KEY_PATH", str(DATA_DIR / "keys" / "deploy_ed25519"))
ADMIN_SSH_KEY_PATH = os.environ.get("ADMIN_SSH_KEY_PATH", "") or DEPLOY_SSH_KEY_PATH
# Addresses besides the connecting one that may use the platform key on servers (a second platform IP, ...).
PLATFORM_SSH_EXTRA_SOURCES = env_list("PLATFORM_SSH_EXTRA_SOURCES")
DEPLOY_REMOTE_ROOT = os.environ.get("DEPLOY_REMOTE_ROOT", "/srv/sites")
# Servers' host keys, for every SSH connection the platform makes (apps.core.ssh); on the data volume so that
# trust survives container rebuilds and is shared by the web app and the workers.
SSH_KNOWN_HOSTS = os.environ.get("SSH_KNOWN_HOSTS", str(DATA_DIR / "ssh" / "known_hosts"))
DEPLOY_KEEP_RELEASES = int(os.environ.get("DEPLOY_KEEP_RELEASES", "5"))
HEALTHCHECK_TIMEOUT = float(os.environ.get("HEALTHCHECK_TIMEOUT", "15"))
# A server that does not answer at all is known in seconds: with the whole timeout for connecting too, a dead
# site held a probe thread for 15 s, and an outage of ~7 600 sites outran the hourly run.
HEALTHCHECK_CONNECT_TIMEOUT = float(os.environ.get("HEALTHCHECK_CONNECT_TIMEOUT", "5"))
# Sites the hourly uptime check probes at once (threads waiting on HTTP; the database is written by one).
# 64 x 3600 s / 5 s: an hour fits ~46 000 dead sites, ~400 000 healthy ones.
MONITOR_CONCURRENCY = int(os.environ.get("MONITOR_CONCURRENCY", "64"))
# Raw hourly checks are read for the last 30 days at most (a site's uptime: 24 h, 7 d, 30 d); longer history is
# DailySiteStat's. 90 days kept 6 GB for 20 000 sites, two thirds of it never read.
MONITOR_CHECK_RETENTION_DAYS = int(os.environ.get("MONITOR_CHECK_RETENTION_DAYS", "31"))
COLLECT_CONCURRENCY = int(os.environ.get("COLLECT_CONCURRENCY", "16"))  # servers read at once by Collect stats

# --- File manager (apps.infra.files) ------------------------------------------
FILE_MANAGER_MAX_EDIT_BYTES = int(os.environ.get("FILE_MANAGER_MAX_EDIT_BYTES", str(2 * 1024 * 1024)))
FILE_MANAGER_MAX_TRANSFER_BYTES = int(os.environ.get("FILE_MANAGER_MAX_TRANSFER_BYTES", str(200 * 1024 * 1024)))
FILE_MANAGER_VERSIONS = int(os.environ.get("FILE_MANAGER_VERSIONS", "20"))  # kept per file
# Uploads and downloads pass through here between the web app and the deploy worker: a volume both mount.
FILE_TRANSFER_DIR = DATA_DIR / "transfer"

# --- Crawler access (apps.crawlers) -------------------------------------------
CRAWLER_ACCESS_LOG_DIR = os.environ.get("CRAWLER_ACCESS_LOG_DIR", "/var/log/caddy")
# Nodes whose Caddy is built with github.com/mholt/caddy-ratelimit get a real per-client limit for 429 rules;
# stock Caddy answers every matching request 429 with Retry-After.
CRAWLER_RATE_LIMIT_PLUGIN = env_bool("CRAWLER_RATE_LIMIT_PLUGIN", False)
CRAWLER_ROLLOUT_BATCH = int(os.environ.get("CRAWLER_ROLLOUT_BATCH", "10"))  # servers per wave after the canary
CRAWLER_ROLLOUT_PARALLEL = int(os.environ.get("CRAWLER_ROLLOUT_PARALLEL", "10"))  # servers worked on at once
CRAWLER_LOG_READ_LIMIT = int(os.environ.get("CRAWLER_LOG_READ_LIMIT", str(20 * 1024 * 1024)))

# --- Traffic (apps.traffic, docs/TRAFFIC.md) -------------------------------------
TRAFFIC_READ_BUDGET = int(os.environ.get("TRAFFIC_READ_BUDGET", str(20 * 1024 * 1024)))  # log bytes a site a collection
TRAFFIC_AGENT_SECONDS = int(os.environ.get("TRAFFIC_AGENT_SECONDS", "80"))  # the agent stops reading after this…
TRAFFIC_SSH_TIMEOUT = int(os.environ.get("TRAFFIC_SSH_TIMEOUT", "120"))  # …and is cut off after this (seconds)
TRAFFIC_TOP_SENT = 20  # top pages, referrers and 404s a node sends per site and hour…
TRAFFIC_TOP_KEPT = 20  # …and a day keeps
TRAFFIC_TOPS_RETENTION_DAYS = int(os.environ.get("TRAFFIC_TOPS_RETENTION_DAYS", "30"))  # then the tops are cleared
TRAFFIC_BOTS_RETENTION_DAYS = int(os.environ.get("TRAFFIC_BOTS_RETENTION_DAYS", "180"))  # then the bot detail
TRAFFIC_PAGES_PER_SITE = 1000  # pages Googlebot fetched, remembered per site (New Page Discovery): ≤ 20M rows
TRAFFIC_SKETCH_DAYS = 3  # a day's visitors sketch is kept this long after it ends: late collections still merge
TRAFFIC_SPREAD_SECONDS = 2400  # the hourly collections start spread over this much of the hour, by server
TRAFFIC_CACHE_SECONDS = int(os.environ.get("TRAFFIC_CACHE_SECONDS", "0" if TESTING else "300"))  # the page's head

# --- Website Migration (apps.migration, docs/MIGRATION.md) -------------------------
MIGRATION_ROOT = DATA_DIR / "migration"  # snapshots (by content hash) and built artifacts
MIGRATION_MAX_PAGES = int(os.environ.get("MIGRATION_MAX_PAGES", "500"))  # a job asks for at most this many
MIGRATION_MAX_BYTES = int(os.environ.get("MIGRATION_MAX_BYTES", str(500 * 1024 * 1024)))  # downloaded per job
MIGRATION_FILE_BYTES = int(os.environ.get("MIGRATION_FILE_BYTES", str(20 * 1024 * 1024)))  # one file
MIGRATION_REQUESTS_PER_SECOND = float(os.environ.get("MIGRATION_REQUESTS_PER_SECOND", "4"))  # to one source
# The isolated renderer for pages written by JavaScript (docker compose profile "renderer"): empty, it is off.
MIGRATION_RENDERER_URL = os.environ.get("MIGRATION_RENDERER_URL", "")  # http://renderer:8080
MIGRATION_RENDER_TIMEOUT = float(os.environ.get("MIGRATION_RENDER_TIMEOUT", "60"))  # one page, waiting included

# A `caddy` binary to validate snippets with in fake mode (empty: the one on PATH, if any).
CADDY_BIN = os.environ.get("CADDY_BIN", "")

# --- Celery ------------------------------------------------------------------
CELERY_BROKER_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
# Only remote calls (apps.core.remote) keep results, briefly: the web app waits for them.
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
CELERY_TASK_IGNORE_RESULT = True
CELERY_RESULT_EXPIRES = 3600
CELERY_TASK_ALWAYS_EAGER = env_bool("CELERY_TASK_ALWAYS_EAGER", False)
CELERY_TASK_ACKS_LATE = True
# A message not acked this long is handed to another worker (Redis), so it bounds a task's run time; a job's second
# delivery waits while the first worker heartbeats (apps.core.jobs.run_job). Messages of a killed worker come back
# only after it, but its jobs are reaped (JOB_STALE_AFTER) long before.
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": int(os.environ.get("CELERY_VISIBILITY_TIMEOUT", "21600"))}
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_QUEUES = [
    Queue("default"),
    Queue("provisioning"),
    Queue("wayback"),
    Queue("generation"),
    Queue("deploy"),
    Queue("monitoring"),
    Queue("notifications"),
]
CELERY_TASK_ROUTES = {
    "apps.pipeline.tasks.*": {"queue": "provisioning"},
    "apps.deploy.tasks.*": {"queue": "deploy"},
    "apps.sites.tasks.*": {"queue": "deploy"},  # starts the hreflang copies' redeploys, which run there
    "apps.monitoring.tasks.*": {"queue": "monitoring"},
    "apps.indexing.tasks.*": {"queue": "monitoring"},  # DataForSEO calls, rate-limited per family
    "apps.publishing.tasks.*": {"queue": "generation"},  # the writing jobs it starts are there too
    "apps.crawlers.tasks.*": {"queue": "deploy"},  # applies and log reads need the deploy key
    "apps.traffic.tasks.*": {"queue": "traffic"},  # the deploy key too, on a worker of its own: never holds up a deploy
    "apps.notifications.tasks.*": {"queue": "notifications"},  # Telegram/SMTP never hold up other work
}
# AI Generator (apps.aigen). Prices are USD per million tokens and only feed estimates and the ledger; the
# provider's invoice is the truth. AIGEN_MODEL_PRICES_JSON replaces the table without a code change.
AIGEN_PROVIDER = os.environ.get("AIGEN_PROVIDER", "claude")  # claude | fake (CI, test stands)
AIGEN_MODEL_PRICES = {
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "cache_write": 5.0},
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.2, "cache_write": 2.5},
    "claude-haiku-5-5": {"input": 0.1, "output": 0.5, "cache_read": 0.01, "cache_write": 0.125},
    "claude-fable-5-1": {"input": 10.0, "output": 50.0, "cache_read": 0.25, "cache_write": 12.5},
    "default": {"input": 4.0, "output": 20.0, "cache_read": 0.2, "cache_write": 5.0},
}
if os.environ.get("AIGEN_MODEL_PRICES_JSON"):
    AIGEN_MODEL_PRICES = {**AIGEN_MODEL_PRICES, **json.loads(os.environ["AIGEN_MODEL_PRICES_JSON"])}
AIGEN_BATCH_DISCOUNT = float(os.environ.get("AIGEN_BATCH_DISCOUNT", "0.5"))
AIGEN_BATCH_MIN_PAGES = int(os.environ.get("AIGEN_BATCH_MIN_PAGES", "40"))  # auto mode: batch from this many URLs
AIGEN_BATCH_POLL = int(os.environ.get("AIGEN_BATCH_POLL", "120"))
AIGEN_PAUSE_POLL = int(os.environ.get("AIGEN_PAUSE_POLL", "60"))
AIGEN_REQUEST_TIMEOUT = float(os.environ.get("AIGEN_REQUEST_TIMEOUT", "300"))
AIGEN_MAX_TOKENS = int(os.environ.get("AIGEN_MAX_TOKENS", "16000"))
AIGEN_SDK_RETRIES = int(os.environ.get("AIGEN_SDK_RETRIES", "2"))  # the SDK's own quick retries (honours Retry-After)
AIGEN_MAX_RETRIES = int(os.environ.get("AIGEN_MAX_RETRIES", "8"))  # transient failures in a row before failing
AIGEN_REPAIR_ATTEMPTS = int(os.environ.get("AIGEN_REPAIR_ATTEMPTS", "2"))
AIGEN_PAGE_ATTEMPTS = int(os.environ.get("AIGEN_PAGE_ATTEMPTS", "3"))
AIGEN_MAX_ACTIVE_RUNS = int(os.environ.get("AIGEN_MAX_ACTIVE_RUNS", "4"))  # runs writing at once; the rest queue
AIGEN_QUEUE_POLL = int(os.environ.get("AIGEN_QUEUE_POLL", "30"))
AIGEN_RUNS_PER_SITE_PER_DAY = int(os.environ.get("AIGEN_RUNS_PER_SITE_PER_DAY", "10"))
AIGEN_PREVIEW_ROOT = Path(os.environ.get("AIGEN_PREVIEW_ROOT") or DATA_DIR / "aigen-previews")
AIGEN_MEDIA_ROOT = Path(os.environ.get("AIGEN_MEDIA_ROOT") or DATA_DIR / "aigen-media")
# Link Placement: each placement's base build and preview (apps.linkplacement.pipeline)
LINK_PREVIEW_ROOT = Path(os.environ.get("LINK_PREVIEW_ROOT") or DATA_DIR / "link-previews")
# The Content editor's previews of AI sites (the next release as it would be, a few kept per site)
CONTENT_PREVIEW_ROOT = Path(os.environ.get("CONTENT_PREVIEW_ROOT") or DATA_DIR / "content-previews")
AIGEN_STOCK_PROVIDER = os.environ.get("AIGEN_STOCK_PROVIDER", "")  # "" = none configured | fake
AIGEN_IMAGE_PROVIDER = os.environ.get("AIGEN_IMAGE_PROVIDER", "")  # "" = none configured | fake

# --- SEO for AI pages: DataForSEO SERP, competitors' pages, TF-IDF -----------------------------------------
SEO_SERP_CACHE_DAYS = int(os.environ.get("SEO_SERP_CACHE_DAYS", "7"))
SEO_PAGE_CACHE_DAYS = int(os.environ.get("SEO_PAGE_CACHE_DAYS", "30"))
SEO_MAX_KEYWORDS = int(os.environ.get("SEO_MAX_KEYWORDS", "20"))  # SERPs per analysis (~$0.002 each)
SEO_MAX_COMPETITORS = int(os.environ.get("SEO_MAX_COMPETITORS", "10"))
SEO_SERP_DEPTH = int(os.environ.get("SEO_SERP_DEPTH", "30"))  # results read per keyword (top 30, like Seotica)
SEO_BACKGROUND_PAGES = int(os.environ.get("SEO_BACKGROUND_PAGES", "200"))  # IDF corpus: cached pages, same language

# Index checks (apps.indexing): Google's site:<domain> through DataForSEO, billed per hundred results read.
# When runs happen and how often a site is checked are the admins' (IndexingSettings, on the Indexing page).
INDEXING_MAX_DEPTH = int(os.environ.get("INDEXING_MAX_DEPTH", "700"))  # results read at most (DataForSEO's limit)
INDEXING_COST_PER_100 = Decimal(os.environ.get("INDEXING_COST_PER_100", "0.01"))  # USD a call (≤100 results)
INDEXING_KEEP_NOT_ON_SITE = 500  # paths Google has that the site has not, kept per check
INDEXING_GRACE_DAYS = int(os.environ.get("INDEXING_GRACE_DAYS", "14"))  # live this long and not indexed: an alert
INDEXING_LOCATION_CODE = int(os.environ.get("INDEXING_LOCATION_CODE", "2840"))  # site: barely depends on it
INDEXING_LANGUAGE = os.environ.get("INDEXING_LANGUAGE", "en")
INDEXING_CATCH_UP_HOURS = 6  # a slot missed while beat or the workers were down still runs this long after its start

# A RUNNING job without a heartbeat for this long is considered interrupted (worker lost).
JOB_STALE_AFTER = int(os.environ.get("JOB_STALE_AFTER", "900"))
# The daily pg_dump (the backup service), mounted read-only into worker-monitoring; empty = not checked (dev).
BACKUP_DIR = os.environ.get("BACKUP_DIR", "/backups")
BACKUP_MAX_AGE_HOURS = int(os.environ.get("BACKUP_MAX_AGE_HOURS", "26"))
# the copies off this host (deploy/backup-offsite.sh writes offsite.json): their restore is checked weekly
BACKUP_VERIFY_MAX_AGE_DAYS = int(os.environ.get("BACKUP_VERIFY_MAX_AGE_DAYS", "8"))
# Finished jobs (steps, logs) are deleted after this many days, the newest of each kind per object kept; 0 = never.
JOB_RETENTION_DAYS = int(os.environ.get("JOB_RETENTION_DAYS", "180"))
# The Dashboard's answer is reused this long (it polls every 30 s); 0 = always fresh (tests).
DASHBOARD_CACHE_SECONDS = int(os.environ.get("DASHBOARD_CACHE_SECONDS", "0" if TESTING else "20"))
CELERY_BEAT_SCHEDULE = {
    "internal-linking-scheduled": {
        "task": "apps.interlinking.tasks.scheduled_runs",
        "schedule": 3600.0,
    },
    "verify-link-placements": {
        "task": "apps.linkplacement.tasks.verify_published",
        "schedule": 86400.0,
    },
    "hreflang-copies-sync": {  # a copy behind its main site's release (a sync its deploy could not start)
        "task": "apps.sites.tasks.sync_hreflang_copies",
        "schedule": 300.0,
    },
    "reap-stale-jobs": {
        "task": "apps.core.tasks.reap_stale_jobs_task",
        "schedule": 300.0,
    },
    "purge-old-jobs-daily": {
        "task": "apps.core.tasks.purge_old_jobs_task",
        "schedule": 86400.0,
    },
    "uptime-check-hourly": {
        "task": "apps.monitoring.tasks.check_all_sites",
        "schedule": 3600.0,
    },
    "traffic-collect-hourly": {
        "task": "apps.traffic.tasks.collect_all",
        "schedule": 3600.0,
    },
    "traffic-tidy-daily": {
        "task": "apps.traffic.tasks.tidy",
        "schedule": 86400.0,
    },
    "traffic-bot-ranges-daily": {
        "task": "apps.traffic.tasks.refresh_ranges",
        "schedule": 86400.0,
    },
    "traffic-signals-daily": {
        "task": "apps.traffic.tasks.evaluate",
        "schedule": crontab(hour=6, minute=30),  # UTC (Celery's clock): the local day is whole, its collections in
    },
    "crawler-experiment-metrics": {
        "task": "apps.crawlers.tasks.collect_metrics",
        "schedule": 3600.0,
    },
    "registrar-sync-daily": {
        "task": "apps.domains.tasks.sync_registrars",
        "schedule": 86400.0,
    },
    "failover-leftovers": {
        "task": "apps.pipeline.tasks.remove_failover_leftovers",
        "schedule": 3600.0,
    },
    "domain-health-hourly": {  # each domain about daily: ~900 an hour at 20 000 (RDAP: 60 a minute)
        "task": "apps.domains.tasks.check_domain_health",
        "schedule": 3600.0,
    },
    "hosting-billing-daily": {
        "task": "apps.infra.tasks.sync_hosting_billing",
        "schedule": 86400.0,
    },
    # every active server's security audit again: drift (a config changed by hand, an update) is alerted on
    "servers-security-audit": {
        "task": "apps.infra.tasks.audit_servers",
        "schedule": 86400.0,
        "options": {"queue": "provisioning"},  # the admin key is there
    },
    "backups-check": {
        "task": "apps.monitoring.tasks.check_backups",
        "schedule": 3600.0,
    },
    # the schedule itself is the admins' (Indexing → Schedule): this only looks whether a run is due
    "indexing-schedule": {
        "task": "apps.indexing.tasks.check_indexing",
        "schedule": 600.0,
    },
    # new articles on live sites (apps.publishing): plans, writing ahead, publishing on the date, the live check
    "publishing-tick": {
        "task": "apps.publishing.tasks.tick",
        "schedule": 300.0,  # a post is checked on its site within minutes of its deploy
    },
    "domain-expiry-daily": {
        "task": "apps.monitoring.tasks.check_domain_expiry",
        "schedule": 86400.0,
    },
    # Notification Center: outbox relay, due retries, escalation and Telegram links; digests; retention.
    "notifications-sweep": {
        "task": "apps.notifications.tasks.sweep_task",
        "schedule": 60.0,
    },
    "notifications-telegram-poll": {
        "task": "apps.notifications.tasks.telegram_poll_task",
        "schedule": 5.0,
        "options": {"expires": 5},
    },
    "notifications-digest": {
        "task": "apps.notifications.tasks.digest_task",
        "schedule": 900.0,
    },
    "notifications-purge-daily": {
        "task": "apps.notifications.tasks.purge_task",
        "schedule": 86400.0,
    },
}

# --- External API rate limits (calls per minute, enforced across all workers via Redis) ---
# registrar, dns and hosting: per provider account (each registrar, DNS account, hosting account has this budget).
API_RATE_LIMITS = {
    "registrar": int(os.environ.get("RATE_LIMIT_REGISTRAR", "20")),
    "dns": int(os.environ.get("RATE_LIMIT_DNS", "60")),
    "hosting": int(os.environ.get("RATE_LIMIT_HOSTING", "30")),
    "archive_org": int(os.environ.get("RATE_LIMIT_ARCHIVE_ORG", "60")),
    "claude": int(os.environ.get("RATE_LIMIT_CLAUDE", "50")),
    "metrics": int(os.environ.get("RATE_LIMIT_METRICS", "20")),
    "dataforseo": int(os.environ.get("RATE_LIMIT_DATAFORSEO", "30")),
    "competitors": int(os.environ.get("RATE_LIMIT_COMPETITORS", "60")),
    # Telegram allows ~30 messages a second per bot and 20 a minute per group; the platform stays well under.
    "telegram": int(os.environ.get("RATE_LIMIT_TELEGRAM", "60")),
    # Registries' RDAP servers limit clients (often ~10/s, some far less); 3 600 an hour checks 80 000 domains a day
    "rdap": int(os.environ.get("RATE_LIMIT_RDAP", "60")),
}
RATE_LIMIT_BACKEND = os.environ.get("RATE_LIMIT_BACKEND", "redis")  # redis | memory

# --- Notifications (apps.notifications) ---------------------------------------------
# The bot token and SMTP account are set in Notifications → Channels (encrypted in the DB); TELEGRAM_BOT_TOKEN is
# only a fallback until an admin saves one there.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
# The console's own address, for links in Telegram messages and emails (deploy.sh's SITE_ADDRESS by default).
_platform = (
    os.environ.get("PLATFORM_URL") or (PUBLIC_HOST and f"https://{PUBLIC_HOST}") or os.environ.get("SITE_ADDRESS", "")
)
PLATFORM_URL = _platform if not _platform or "://" in _platform else f"https://{_platform}"
NOTIFICATIONS_EMAIL_BACKEND = os.environ.get(
    "NOTIFICATIONS_EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
    # Django logs every 4xx as a warning: under a flood of unauthenticated requests that was thousands of lines a
    # second, each a write to the container's log. Server errors (5xx) are still logged.
    # httpx logs every request's URL at INFO, and a Telegram bot's token is part of its URL
    "loggers": {"django.request": {"level": "ERROR"}, "httpx": {"level": "WARNING"}},
}

# --- Wayback (stage 2) ---------------------------------------------------------
WAYBACK_ROOT = DATA_DIR / "wayback"
WAYBACK_CONCURRENCY = int(os.environ.get("WAYBACK_CONCURRENCY", "4"))  # spec: 3–5 concurrent requests
# With egress proxies the downloads of one site run WAYBACK_CONCURRENCY per route, up to this many at once.
WAYBACK_MAX_CONCURRENCY = int(os.environ.get("WAYBACK_MAX_CONCURRENCY", "24"))
WAYBACK_MAX_RETRIES = int(os.environ.get("WAYBACK_MAX_RETRIES", "4"))
WAYBACK_MAX_FILES = int(os.environ.get("WAYBACK_MAX_FILES", "5000"))
WAYBACK_MAX_REQUISITE_LOOKUPS = int(os.environ.get("WAYBACK_MAX_REQUISITE_LOOKUPS", "300"))
# Skip archived images that no restored page, stylesheet or script uses (about a third on a typical site).
WAYBACK_ONLY_REFERENCED_IMAGES = env_bool("WAYBACK_ONLY_REFERENCED_IMAGES", True)
# Share of HTML pages restored + share of resources present; below this the site goes to manual review.
WAYBACK_QUALITY_THRESHOLD = float(os.environ.get("WAYBACK_QUALITY_THRESHOLD", "0.8"))
# Hard limits on top of the score: a homepage-only restore with dead navigation must not pass.
WAYBACK_MIN_PAGES = int(os.environ.get("WAYBACK_MIN_PAGES", "5"))
WAYBACK_MAX_BROKEN_LINKS = float(os.environ.get("WAYBACK_MAX_BROKEN_LINKS", "0.2"))
# Larger files are not part of a page; they are skipped (by CDX size) or aborted while streaming.
WAYBACK_MAX_FILE_BYTES = int(os.environ.get("WAYBACK_MAX_FILE_BYTES", str(5 * 1024 * 1024)))
# Overall per-request deadlines (seconds): bound slow trickling responses, not just idle sockets.
WAYBACK_FILE_DEADLINE = float(os.environ.get("WAYBACK_FILE_DEADLINE", "120"))
WAYBACK_CDX_DEADLINE = float(os.environ.get("WAYBACK_CDX_DEADLINE", "300"))
WAYBACK_USER_AGENT = os.environ.get("WAYBACK_USER_AGENT", "pbnify-wayback/0.1 (+internal migration tool)")

# --- API / frontend ----------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "apps.api.permissions.SecondFactorDone",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    # apps.api.permissions.Heavy: exports and provider checks; the rest of the API is not limited
    "DEFAULT_THROTTLE_RATES": {"heavy": os.environ.get("API_HEAVY_RATE", "30/min")},
}
# Built SPA (npm run build in frontend/); Django serves index.html, whitenoise serves assets.
FRONTEND_DIST = BASE_DIR / "frontend" / "dist"
STATICFILES_DIRS = [FRONTEND_DIST]
# Compressed once at collectstatic (a .gz beside each file), not by the proxy on every request: Caddy compressing the
# 1.1 MB bundle each time capped it at ~200 requests/s. Vite's assets carry their content hash in the name
# (index-CxdA_m5T.js): browsers keep them for a year instead of asking again every minute.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
WHITENOISE_IMMUTABLE_FILE_TEST = r"^.+/assets/.+-[0-9A-Za-z_-]{8}\.\w+$"
SILENCED_SYSTEM_CHECKS = ["staticfiles.W004"]  # dist/ is absent until the first `npm run build`
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(os.environ.get("SESSION_COOKIE_AGE", 12 * 3600))  # operators sign in again every 12 h
# Operators must use an authenticator app (TOTP); without it they can only set it up. Off in dev by default.
REQUIRE_2FA = env_bool("REQUIRE_2FA", not DEBUG and not TESTING)
LOGIN_MAX_FAILURES = 5  # per address and name; 4x that per address — then LOGIN_LOCKOUT_SECONDS of refusals
LOGIN_LOCKOUT_SECONDS = 15 * 60
# Shared by all workers when Redis is there (login lockout counters); per-process in single-process dev.
CACHES = {
    "default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": CELERY_BROKER_URL}
    if RATE_LIMIT_BACKEND == "redis" and not TESTING
    else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
}
# The console's CSP (apps.core.middleware.SecurityHeadersMiddleware): its own files only, no inline script, never
# framed by another site; previews are framed from 'self' and carry their own sandbox.
CONSOLE_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "font-src 'self' data:; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'; object-src 'none'; "
    "base-uri 'self'; form-action 'self'"
)
CONSOLE_PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
# Browsers keep to HTTPS once they saw the console over it (ignored on plain HTTP, so harmless there).
SECURE_HSTS_SECONDS = int(os.environ.get("SECURE_HSTS_SECONDS", 0 if DEBUG else 31536000))
# Off by default: the proxy usually redirects itself; on, needs TRUSTED_PROXIES to know a request was HTTPS.
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", False)
