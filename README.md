<div align="center">

<img src="frontend/public/brand/icon-512.png" alt="PBNify" width="120" />

# PBNify

### From a domain in your registrar account to a live, hardened, monitored website — in one click

Domains · DNS · servers · Wayback restore · site migration · AI sites with SEO · editors · deploy · HTTPS · monitoring · notifications

<img src="https://skillicons.dev/icons?i=py,django,react,ts,vite,postgres,redis,docker,ansible,cloudflare,linux&perline=11" alt="Tech stack" />

<br /><br />

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5-092E20?logo=django&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-5-37814A?logo=celery&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![Mantine](https://img.shields.io/badge/Mantine-8-339AF0?logo=mantine&logoColor=white)
<br />
![Caddy](https://img.shields.io/badge/Caddy-2-1F88C0?logo=caddy&logoColor=white)
![Cloudflare](https://img.shields.io/badge/Cloudflare-DNS%20%7C%20Tunnel-F38020?logo=cloudflare&logoColor=white)
![Ansible](https://img.shields.io/badge/Ansible-core-EE0000?logo=ansible&logoColor=white)

</div>

<p align="center">
  <img src="docs/screenshots/dashboard.png" alt="PBNify console dashboard" width="860" />
  <br />
  <sub>The console dashboard (demo instance, invented domains)</sub>
</p>

---

## What it does

Give it a domain you already own and it handles the rest:

1. **Content.** Restore a site from the Web Archive, migrate a live site, or generate a new one with Claude.
2. **Infrastructure.** Create the DNS zone, pick a server by placement rules, harden it with Ansible, audit it.
3. **Delivery.** Build a static release, upload it with rsync, switch it atomically, verify HTTPS.
4. **Operations.** Monitor uptime, certificates and traffic; notify the right people; track costs.

## Design principles

- **Every step is an idempotent job.** A step checks current state first, so a retry never buys a domain twice, orders
  a second server or duplicates DNS records. Jobs interrupted by a deploy or crash resume from the same step. Steps
  that may have spent money are left to a human.
- **Paid and destructive actions are explicit.** Purchases pass five safeguards: a global switch, a per-provider
  switch, a monthly budget, a charge record and the audit log.
- **What was approved is what ships.** Revisions are immutable, an approval names an exact revision, and the deployed
  build is that revision byte for byte.
- **AI returns data, never markup.** Claude answers with schema-validated JSON; the platform renders HTML from
  templates with escaping.

## Features

| Area | Highlights |
|---|---|
| **Launch** | One pipeline: registrar ownership → DNS zone and NS → server → build → rsync → atomic switch → HTTPS check |
| **Domains and DNS** | Registrar adapters (Hostinger, Namecheap, Dynadot), Cloudflare DNS and Tunnel, RDAP health checks, renewals |
| **Servers** | Provider VPS or your own machine; Ansible hardening; daily security audit; placement rules; automatic failover |
| **Content** | Web Archive restore, live-site migration, AI generator with SEO research, three editors (text, visual, AI) |
| **Links** | Internal linking, redirect manager with graph validation and rollback |
| **Monitoring** | Hourly HTTPS checks, SSL expiry, server resources, traffic from Caddy logs (no scripts on sites), grouped alerts |
| **Notifications** | Bell, Telegram, email; deduplication, quiet hours, digests, escalation |
| **Costs** | Servers, domains, Claude and DataForSEO in one ledger; budgets, forecast, cost per site |
| **Access** | Projects, admin and operator roles, mandatory 2FA, IP allowlist, audit log |

Each area is a Django app under `apps/` and has its own document in [`docs/`](docs/README.md).

---

## Architecture

```mermaid
flowchart LR
    Operator((Operator)) -->|HTTPS + 2FA| Proxy[Caddy<br/>TLS · 80/443]
    Proxy --> SPA[React SPA]
    SPA -->|REST /api| Django[Django + DRF<br/>no private SSH keys]
    Django --> PG[(PostgreSQL 16)]
    Django -->|queues · cache · rate limits| Redis[(Redis)]
    Redis --> Workers[Celery workers]
    Beat[Celery beat] --> Redis
    Workers -->|API| Ext[Registrars · Cloudflare · VPS providers]
    Workers -->|API| AI[Claude · DataForSEO]
    Workers -->|Ansible · SSH · rsync| Nodes[Site nodes<br/>Caddy · nftables · cloudflared]
    Visitors((Visitors)) -->|HTTPS| Nodes
```

| Component | Technology | Role |
|---|---|---|
| Console | React 18, TypeScript, Vite, Mantine | Single-page app; talks to `/api` only |
| API | Django 5, DRF, gunicorn | Business logic, access control, job orchestration |
| Database | PostgreSQL 16 | System of record |
| Broker and cache | Redis 7 | Celery queues, cache, per-account rate limits |
| Workers | Celery 5, seven queues | Everything slow, remote or paid |
| Scheduler | Celery beat | Hourly checks, daily audits, scheduled tasks |
| Edge | Caddy 2 | The only service with open ports |
| Site nodes | Debian 12, Caddy, nftables, fail2ban | Serve static releases; set up by the `site_node` Ansible role |
| Backups | `pg_dump` + restic | Daily verified dumps and an encrypted off-host copy |

**Queues.** Separate queues keep bulk generation from starving monitoring, and an unreachable Telegram from holding up
a deploy: `provisioning`, `deploy`, `generation`, `wayback`, `monitoring`, `traffic`, `notifications`. SSH private keys
exist only in the `provisioning` and `deploy` workers; the API never holds them.

**Job engine** (`apps/core/jobs.py`). Long-running work is a `Job` with ordered `JobStep`s, each with an attempt counter,
a log and a status. Transient failures move the job to `waiting` and it retries by itself; re-running continues from the
first unfinished step.

**Launch pipeline.**

```mermaid
flowchart LR
    V[validate] --> R[register_domain] --> Z[setup_dns_zone] --> A[assign_server] --> P[prepare_server] --> D[dns_records] --> B[build_and_upload] --> X[activate] --> H[health]
```

Releases live in `<root>/<domain>/releases/<release>/`, with `current` as a symlink switched atomically. Rollback
points `current` back at the previous release.

---

## Quick start

Requirements: Debian 12/13 or Ubuntu 22.04+, 2 CPU, 4 GB RAM, 40 GB disk, root. Optional: a domain pointing at the
server with ports 80/443 open (otherwise the console runs on the server's IP with its own certificate).

```bash
apt update && apt install -y git curl
git clone <your-git-host>/pbnify.git /opt/pbnify
cd /opt/pbnify && ./install.sh
```

`install.sh` checks the machine, asks a few validated questions (address, who may open the console, first admin),
shows the plan, then runs `./deploy.sh`: it generates secrets and SSH keys, builds the images, starts the services and
waits until each is healthy. Re-running is safe; `.env`, keys and data are kept.

Unattended:

```bash
./install.sh --yes --domain pbnify.example.com --allow 203.0.113.0/24 --admin boss
```

After installing:

1. Sign in and set up 2FA.
2. Add provider accounts (registrar, Cloudflare, servers) and press **Check** on each; it lists missing permissions.
3. **Servers → Prepare** to harden a node.
4. Add an Anthropic API key under **Settings** if you want AI features.
5. **Sites → New site → Launch**.

> [!NOTE]
> Buying domains and ordering VPSs stay disabled until `.env` has `PAID_OPERATIONS_ENABLED=true`.

### Day to day

| Command | What it does |
|---|---|
| `make status` · `make logs s=web` | Service health · logs |
| `make update` | Pull `main`, dump the database, deploy, verify, roll back on failure |
| `make deploy` | Rebuild and restart after editing `.env` |
| `make backup` · `make restore f=…` | Dump now · restore from a dump |
| `make bundle` | Archive for moving to another machine (treat it like a key) |
| `make check` | Machine readiness |

Updates go through `deploy/ci/server-deploy.sh`: a lock prevents overlapping deploys, the database is dumped first,
migrations are additive only, `web` is deployed blue-green, every service must report healthy, and a failed check rolls
back to the previous commit. Details, backups, moving machines and troubleshooting are in
[`docs/OPERATIONS.md`](docs/OPERATIONS.md). Configuration is listed in [`.env.example`](.env.example).

---

## Security

- **Console:** TOTP 2FA, lockout after 5 failed sign-ins, IP allowlist, 12-hour sessions, signed-URL sandboxed previews.
- **Servers:** nftables, fail2ban, key-only SSH, automatic security updates, a daily audit that queries the system
  itself rather than trusting the playbook. A failed audit removes the server from placement.
- **Secrets:** Fernet-encrypted in the database, with key rotation. Every third-party image is pinned by digest.
- **Access:** every API route has an access rule in `tests/test_isolation.py`; a new route without one fails the suite.
- **Supply chain (CI):** pip-audit, `npm audit`, gitleaks, Trivy, SBOM, cosign signature.

Full audit: [`docs/SECURITY_AUDIT.md`](docs/SECURITY_AUDIT.md).

---

## Development

No real providers needed: a fake registrar, DNS and hosting stand in for them. `make dev` does everything; step by
step:

```bash
uv sync
export DJANGO_DEBUG=1 RATE_LIMIT_BACKEND=memory CELERY_TASK_ALWAYS_EAGER=1
uv run python manage.py migrate
uv run python manage.py seed_fake
uv run python manage.py createsuperuser
(cd frontend && npm ci && npm run build)
uv run python manage.py runserver --noreload 0.0.0.0:8000
```

> [!WARNING]
> With `CELERY_TASK_ALWAYS_EAGER`, tasks run inside `runserver`, so start it with `--noreload`.

Try a full fake launch: `uv run python manage.py launch_demo my-brand.test`.

### Tests and CI

```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest -n 8                      # ~1,100 tests
cd frontend && npx tsc --noEmit && npm run build
```

> [!IMPORTANT]
> Run the suite on PostgreSQL before merging; SQLite misses failures that only happen in production
> (`DATABASE_URL=postgres://… uv run pytest -n 8`).

Tests use fake adapters and recorded HTTP responses, and check Caddy-related behaviour against a real Caddy. There are
64 Playwright e2e scenarios. CI (`.forgejo/workflows/ci.yml`) runs only the checks for the parts that changed: lint,
migration freshness, pytest on PostgreSQL, dependency and secret scans, e2e, and an image smoke test with a Trivy
gate, SBOM and cosign signature. A nightly run does a full build and scan.

---

## Repository layout

```
apps/        Django apps (one per module)
config/      settings, Celery, URLs
frontend/    React SPA (Vite, Mantine)
tests/ e2e/  pytest and Playwright
deploy/      Caddyfile, CI scripts, installer libraries, ansible/ (site_node role)
docs/        per-module documentation
deploy.sh    one-script deployment
install.sh   interactive installer
```

## Documentation

Per-module documents are in [`docs/`](docs/README.md) (written in Ukrainian). The backlog is in
[`docs/TODO.md`](docs/TODO.md).

## Status and known limitations

> [!CAUTION]
> Not everything has been verified on real accounts or at real scale.
>
> - Hostinger, Namecheap and Cloudflare are verified on real accounts. Dynadot, Vultr and DigitalOcean are built from
>   their API documentation.
> - Production runs one site server and one Cloudflare account, so placement and failover have not been exercised live.
> - Scale (20,000 sites, 800 servers) is tested on synthetic data only.
> - Off-host backups (restic) are ready in code but need a repository and password in `.env`.
