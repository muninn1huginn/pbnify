<div align="center">

<img src="frontend/public/brand/icon-512.png" alt="PBNify" width="120" />

# PBNify

### From a domain in your registrar account to a live, hardened, monitored website — in one click

Domains · DNS · servers · Wayback restore · site migration · AI sites with SEO · editors · deploy · HTTPS · monitoring · notifications

<br />

[**Overview**](#overview) ·
[**Architecture**](#architecture) ·
[**Modules**](#modules) ·
[**Security**](#security) ·
[**Scale**](#performance-and-scale) ·
[**Install**](#installation-and-operations) ·
[**Development**](#local-development) ·
[**Docs**](#documentation)

<br />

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
![Claude](https://img.shields.io/badge/Claude-API-D97757?logo=anthropic&logoColor=white)

</div>

---

## Overview

PBNify is a self-hosted platform that operates a network of websites end to end. It takes a domain you already own
and carries it all the way to a live site:

1. **Content.** Restore the site the domain once had from the Web Archive, migrate an existing live site, or
   generate a new one with Claude, SEO-researched against the real Google top-10.
2. **Infrastructure.** Create the DNS zone, point the nameservers, choose a server by placement rules, harden it with
   Ansible and audit it.
3. **Delivery.** Build a static release, upload it with rsync, switch it atomically, issue HTTPS.
4. **Operations.** Watch uptime, certificates, traffic, Googlebot and the Google index; notify the people responsible;
   keep growing the site with scheduled articles and links.

Sites are edited in the console afterwards: text in **Content**, AI-site pages in the **Visual Editor**, anything in
plain words through the **AI Editor**.

**Design principles**

- **Every step is an idempotent job.** A step first looks at the current state, so a retry never buys a domain twice,
  never orders a second server and never duplicates DNS records. A job cut off by a deploy or a worker crash resumes
  from the same step when the worker comes back (up to 3 times). A step that may have spent money (a domain renewal, a
  VPS order) is left to a human (`register_pipeline(..., not_resumed=)`).
- **Paid and destructive actions are explicit.** Purchases pass five safeguards: a global switch, a per-provider
  switch, a monthly budget, a charge record and the audit log.
- **What was approved is what ships.** Revisions are immutable, an approval names an exact revision, and the deployed
  build is the approved one, byte for byte.
- **AI returns data, never markup.** Claude answers with schema-validated JSON; the platform renders HTML from
  templates with escaping.
- **No footprint on the sites.** No shared JavaScript counter, no editor traces, per-site variation of layout and
  wording.

<p align="center">
  <img src="docs/screenshots/dashboard.png" alt="PBNify console Dashboard: live sites, visitors, Googlebot, uptime, jobs, servers" width="900" />
  <br />
  <sub>The console Dashboard (demo instance, invented domains)</sub>
</p>

<div align="center">

| 🧩 Django apps | ✅ Unit & integration tests | 🌐 Browser e2e | 📈 Load-tested at |
|:---:|:---:|:---:|:---:|
| **29** | **1,100** | **64** | **20,000** sites |

</div>

### Capabilities at a glance

<table>
<tr><th colspan="2" align="left">🌐 Sites and infrastructure</th></tr>
<tr><td width="210"><b>One-click Launch</b></td><td>Ownership at the registrar → DNS zone and NS → server → build → rsync → atomic release switch → HTTPS check</td></tr>
<tr><td><b>Domains and sites</b></td><td>Bulk actions (Launch, Redeploy, Delete, Move to project), tags, "select all matching the filter", CSV; domains are offered straight from the registrar account</td></tr>
<tr><td><b>Hreflang copies</b></td><td>The same site on another domain for another country (en-ZW → en-CA): addresses rewritten, an HTTP <code>Link</code> header on both, the copy follows every release of the main site</td></tr>
<tr><td><b>Placement</b></td><td>Automatic choice of server and DNS account by rules (/24, ASN, provider) with an explanation; automatic failover off a dead server</td></tr>
<tr><td><b>Servers</b></td><td>Provider VPS or your own machine (Proxmox LXC), Ansible hardening, daily security audit, resources, a file manager with diff, Cloudflare Tunnel for servers behind NAT</td></tr>
<tr><td><b>Full removal</b></td><td>Site, DNS zone, nameservers back to the registrar, the provider's server — one button</td></tr>

<tr><th colspan="2" align="left">📝 Content</th></tr>
<tr><td><b>Wayback restore</b></td><td>CDX analysis, a snapshot from the first owner's era (no parking, no spam), composite restore, quality report; trackers, ads and malicious code removed</td></tr>
<tr><td><b>Site migration</b></td><td>A live site by URL → immutable snapshot → brand replacement, translation, AI Rewrite, isolated JS rendering → Preview → approval</td></tr>
<tr><td><b>AI Generator and SEO</b></td><td>Claude produces the plan and texts as data, the platform builds the HTML. DataForSEO competitors, WDF*IDF, FAQ, multiple languages with hreflang, revisions and budgets</td></tr>
<tr><td><b>Publishing</b></td><td>N articles a month on live sites with jittered dates, topics from Google suggestions, internal links to the site's own pages</td></tr>
<tr><td><b>Editors</b></td><td>Content (text and CSS of any site), Visual Editor (blocks, components, templates), AI Editor (changes in plain words, batches of up to 30 pages)</td></tr>
<tr><td><b>Links</b></td><td>Link Placement to acceptor pages with preview and approval; Internal Linking without AI; Redirect Manager with graph validation and rollback</td></tr>

<tr><th colspan="2" align="left">🛰️ Observability</th></tr>
<tr><td><b>Monitoring</b></td><td>Hourly HTTPS checks, uptime, SSL expiry, server resources, alert grouping (a server down is one alert, not one per site)</td></tr>
<tr><td><b>Traffic and indexing</b></td><td>People and bots from Caddy logs with no counter on the site, verified Googlebot; pages in Google's index via <code>site:</code></td></tr>
<tr><td><b>Crawler Access</b></td><td>User-Agent registry, Allow / Log / 403–503 actions, A/B experiments, gradual rollout with automatic rollback</td></tr>
<tr><td><b>Notifications</b></td><td>Bell, Telegram, email: deduplication, recovery, quiet hours, digest, escalation</td></tr>

<tr><th colspan="2" align="left">💸 Money and team</th></tr>
<tr><td><b>Costs</b></td><td>Servers, domains, proxies, Claude and DataForSEO in one place; budgets, cost per site, 12-month forecast, domain renewals</td></tr>
<tr><td><b>Projects and roles</b></td><td>Admin and operator; access is defined by project; project transfer and sharing; invitations; mandatory 2FA</td></tr>
</table>

---

## Architecture

```mermaid
flowchart LR
    Operator((Operator)) -->|HTTPS + 2FA| Proxy[Caddy<br/>TLS · 80/443]
    Proxy --> SPA[React SPA]
    SPA -->|REST /api| Django[Django + DRF<br/>gunicorn 6×4<br/>no private SSH keys]
    Django --> PG[(PostgreSQL 16)]
    Django -->|queues · cache · rate limits| Redis[(Redis)]
    Redis --> Workers[Celery workers]
    Beat[Celery beat] --> Redis
    Workers -->|API| Ext[Registrars · Cloudflare<br/>Vultr · DigitalOcean]
    Workers -->|API| AI[Claude · DataForSEO]
    Workers -->|CDX| WA[(Web Archive)]
    Workers -->|Ansible · SSH · rsync| Nodes[Site nodes<br/>Caddy · nftables · cloudflared]
    Visitors((Visitors)) -->|HTTPS| Nodes
```

### Components

| Component | Technology | Role |
|---|---|---|
| Console | React 18, TypeScript, Vite, Mantine 8 | Single-page app served by Caddy; talks to `/api` only |
| API | Django 5, Django REST Framework, gunicorn | Business logic, access control, job orchestration; holds no private SSH keys |
| Database | PostgreSQL 16 | System of record; memory sized to the host's RAM by the installer |
| Broker and cache | Redis 7 | Celery queues, cache, per-account API rate limits |
| Workers | Celery 5, seven queues | Everything slow, remote or paid |
| Scheduler | Celery beat | Hourly checks and collections, daily audits, publishing ticks |
| Edge | Caddy 2 | The only service with open ports; TLS from Let's Encrypt or Caddy's own CA |
| Site nodes | Debian 12, Caddy, nftables, fail2ban, cloudflared | Serve static releases; configured by the `site_node` Ansible role |
| Renderer | Chromium via Playwright on an isolated network | Renders JavaScript-written pages for migration (optional profile) |
| Backups | `pg_dump` + restic | Daily verified dumps and an encrypted off-host copy |

### Worker queues

| Queue | Responsibilities | SSH keys |
|---|---|---|
| `provisioning` | Launch, server preparation and audit, removal, resources, RDAP | deploy + admin |
| `deploy` | Build and rsync, releases, Crawler Access, file manager | deploy |
| `generation` | AI Generator, SEO, translation, Publishing and Link Placement texts | — |
| `wayback` | Web Archive restore, site migration | — |
| `monitoring` · `traffic` | Site checks; traffic collection (one SSH session per server per hour) | — · deploy |
| `notifications` | Telegram and email, retries, digest, escalation | — |

Separate queues keep bulk generation from starving monitoring and an unreachable Telegram from holding up a deploy.
The console never holds private keys: anything that goes over SSH is handed to a worker and awaited
(`apps/core/remote.py`).

### The job engine

All long-running work is a `Job` with ordered `JobStep`s (`apps/core/jobs.py`). Each step has an attempt counter, a
log and a status. Transient failures (a server still booting, a certificate not issued yet) move the job to `waiting`,
and it retries by itself. Re-running a job continues from the first unfinished step. The engine knows nothing about
notifications: it sends `core.signals.job_finished`, and integrations turn that into events.

### Site launch pipeline

```mermaid
flowchart LR
    V[validate] --> R[register_domain] --> Z[setup_dns_zone] --> A[assign_server] --> P[prepare_server] --> D[dns_records] --> B[build_and_upload] --> X[activate] --> H[health]
```

| Step | What it does |
|---|---|
| `validate` | Content and brand are approved, the domain is in our registrar account |
| `register_domain` | Buys the domain only if it is not in the account yet (a paid operation) |
| `setup_dns_zone` | Zone at the DNS provider, NS at the registrar, Always Use HTTPS |
| `assign_server` | A server chosen by the placement rules |
| `prepare_server` | Ansible role and security audit, if the server is not ready yet |
| `dns_records` | A/AAAA to the server, or a CNAME to the Cloudflare Tunnel |
| `build_and_upload` | Builds the release and rsyncs it to the node |
| `activate` | Atomic `current` switch, Caddy snippet, `caddy validate`, reload |
| `health` | HTTPS 200 and a valid certificate |

Moving a site to another server (with no downtime: the old server serves until DNS points at the new one) and moving
it to another DNS account reuse the same steps (`apps/pipeline/move.py`).

---

## Modules

Each module is a Django app under `apps/` with its own console section, API and documentation. The documents in
[`docs/`](docs/README.md) go deeper (they are written in Ukrainian).

| Area | Modules |
|---|---|
| Platform | [Core](#core-platform) · [Access and projects](#access-and-projects) |
| Sites and infrastructure | [Domains and DNS](#domains-and-dns) · [Servers and placement](#servers-and-placement) · [Build and deploy](#build-and-deploy) · [Hreflang copies](#hreflang-copies) |
| Content | [Wayback restore](#wayback-restore) · [Site migration](#site-migration) · [AI Generator and SEO](#ai-generator-and-seo) · [Editors](#editors) · [Publishing](#publishing) |
| Links and bots | [Link Placement](#link-placement) · [Internal Linking](#internal-linking) · [Redirect Manager](#redirect-manager) · [Crawler Access](#crawler-access) |
| Observability | [Monitoring and indexing](#monitoring-and-indexing) · [Traffic](#traffic) · [Notifications](#notifications) |
| Money and data | [Costs and budgets](#costs-and-budgets) · [Backups](#backups) |

---

### Core platform

`apps/core` · `apps/api`

The shared runtime every other module stands on.

| Concern | Implementation |
|---|---|
| Jobs and steps | `jobs.py`: idempotent steps, attempts, `waiting` with automatic retry, resume after a crash |
| Remote execution | `remote.py`: the API hands SSH work to the right worker queue and waits for the result |
| Paid operations | `paid.py`: `PAID_OPERATIONS_ENABLED`, the provider's switch, budget check, charge, audit |
| Secrets | Fernet-encrypted fields with key rotation (`FIELD_ENCRYPTION_KEY=new,old` + `rotate_encryption_key`) |
| Rate limits | Per-account buckets (`registrar@<id>`, `dns@<id>`, `hosting@<id>`); a 429 pauses only that account |
| Audit | `AuditLog`: purchases, configuration changes, approvals, sign-ins, project operations |
| API | `apps/api`: DRF routes, the Dashboard aggregate (cached for 20 s), sandboxed previews behind signed URLs |

---

### Access and projects

`apps/projects` · `apps/core` · [docs/ACCESS.md](docs/ACCESS.md)

Who sees what, and who may do what.

| | Admin | Operator |
|---|:---:|:---:|
| Sites, domains, jobs, monitoring, notifications | all | own and shared projects |
| Servers, providers, Costs, Crawler Access, file manager | ✅ | — |
| AI prompts, settings, notification channels | ✅ | — |
| Approve an AI release, publish Content, approve Link Placement | ✅ | by permission |
| Deploy and roll back Link Placement, approve a migration | ✅ | — |

- **One gate.** `apps/projects/access.py` is the single place every API queryset passes through. An operator sees the
  projects they own or that were shared with them, the domains in them, the sites on those domains and their jobs.
- **Projects** can be shared, transferred to a new owner, and have selected domains moved to another project
  (Sites → Move to project). All of it is audited.
- **Granular permissions** for operators: `approve_content`, `cms.publish_content`, `linkplacement.approve_placement`.
- **Accounts:** one-time invitation links; TOTP 2FA mandatory in production, every admin endpoint included; lockout
  after 5 failed sign-ins; 12-hour sessions; the console reachable only from `ADMIN_IP_ALLOWLIST`; a password change
  ends other sessions; admin-issued 24-hour recovery links (optionally resetting 2FA); deactivating a person hands their
  projects over while the history keeps their name.

> **Guarantee.** Every API route has an access rule in `tests/test_isolation.py`. The test checks that other people's
> objects are unreachable (404, empty lists, nothing changed), and a new route without a rule fails the suite.

---

### Domains and DNS

`apps/domains` · `apps/dns` · [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md)

Registrar accounts and DNS providers, every domain's health in its registry, and renewals.

- **Registrar adapters** (`adapters.py`): Hostinger, Namecheap, Dynadot, fake. A new registrar is one subclass and one
  entry in `ADAPTERS`.
- **Account domains.** Once a registrar is chosen, the New site form suggests the account's domains that have no site
  yet (`GET /api/domains/in_registrar/`, cached for 5 minutes); **Add domains** offers all of them as a multi-select.
- **Daily sync** (`sync.py`) only reads: expiry, the auto-renew flag and the renewal price.
- **Registry health over RDAP** (`health.py`, `rdap.py`) — from the registry, not the registrar: hold, redemption and
  pending-delete states, delegation away from our zone, the transfer lock, an expiry mismatch. Domains not checked for
  20 hours are rechecked hourly, oldest first; anything critical opens a `domains.at_risk` incident.
- **Renewal** (`renewal.py`, admins, job `renew_domain`) for 1–5 years, and auto-renew where the registrar's API
  allows it: Namecheap renews; Dynadot renews and auto-renews; Hostinger only in hPanel.
- **DNS** (Cloudflare): idempotent `ensure_*` adapters for the zone, NS, records, Always Use HTTPS and Tunnel. `live.py`
  checks what the internet sees through DNS-over-HTTPS.

---

### Servers and placement

`apps/infra` · `apps/pipeline` · [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md)

The machines that serve sites: provisioning, hardening, auditing, choosing where each site goes, and moving sites off
dead servers.

- **Servers:** a VPS at Vultr or DigitalOcean, or your own machine over SSH. *Test connection* installs the platform key
  once with a one-time root password, which is never stored (`connect.py`).
- **Hardening** with the Ansible role `deploy/ansible/roles/site_node`: nftables, fail2ban, key-only SSH, unattended
  security upgrades with a nightly reboot, Caddy, a deploy user, cloudflared.
- **Audit** (`security.py`) does not trust the playbook: it asks the system itself (`nft`, `sshd -T`, `systemctl`,
  `fail2ban-client`) after preparation and every day. A failed audit removes the server from placement and opens a
  `monitoring.server_insecure` incident.
- **Placement** (`placement.py`) picks a server and a DNS account and explains why. Rules (`PlacementPolicy`) cap the
  sites per /24, per ASN (resolved through Team Cymru's DNS service), per hosting provider and per DNS account. Launch
  calls the same functions, so the preview is exactly what will happen. Servers that failed the audit, are full or are
  down get no sites.
- **Failover** (`failover.py`, off until `failover_after_hours` is set) acts only when a whole server is down past the
  threshold. Sites move with the normal `move_site` job, each at most once a day and at most `MAX_MOVES` per run.
- **Cloudflare Tunnel** (`tunnel.py`) serves sites from machines behind NAT with no inbound port except SSH.
- **Resources** (`resources.py`): disk, memory, load and services, cgroup-aware inside LXC.
- **File manager** (`apps/infra/files`): SFTP as the deploy user inside allowed roots; every path checked as text and
  again on the server (`realpath`); atomic writes; conflicts detected by hash; version history.
- **Billing** (`billing.py`) only reads the accrued cost and plan from the provider's API; own servers get a manual
  price.

---

### Build and deploy

`apps/deploy` · `apps/builder` · `apps/pipeline` · [docs/INFRASTRUCTURE.md](docs/INFRASTRUCTURE.md)

A site's content becomes a static release and goes live atomically.

```
<root>/<domain>/releases/<release>/     release files
<root>/<domain>/current -> releases/…   active release (atomic switch)
/etc/caddy/sites/<domain>.caddy         the site's snippet (.prev kept for rollback)
```

- **Builders** (`apps/builder`): site templates (`apps/builder/site_templates/`), DOM-preserving edits, i18n,
  sanitizing, icons and per-site look variation.
- **Overlays.** Every build is extended with Content edits, Publishing posts and Link Placement insertions, so the next
  deploy never loses them.
- **Caddy snippet** (`apps/deploy/caddy.py`): a CSP of "own files only", security headers, a JSON access log, the
  site's redirects and its Crawler Access rules. All snippets of a server are written in one SSH session, validated
  once with `caddy validate`, reloaded once, and the previous ones restored on any failure.
- **Rollback** switches `current` back to the previous release.

---

### Hreflang copies

`apps/sites/hreflang.py` · `apps/api/hreflang.py` · [docs/HREFLANG.md](docs/HREFLANG.md)

The same site on another domain for another country in the same language (for example an `en-ZW` main site and an
`en-CA` copy), tied together by an HTTP `Link` header.

- **The pair.** A copy is a `Site.Kind.HREFLANG` whose `hreflang_of` points to the main site: one copy per main site, no
  copies of copies. Codes are BCP 47 language-COUNTRY with the same language; `x-default` points to the main site.
  Sites that are already multilingual have their own hreflang in the HTML and cannot get a copy.
- **Content.** A copy has no pages of its own: its build is the main site's live release file for file, with the main
  domain replaced by the copy's in canonicals, links, `sitemap.xml`, `robots.txt`, OG tags and URL-encoded share links,
  so each site is canonical for its own pages.
- **The header** is served only on pages that exist (not on 404s, redirects or assets) and appears on both sites with
  the copy's first release. A change of codes is applied as one change on the deploy worker and rolled back if a server
  refuses. **Check the live header** compares the live alternates with the expected ones.
- **Sync.** Every copy release records which main release it was built from. A deploy or rollback of the main site
  starts `sync_copy`, and the `hreflang-copies-sync` beat (every 5 minutes) catches up anything missed.

---

### Wayback restore

`apps/wayback` · [docs/WAYBACK.md](docs/WAYBACK.md)

A previously used domain gets its original site back from archive.org snapshots, cleaned and self-contained. Job
`wayback_restore`, then the normal `launch_site`.

1. **Snapshot choice.** The CDX index is read politely (`Retry-After` on 429, exponential backoff on 5xx). The date is
   the newest homepage from the first owner's era; a change of owner shows as a parking or "for sale" page, spam topics,
   a change of main language or an empty homepage. Operators can always set the date by hand.
2. **Composite snapshot.** Each file comes from the copy closest to the chosen date, never from another era. Scope: the
   main host and selected subdomains (`blog.example.com/x` → `/blog/x`), URL filters, a lower date bound.
3. **Download** (`downloader.py`): an asyncio pool of N workers. `WaybackFile` rows are the source of truth, so a killed
   worker resumes. Only what makes up a page is fetched (pages, CSS, JS, images, fonts; documents optionally), and size
   limits cut files mid-stream. **Proxies:** each Web Archive proxy is a separate address with its own rate limit, so N
   proxies give about N× the speed; a proxy that gets a 429 rests while the others carry on.
4. **Post-processing** (`postprocess.py`): relative links, broken internal links fixed or removed, UTF-8, folder
   indexes, sitemap and robots, CDN libraries served locally from the archive.
5. **Sanitizing** (`sanitize.py`): analytics, trackers and ads removed wherever they hide; any other third-party
   resource removed; outbound links per policy (`remove` / `nofollow` / `keep`).
6. **Malware scan** (`malware.py`): obfuscated `eval`, miners, pharma and casino redirects, hidden blocks of spam links;
   ClamAV as a second pass when installed. Any finding sends the site to manual review.
7. **Quality report:** share of restored pages and files, broken links, remaining third-party resources, scanner
   findings. Below the threshold, the site goes to manual review before Launch.

`manage.py wayback_trial <domains>` runs a trial restore without deploying.

---

### Site migration

`apps/migration` · [docs/MIGRATION.md](docs/MIGRATION.md)

An operator's own live site, by URL, moves to a platform domain and server, optionally translated and rebranded.
Entry: Sites → New site → *Migrate a website*, then the site's **Migration** tab.

```
Source      crawl + download → immutable Snapshot (files on disk, SHA-256, manifest in the DB)
Transform   Snapshot + versioned rules → TransformationResult (Translation Memory, rules, brand)
Build       result → static artifact (link rewriting, i18n, sitemap, validation)
Deploy      Preview → Approval → the existing deploy pipeline → verification → rollback
```

| Step | What happens |
|---|---|
| Analyze | robots, sitemap, size estimate, detection of JavaScript-rendered pages, forms and APIs |
| Crawl | sitemap and internal links within the host, page and depth limits, full or selected |
| Download | HTML and assets streamed, deduplicated by SHA-256, only failed files retried |
| Parse | pages split into text blocks by region (header, footer, nav, main, meta, contact) |
| Transform | brand glossary → translation (Translation Memory) → replacements → URL mapping → AI Rewrite on selected blocks |
| Build · Validate | HTML from the original plus the changed blocks; broken links, missing assets, the old brand left, untranslated text |
| Approve · Deploy · Verify | side-by-side preview and diff, Claude cost estimate; deploy; a live check of pages, canonical and hreflang |

- **Replacements** work on text nodes and attributes, never raw HTML, with a dry-run count before they apply. Brand
  profiles never invent legal data, contacts or reviews.
- **Translation** keeps inline markup as numbered placeholders, so tags come back byte for byte; a translation that
  loses or invents a placeholder is rejected. Translation Memory is shared across migrations, and a human correction
  applies everywhere without another Claude call.
- **URLs and SEO:** 301s through the Redirect Manager on the new domain, a `url_map` report for the owner's old domain,
  canonicals, OG, JSON-LD, sitemap and robots rewritten for the new domain.
- **Safety:** SSRF checks after every redirect; size, time and rate limits (4 requests/s per source by default); no
  bypass of authentication, CAPTCHA or blocking; source code is never executed on the platform.
- **JavaScript rendering** (optional `renderer` profile): Chromium in a container on an `internal: true` network with no
  secrets, volumes or capabilities. Its only way out is `render-proxy`, which resolves names itself and connects only to
  verified public addresses. The isolation was verified live in production.

---

### AI Generator and SEO

`apps/aigen` · `apps/seo` · `apps/ai` · [docs/AI_GENERATOR.md](docs/AI_GENERATOR.md)

A whole site written by Claude from an operator's specification, published only after editorial approval.

```mermaid
flowchart LR
    S[Spec] --> BP[Blueprint] -->|review| SEO[SEO<br/>keywords · competitors] -->|review| G[Pages<br/>Claude → JSON] --> QA[QA] --> PV[Preview] -->|approve| L[Launch]
```

- **Reproducible runs.** The spec is snapshotted into the run together with prompt versions, model, look seed and design
  tokens. Job `aigen_run` steps: `plan` (blueprint and design), `seo`, `content`, then QA. From 40 pages the content
  step uses **Message Batches** at half the price.
- **Data, not HTML.** Claude answers with JSON under a schema plus business rules (page count, unique URLs, tokens from an
  allowlist). The platform builds the HTML from `site_templates/ai-editorial/` with escaping.
- **QA** per revision: blockers stop approval until fixed; claims that need a source send the page to review;
  duplicates across pages are caught by shingling.
- **SEO research**, each step started by the operator: keywords (typed, pasted or a CSV with volumes) → Google top-10,
  People Also Ask and related searches via DataForSEO → WDF*IDF term ranges, with stemming for 9 languages → competitor
  headings clustered into an H1–H4 and FAQ structure that the operator approves → an SEO score of 0–100 per revision.
- **Technical SEO gate** (`technical.py`): no release with a missing title or H1, a foreign canonical, a broken internal
  link, a one-way hreflang, a page missing from the sitemap, a stray noindex or invalid JSON-LD.
- **Releases** are manifests of exact revisions, design and URLs; the approved build deploys byte for byte.
- **Languages** can be added to a finished site after a cost estimate: `/<lang>/`, a language switcher, hreflang,
  sitemap. Pages of the main language are untouched.
- **Images:** format detected from the bytes (SVG and any markup rejected), metadata stripped, rights checked, WebP
  `srcset` in the release.
- **Money.** Before every paid call: cancellation, pause, the run's budget and the monthly Claude budget. Every response
  is stored under its key, so a retried step reuses what was already paid for. Bulk runs from CSV with an estimate
  first. Prompts are versioned (test, publish, roll back). The Claude account and default model live in `apps/ai`.

---

### Editors

`apps/cms` · `apps/visualeditor` · `apps/aieditor` · [docs/EDITORS.md](docs/EDITORS.md)

Three tools on the same revisions: what is done in one shows in the others. Nothing reaches a site without publishing,
and published pages carry no trace of the editor or the platform.

| Editor | Scope | How it works |
|---|---|---|
| **Content** | Any site | Edits text regions, `<title>` and meta. On restored and migrated sites the rest of the page stays byte for byte (`cms/html.merge`); edits are `ContentRevision`s overlaid on every build. Site CSS on top of the old layout (property allowlist, no `url()`), library images with rights checks, history with diff and restore |
| **Visual Editor** | AI-generated sites | Canvas with drag and drop, Navigator, Inspector, 4 breakpoints with inheritance, undo/redo, autosave. Elements from text to tabs and FAQ that work **without JavaScript**. Design tokens; components with variants, overrides and slots; page templates; Page Manager; page translation. An assistant at block, section, page, site or design-system level that offers three versions |
| **AI Editor** | Any page | A change in plain words: Claude returns a plan → the platform checks facts, links and structure → preview → draft. Batches of up to 30 pages with an estimate and a budget; engines `visual`, `content`, `css`, `design` |

**Guarantees.** Every route is limited to people who can see the site; Claude's text goes only into text fields and is
escaped; formatting comes back through placeholders of the original tags; images are decoded only after signature and
size checks; publishing needs `cms.publish_content` or the right to approve AI content.

---

### Publishing

`apps/publishing` · [docs/PUBLISHING.md](docs/PUBLISHING.md)

New articles on live sites on a schedule, so a site keeps growing after launch.

- **Plan.** A `PublishingPlan` sets posts per month, length, review or not, the topic source (Google suggestions or
  Claude), seed topics and country, model and monthly budget.
- **Schedule** (`schedule.tick`, every 5 minutes): plans upcoming posts with jittered dates and random times of day →
  writes each one ahead of its date (`publishing_write` on `generation`) → publishes through a normal redeploy when
  nothing else is changing the site → checks the post on the live site (page, title, canonical, links), up to three
  attempts.
- **Topics** from DataForSEO related searches and People Also Ask (about $0.002 per ten topics) or from Claude;
  off-niche and duplicate topics are dropped. An article is JSON with PAA questions and 2–4 internal links, checked and
  escaped before it becomes a post.
- **No network footprint.** Post pages are built from the site's own best article page (its head, header, footer,
  styles). The hub's title, its place on the homepage, the menu entry and the URLs vary per site.

---

### Link Placement

`apps/linkplacement` · [docs/LINK_PLACEMENT.md](docs/LINK_PLACEMENT.md)

Dofollow links to acceptor pages, placed inside network sites as if they had always been there.

- **Entities:** an admin-managed catalogue of acceptors, anchor plans, and placements with immutable revisions.
- **Donors** must be live, healthy, successfully deployed, buildable and not being changed by anything else; the same
  checks run when listing, preparing and publishing.
- **Positions:** a short block on the homepage, after a section or paragraph of an existing page, or a new page built
  from one of the site's own internal pages (with a sitemap entry and, optionally, a menu link).
- **Flow** (`link_placement_prepare` on `generation`): check → build the site without the placement → analyse the page →
  Claude writes the text → apply it to a copy → verify the preview → review. Then a before/after preview and diff →
  approval of the exact revision → deploy (admins) → verification of the live HTML. Rollback, Unpublish and a daily
  re-check. CSV bulk import with a dry run and `max_parallel` / `max_per_site` limits.
- **Minimal edit, proven** (`checks.py`): every existing page differs from the site without the placement by exactly one
  inserted fragment, and that fragment is the placement. A revision is a change specification re-applied to every
  build and found by its section heading, so it survives later deploys.

---

### Internal Linking

`apps/interlinking` · [docs/INTERNAL_LINKING.md](docs/INTERNAL_LINKING.md)

Deterministic internal links between a site's pages — **no AI** and no outbound requests.

- **Scan** (`crawl.scan`) reads the live release from disk: pages, sitemap, normalized URLs, canonical, noindex, headings,
  main-text terms, inbound and outbound links, depth. The HTTP status is derived from the release and the live redirect
  rules exactly as the node answers. Scans are incremental by content hash; menu and footer links are counted apart from
  text links.
- **Graph analysis** (`graph.analyze`): orphans, menu-only pages, isolated groups, depth, too few inbound or too many
  outbound links, broken and redirected targets, noindex or non-canonical targets, anchor concentration, sitemap
  mismatches.
- **Suggestions:** a stemmed index and weighted scoring (title 25, headings 25, content 20, keywords 20, slug 10), with at
  least two informative shared words. Anchors use only words the source page already has, in their grammatical form, and
  must name the target (the rarest word of its title, never another page's name). The rules were checked on three
  external sites in two languages: roughly 8–9 anchors in 10 on target.
- **Insertion** (`insert.py`): one splice into a text segment, then a check that the visible text is unchanged and there
  is exactly one more link. Restored and migrated sites get a Content revision; AI sites get one block's `html` changed.
- **Modes** per site: Analyze, Suggest, Auto (only suggestions above `auto_min_score` with no warnings). Dry run, drafts by
  default, rollback of a whole run.

---

### Redirect Manager

`apps/redirects` · [docs/REDIRECTS.md](docs/REDIRECTS.md)

Site redirects as rules: validated as a graph, deployed into Caddy with live checks and rollback.

- **Rules:** Exact and Prefix; codes 301, 302, 307, 308; a query policy (keep, drop or take the destination's). Regex is
  deliberately unsupported. Sources only on the site's own domain; dangerous schemes and foreign hosts are rejected.
- **Graph validation** (`graph.py`): duplicates, loops, chains, Exact/Prefix conflicts, prefix loops, contradictory query
  policies, a redirect that hides a real page, a redirect to a 404. A chain optimizer offers A→C, B→C for A→B→C.
- **Deploy** (`redirects_deploy`): wait for the site's jobs → write the snippet, `caddy validate`, reload → live HTTP
  checks with automatic rollback → record the live copies and a revision.
- **Pages don't pay for redirects.** A request for an existing file meets only the rules that could answer it; missing
  paths meet all the rules in order. Measured on 1 CPU with 30,400 rules: a page went from 3,200 back to about
  16–20 thousand requests/s.
- **Import** from CSV with a mandatory preview, Skip and Update modes, and a formula-safe CSV report. **Suggestions** arrive
  as drafts from AI Generator page moves, migrations, Wayback query URLs and 404s seen in Traffic.

---

### Crawler Access

`apps/crawlers` · [docs/CRAWLER_ACCESS.md](docs/CRAWLER_ACCESS.md)

Which automated clients each site serves and how: one User-Agent rule registry for the platform, per-site overrides,
A/B experiments.

- **Actions:** Allow, Log Only, 403, 404, 410, 429, 500, 503. Nothing is blocked by default; a rule acts only after an
  admin enables it. Precedence: a running experiment → the site's override → the rule's own action.
- **Search engines are protected twice:** a rule that would answer them instead of the site is rejected when saved, and
  every generated Caddy rule excludes them. Regexes are compiled by Caddy itself when saved (Go regexp, as on the nodes).
- **Network Sources** (named IPv4, IPv6 and CIDR groups) and **Response Templates** (versioned HTML/CSS status pages built
  into the site's snippet).
- **Apply** one server at a time: all snippets in one SSH session, one validate, one reload, then each site is checked as
  a visitor and as a search engine; a site that fails gets its previous snippet back. **Gradual rollout:** one server
  first, then waves, with automatic rollback. A **simulator** shows what any client would get without sending a request.
- **A/B experiments** with reproducible, seeded assignment of sites; metrics from Caddy's JSON logs (requests, statuses,
  P50/P95 from histograms, false blocks, retries).

---

### Monitoring and indexing

`apps/monitoring` · `apps/indexing` · [docs/MONITORING.md](docs/MONITORING.md)

Whether sites and servers are alive, and whether Google sees them.

- **Uptime:** every live site over HTTPS hourly, 64 probes in parallel (`MONITOR_CONCURRENCY`), results written by one
  thread in batches of 200, a run never overlapping the last. Raw `SiteCheck`s are kept 90 days; `DailySiteStat` daily
  totals feed the Dashboard and Monitoring.
- **Certificates** are read about once a day: under 14 days left is a warning (Caddy renews at 30, so renewal is
  broken), under 3 is critical.
- **Alert grouping:** if every site on a server is down, one "server down" alert goes to everyone with sites on it.
  Alerts close on the next successful check; failover runs after every pass.
- **Expiring:** domains and certificates expiring within 90 days; domain alerts only for domains without auto-renew.
- **Server resources:** disk over 85 % and memory over 90 % raise warnings.
- **Indexing** (`apps/indexing`): the live release's pages compared with `site:<domain>` through DataForSEO. A history row
  per check; first and last time Google had each page; URLs Google holds that the site doesn't (on a restored site, the
  previous owner's pages); subdomain results kept apart. Alerts: dropped from the index, not indexed
  `INDEXING_GRACE_DAYS` after launch, index halved.

---

### Traffic

`apps/traffic` · [docs/TRAFFIC.md](docs/TRAFFIC.md)

Per-site visitors, search-engine bots, top pages and referrers, 404s, and a signal when a site is dying (Googlebot
stopped coming, traffic fell to zero) — with **no JavaScript counter** on the sites.

```
beat (hourly) → traffic.collect_all → one task per server (queue "traffic")
  → ssh: python3 -I -   ◄── stdin: agent.py + JSON request (cursors, bot patterns, salt)
       the node streams Caddy's JSON logs from the cursor (rotated .gz included), totals per site and UTC hour
  ◄── a few KB of JSON → one transaction: TrafficDay += totals, cursors move forward
traffic.evaluate (daily) → googlebot_gone, traffic_zero, not_found_spike, search_engine_refused, collection_stale
```

- **The node counts; the platform only collects totals.** Raw logs never leave the node. One SSH session per server, not
  per site: 20,000 sites on about 400 servers is about 7 connections a minute.
- **Nothing to install.** The standard-library-only agent is sent over stdin on every collection, so its version always
  matches the platform's.
- **Exactly once.** The read cursor lives in the database, in the same transaction as the numbers. A batch ID is
  `sha256(site, cursor before, cursor after)`, so a lost reply is read again and a duplicate is discarded.
- **Privacy.** IP addresses never leave the node: unique visitors are a HyperLogLog sketch of a salted hash.
- **Three kinds of clients:** known bots (from the Crawler Access registry; *verified* only when the address is in the
  owner's published ranges), estimated people (real browser User-Agents), unknown (never counted as people).
- **Data quality** per site: ok, catching up, incomplete, stale, pending, error. Late data lands in its own days;
  daylight-saving days are handled.

---

### Notifications

`apps/notifications` · [docs/NOTIFICATIONS.md](docs/NOTIFICATIONS.md)

One notification center for every module: the console's bell, Telegram and email.

```
module ──emit()──▶ NotificationEvent ──dispatch──▶ Notification (per recipient) ──▶ NotificationDelivery (per channel)
         (same transaction: outbox)   (queue notifications)    (bell)                         (Telegram, email)
```

- **API:** `emit("deploy.failed", obj=site, ...)` and `resolve("monitoring.site_down", obj=site)`. Event types live in
  `catalog.py`; `obj` gives both the link and the audience (admins see everything, operators their projects).
- **Transactional outbox:** the event is written in the operation's own transaction, fan-out is queued `on_commit`, and a
  sweep picks up anything lost. An unreachable channel never fails the operation.
- **Rules:** Info, Success, Warning, Critical; preferences per user, channel and event type (the most specific wins);
  incident deduplication (a job that fails on every retry gives one notification; 2,000 sites going down fold into about
  100 "server down" events); grouping windows; recovery messages; quiet hours; a daily digest; rate limits.
- **Escalation:** a Critical incident nobody acknowledges within 30 minutes goes to all admins on all channels, once.
- **Dismissal:** failed jobs and "Googlebot stopped visiting" can be dismissed on the Dashboard; the incident stays open
  until recovery closes it.

---

### Costs and budgets

`apps/costs` · [docs/COSTS.md](docs/COSTS.md)

All of the platform's money in one place (admins only).

| Kind | What | Source |
|---|---|---|
| **Recurring bills** (`ledger.py`) | Servers and proxies monthly, domains yearly | Vultr and DigitalOcean APIs (own servers by hand), registrar renewal prices, proxy prices |
| **Charges** (`charges.py`) | A domain bought, a server ordered, every Claude and DataForSEO call | One `Charge` row per paid action, written exactly once (idempotency key), with its site and project |

```python
ensure_budget("domains", price)                                          # before a paid call; may refuse
charge("claude", "page", usd, ref=key, site=run.site, estimate=True)   # after the provider has charged
```

- **Overview:** the monthly total (recurring bills plus API spend at the last 30 days' rate), cost per live site, the
  split by project, a 12-month forecast, spend by month, the most expensive sites.
- **Domains: Health & Renewal:** every domain with price, expiry and registry state; server-side filters and CSV;
  renewal of one or many domains for 1–5 years.
- **Usage:** any month, every site, by budget and kind of work; CSV.
- **Budgets:** a monthly cap per bucket. `domains` and `servers` refuse the purchase; `claude` pauses AI Generator runs and
  makes Publishing and Link Placement wait; `dataforseo` stops research before the next paid call. Going over sends
  `billing.budget_exceeded`.

---

### Backups

`deploy/backup-offsite.sh` · `apps/monitoring` · [docs/BACKUPS.md](docs/BACKUPS.md)

Two tiers: a daily verified dump on the host and an encrypted copy off it.

```
db ──pg_dump daily──► backups volume: pbnify-YYYY-MM-DD.dump (14 days; verified with pg_restore --list)
                              │
                     backup-offsite (restic) ──► S3 / Backblaze B2 / R2 / SFTP
                              │                  encrypted; 14 daily, 8 weekly, 12 monthly
                              ▼
                       offsite.json ──► check_backups (hourly) ──► admin notifications
```

- A dump gets its day's name only after `pg_restore --list` reads it, and older dumps are deleted only after a good one.
- Weekly `restic check --read-data-subset=5%` and a full restore of the newest copy, compared byte for byte.
- No fresh dump within `BACKUP_MAX_AGE_HOURS` (26) raises a Critical `system.backup_missing`.

---

## Integrations

| Type | Provider | Status |
|---|---|---|
| Registrar | **Hostinger** | ✅ verified on a real account (purchases are made in hPanel) |
| Registrar | **Namecheap**, **Dynadot** | 🧪 built from the API documentation |
| DNS | **Cloudflare** | ✅ zone, NS, Tunnel, Always Use HTTPS |
| Hosting | **Own server** (SSH) | ✅ Proxmox LXC, Debian 12 |
| Hosting | **Vultr**, **DigitalOcean** | 🧪 built from the API documentation, with billing |
| AI · SEO | **Claude**, **DataForSEO** | ✅ |
| Notifications | **Telegram**, **SMTP** | ✅ |
| Proxies | **HTTP**, **HTTPS**, **SOCKS5** | 🧪 for the Web Archive, N proxies ≈ N× the speed |
| All types | **fake** | development and tests without paid calls |

Credentials are stored encrypted (Fernet). The **Check** button tests access and lists missing permissions. Rate
limits (`RATE_LIMIT_*`) apply **per account**: a 429 pauses only the account that received it.

---

## Security

<details>
<summary><b>Sites, servers, platform</b></summary>

<br />

**Sites**
- CSP "own files only", X-Frame-Options, Permissions-Policy.
- Dotfiles, dumps and keys never reach a release.
- A scanner for malicious code and SEO spam in restored sites; a "no JavaScript" mode.

**Servers**
- nftables, fail2ban, key-only SSH, a locked root password, automatic security updates.
- An audit after preparation and every day; a failed audit is an incident and takes the server out of placement.
- Two keys, deploy and admin. The admin key exists only in the `provisioning` worker.
- The platform's key works only from the platform's address (`from=…,restrict`).

**Platform**
- TOTP 2FA, lockout after 5 failed sign-ins, an IP allowlist, 12-hour sessions.
- The console's own CSP; previews open in a sandbox behind signed URLs.
- Secrets in the database are Fernet-encrypted, with key rotation.
- Every third-party image is pinned by digest; CI runs pip-audit, `npm audit`, gitleaks, Trivy, an SBOM and cosign signing.

The full audit (OWASP, 2026-10-23) is in [`docs/SECURITY_AUDIT.md`](docs/SECURITY_AUDIT.md).

</details>

---

## Performance and scale

A stress test on a synthetic network (a host with 8 vCPU and 7 GB of RAM):
- **20,000 sites**, 800 servers, 22,000 domains;
- about 35 million rows, an 8.3 GB database.

| Operation | Time |
|---|---|
| Lists of sites, domains, jobs, servers | 5–60 ms |
| Monitoring, Traffic, Costs → Domains (server-side pagination) | 0.1–0.2 s |
| Dashboard | 1.1 s uncached (20 s cache) |
| Costs, Publishing, Monitoring overview | 0.2–0.6 s |
| CSV exports (20–100 thousand rows) | 0.7–1.7 s, streamed |
| Uptime pass, write | about 5 s for 20,000 sites (batches of 200) |
| Publishing tick · Internal Linking schedule | 0.2 s · 0.9 s |

With 25 clients and no pauses the server sustains **64 requests/s**, roughly several hundred open consoles. The limit is
PostgreSQL's CPU.

> [!TIP]
> For a network of 20,000 sites or more, give the host 16 GB of RAM and set `PG_SHARED_BUFFERS=2GB`–`4GB` and
> `PG_EFFECTIVE_CACHE_SIZE` ≈ ¾ of RAM in `.env`.

---

## Installation and operations

From a clean server to the first live site takes about 30 minutes: 5–10 minutes for the install itself, the rest is
provider accounts.

### 0. Requirements

| What | Why | Minimum |
|---|---|---|
| **Console server** | PBNify: console, database, workers | Debian 12/13 or Ubuntu 22.04+, 2 CPU, 4 GB RAM (8 GB for thousands of sites), 40 GB disk, root |
| **Console domain** (optional) | `https://pbnify.example.com` with a Let's Encrypt certificate | An A record pointing at the server, ports 80 and 443 open |
| **Site servers** | Where the sites live; PBNify configures them itself | Debian 12 with root over SSH, or a Vultr / DigitalOcean VPS |
| **Registrar** | Domains: ownership, NS, renewals | Hostinger, Namecheap or Dynadot (API token) |
| **Cloudflare** | Site DNS zones, Tunnel for servers behind NAT | API token and Account ID |
| **Claude** | AI Generator, editors, translation | Anthropic API key |
| Optional | DataForSEO (SEO and indexing), a Telegram bot (notifications), S3/B2/SFTP (off-host backups) | |

Without a domain, the console opens on the server's IP with its own certificate; the browser asks once to trust it.
A server behind NAT, or one whose ports 80/443 are taken, can serve the console on a public name through
**Cloudflare Tunnel** with **Cloudflare Access** in front, no port opened:
[`docs/CONSOLE_TUNNEL.md`](docs/CONSOLE_TUNNEL.md).

### 1. Install

```bash
apt update && apt install -y git curl          # install.sh installs everything else, Docker included
git clone https://git.infrapoint.dev/kly/pbnify.git /opt/pbnify
cd /opt/pbnify && ./install.sh
```

`install.sh`:
1. **Checks the machine:** CPU, RAM, disk, required tools, Docker and Compose (offers to install Docker when run as
   root), free ports 80 and 443. If something is wrong it says what, and does nothing.
2. **Asks** for the address (a domain, checked to point here, or an IP); who may open the console (private networks
   only, your CIDRs, or anywhere — sign-in and 2FA always protect it); the first admin's username; the outbound IP for
   provider API whitelists; optional off-host backups. Every answer is validated and asked again if wrong. PostgreSQL's
   memory is sized to the host's RAM.
3. **Shows the plan** and, after "Go?", runs `./deploy.sh`, which generates secrets and the platform's SSH keys, builds
   the images, starts the services, waits until each one is healthy and checks HTTPS.
4. **Prints** the console's address and the next steps.

Unattended: `./install.sh --yes --domain pbnify.example.com --allow 203.0.113.0/24 --admin boss`. The admin password
comes from `PBNIFY_ADMIN_PASSWORD` (Django's password rules apply) or is generated and shown once in the closing box.
Readiness check only: `./install.sh --check`. Running it again is safe: `.env`, keys and data are kept.

### 2. First sign-in

1. Open the address from the summary and sign in as the admin.
2. Set up 2FA right away: scan the QR code with Google Authenticator, 1Password or Aegis.
3. Invite people in **Settings → People** as admins or operators. **Projects** decide who sees what.

### 3. Providers

Each account is added with its keys and tested with **Check**, which lists any missing permissions.

- **Registrar:** Hostinger — an API token from hPanel; Namecheap — an API key, with the outbound IP from step 1
  whitelisted.
- **DNS — Cloudflare:** an API token with *Zone: Edit*, *DNS: Edit* and *Zone Settings: Edit* (plus *Account → Cloudflare
  Tunnel: Edit* for servers behind NAT), and the Account ID.
- **Servers:** your own machine (address and SSH port; **Test connection** installs the platform's key once with a
  one-time root password, which is not stored) or a Vultr / DigitalOcean account.
- Then **Servers → Prepare**: Ansible configures the node, and the security audit runs.

**Settings → Claude API** and, optionally, **DataForSEO**. **Notifications:** a Telegram bot and email.

> [!NOTE]
> Buying domains and ordering VPSs stay disabled until `.env` has `PAID_OPERATIONS_ENABLED=true` (then `make deploy`).
> Until then the platform works only with what is already in your accounts.

### 4. First site

**Sites → New site:**
1. Pick a registrar; the Domain field suggests the account's domains that have no site yet.
2. Choose how to make the site: **AI Generator**, **Web Archive** or **Migrate a website**.
3. Approve the content on its tab.
4. Press **Launch**: DNS zone and NS, server, build, HTTPS, monitoring.

In bulk: **Add domains** takes every domain in the account that is not on the platform yet.

### 5. Day to day — `make`

`make` with no arguments lists the commands.

| Command | What it does |
|---|---|
| `make status` · `make logs s=web` | Service state and health · logs (all, or one service) |
| `make update` | Latest `main`: dump, deploy, verify, roll back on failure |
| `make deploy` | Rebuild and restart with the same settings (after editing `.env`) |
| `make backup` · `make restore f=…` | Dump the database now · restore from a dump (the current database is dumped first) |
| `make bundle` | Everything needed to move to another machine |
| `make shell` · `make admin` | Django shell · a new admin |
| `make check` | Machine readiness (the same checks as `install.sh`) |
| `make test` · `make lint` · `make dev` | Tests on PostgreSQL · ruff and types · the console locally |

### 6. Updates

- **Automatically from CI:** in Forgejo set `vars.FORGEJO_AUTO_DEPLOY=true` and the deploy SSH secrets (`DEPLOY_SSH_KEY`,
  `DEPLOY_KNOWN_HOSTS`, `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_DIR`). Every green push to `main` then deploys itself.
- **By hand:** `make update`.

Both go through `deploy/ci/server-deploy.sh`:
1. Takes the `var/deploy.lock` lock, so CI and manual deploys never overlap, and checks that the working tree is clean.
2. Dumps the database into `var/predeploy/` (the last 5 are kept).
3. Deploys: migrations (additive only, which CI enforces), blue-green for `web`. Then it waits until **every** service is
   healthy (workers answer a ping through the broker, `deploy/worker_health.py`) and none restarts within 10 s.
4. Checks `/login` and the API. If step 3 or 4 fails it goes back to the previous commit; the dump stays for a manual
   restore.

### 7. Backups

- **Daily**, the `backup` service runs `pg_dump`, checks that the dump reads, and keeps 14 days. No fresh dump raises a
  Critical notification.
- **Off-host**, `backup-offsite` (restic) encrypts and ships a copy: 14 daily, 8 weekly, 12 monthly, with a weekly restore
  test. Enable it at step 1 or later with `RESTIC_*` in `.env` and `make deploy` ([`docs/BACKUPS.md`](docs/BACKUPS.md)).
- **By hand:** `make backup` (into `var/backups/`) and `make restore f=<file>`, which dumps the current database first and
  asks for confirmation.

### 8. Moving to another machine

1. **On the old machine:** add the new machine's IP to `PLATFORM_SSH_EXTRA_SOURCES` in `.env`, run `make deploy` and press
   **Prepare** on every server (servers accept the platform's key only from its addresses).
2. **On the old machine:** `make bundle` writes `var/bundles/…tar` (mode 600) with the database dump, `.env` (including the
   key that encrypts provider credentials) and the platform's SSH keys. Treat it like a key.
3. **Copy** the archive to the new machine over SSH only (`scp`).
4. **On the new machine:** `git clone … /opt/pbnify && cd /opt/pbnify && ./install.sh --from <bundle.tar>`. The installer
   lays out the settings and keys, starts PBNify, restores the database and waits until everything is healthy.
5. Point the console's DNS at the new machine, check it, delete the archive and switch off the old machine.

### 9. Troubleshooting

| Symptom | What to do |
|---|---|
| `install.sh` stopped at its checks | It says what is missing; `make check` after fixing it |
| No certificate is issued (domain) | The A record must point at the server and ports 80/443 be open; `make logs s=proxy` |
| The console answers 403 | Your address is outside the allowlist: `ADMIN_IP_ALLOWLIST` in `.env`, then `make deploy` |
| A deploy rolled back | The reason is in its output (CI or terminal); `make status` shows the service that did not come up, `make logs s=<service>` |
| A worker is `unhealthy` | `make logs s=worker-<queue>`: usually Redis is unreachable or the worker crashed on start |
| A job hangs in Jobs | It resumes by itself once its queue's worker is back; the step has a Retry button |
| The database must be restored | `make restore f=var/predeploy/<dump taken before the deploy>.dump` |

### Under the hood

`install.sh` and `make` only ask questions and call `deploy.sh`. It can be run directly, as many times as you like:
`.env`, the keys in `secrets/` and the data are kept.

```bash
./deploy.sh                                          # this host, https://<IP>
./deploy.sh --domain pbnify.dev --allow 10.8.0.0/24  # with a domain and an allowlist
./deploy.sh --host root@203.0.113.5 --domain pbnify.net --allow any   # another host (code copied with rsync)
./deploy.sh --admin boss                             # the first admin
./deploy.sh --set PG_SHARED_BUFFERS=2GB              # any .env setting
```

| Address | Certificate | Who can open the console by default |
|---|---|---|
| IP | Caddy's own CA | private networks |
| `--domain` | Let's Encrypt | `--allow` only |

**Services:** `proxy` (Caddy, the only one with open ports); `web`, `db`, `redis`, `beat`, `migrate`; seven workers, each
with a healthcheck; `renderer` and `render-proxy` (isolated Chromium for migration, `renderer` profile); `backup` and
`backup-offsite`. Every third-party image is pinned by digest.

<details>
<summary><b>Configuration</b></summary>

<br />

The full list is in [`.env.example`](.env.example).

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY`, `DATABASE_URL`, `REDIS_URL` | Basics |
| `FIELD_ENCRYPTION_KEY` | Key for secrets in the database; rotate with `new,old` and `rotate_encryption_key` |
| `ADMIN_IP_ALLOWLIST`, `TRUSTED_PROXIES`, `REQUIRE_2FA` | Console access |
| `PBNIFY_PUBLIC_HOST`, `CLOUDFLARE_TUNNEL_TOKEN`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `CF_ACCESS_REQUIRED` | The console through Cloudflare Tunnel; every tunnel request needs a verified Access token, unless `CF_ACCESS_REQUIRED=false` (then the console's own sign-in with 2FA; only while `REQUIRE_2FA` is on) |
| `PAID_OPERATIONS_ENABLED` | The global switch for paid operations |
| `RATE_LIMIT_*` | External API limits per minute, per account |
| `WEB_WORKERS`, `WEB_THREADS`, `MONITOR_CONCURRENCY` | Performance (6, 4, 64) |
| `PLATFORM_PUBLIC_IP`, `DEPLOY_*`, `ADMIN_SSH_KEY_PATH` | Deploying to nodes |
| `WAYBACK_*`, `WAYBACK_WORKERS` | Restore parallelism and quality |
| `MIGRATION_*`, `COMPOSE_PROFILES=renderer` | Migration limits; the isolated JavaScript renderer |
| `AIGEN_PROVIDER`, `AIGEN_MODEL_PRICES_JSON` | `claude` or `fake`; model prices |
| `CELERY_TASK_ALWAYS_EAGER`, `RATE_LIMIT_BACKEND=memory` | Development without Celery and Redis |

</details>

---

## Local development

No server and no real providers: a fake registrar, DNS and hosting. `make dev` does all of this in one command; step by
step:

```bash
uv sync
export DJANGO_DEBUG=1 RATE_LIMIT_BACKEND=memory CELERY_TASK_ALWAYS_EAGER=1
uv run python manage.py migrate
uv run python manage.py seed_fake                  # fake registrar, DNS, hosting, template
uv run python manage.py createsuperuser
(cd frontend && npm ci && npm run build)
uv run python manage.py runserver --noreload 0.0.0.0:8000
```

> [!TIP]
> - Frontend dev server: `cd frontend && npm run dev` (port 5173, proxied to Django).
> - An end-to-end fake launch: `uv run python manage.py launch_demo my-brand.test`.

> [!WARNING]
> With `CELERY_TASK_ALWAYS_EAGER`, tasks run inside `runserver`, so start it with `--noreload`.

---

## Testing and quality

```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest -n 8                                   # ~1,100 tests (SQLite)
cd frontend && npx tsc --noEmit && npm run build
```

> [!IMPORTANT]
> Before merging, run the suite on **PostgreSQL**: SQLite misses failures that only happen in production.
> ```bash
> docker run -d --rm --name pbn-test-pg -e POSTGRES_USER=pbnify -e POSTGRES_PASSWORD=pbnify \
>   -e POSTGRES_DB=pbnify -p 127.0.0.1:55432:5432 postgres:16-alpine
> DATABASE_URL=postgres://pbnify:pbnify@127.0.0.1:55432/pbnify uv run pytest -n 8 -p no:cacheprovider
> docker stop pbn-test-pg
> ```

- **No external services:** fake adapters and recorded HTTP responses stand in for them.
- **A real Caddy in tests.** Crawler Access, redirects and the hreflang header are checked against a real Caddy when it is
  in `PATH` or `CADDY_BIN`. The application image ships it, so a Crawler Access rule is validated as it is saved.
- **Browser e2e (Playwright, 64 scenarios).** Start `deploy/ci/e2e-stand.sh <dir>`, then run `pytest e2e/` in
  `mcr.microsoft.com/playwright/python:v1.48.0-jammy`.
- **Installer tests:** `deploy/ci/ui.test.sh` (answers typed on a real terminal) and `deploy/ci/args.test.sh` (option and
  answer validation).

**CI** ([`.forgejo/workflows/ci.yml`](.forgejo/workflows/ci.yml)) runs only the checks for the parts that changed:
- ruff and migration freshness;
- pytest on PostgreSQL;
- pip-audit, `npm audit`, gitleaks, shellcheck;
- e2e;
- the image: a smoke test inside it (`deploy/ci/image_smoke.py`: every package the code imports, even inside functions;
  every module importable; `check --deploy`; migrations on an empty database; beat tasks), a Trivy gate, an SBOM, a
  cosign signature;
- Trivy on the third-party production images (postgres, redis, caddy, restic, all pinned by digest) as a report, not a
  gate;
- nightly: everything, including the image build and scan (no publishing, no deploy), so new CVEs show up before the
  next push.

Deploying from CI is switched on with `FORGEJO_AUTO_DEPLOY=true`.

---

## Repository layout

```
apps/            Django apps (apps/builder/site_templates/ — site templates)
config/          settings, Celery, URLs
frontend/        React SPA (Vite, Mantine)
tests/  e2e/     pytest and Playwright
deploy/          caddy/Caddyfile (the console's proxy), renderer, CI scripts, installer libraries (lib/), ansible/ (the site_node role)
docs/            module documentation; docs/brand/ and docs/screenshots/ — graphics
deploy.sh        one-script deployment; install.sh — the interactive installer
```

| App | Responsibility |
|---|---|
| `apps/core` · `apps/api` | Jobs and steps, remote execution, audit, encryption, API rate limits, 2FA; the REST API, Dashboard, previews |
| `apps/projects` | Projects, sharing, visibility rules (`access.py`) |
| `apps/sites` | Sites, brand profiles, hreflang copies |
| `apps/domains` · `apps/dns` | Registrars, ownership, account domains, RDAP, renewal; DNS zones, Cloudflare Tunnel |
| `apps/infra` · `apps/deploy` · `apps/pipeline` · `apps/builder` | Servers, placement, Ansible, audit, files; build, rsync, releases; Launch and moves; site builders and templates |
| `apps/wayback` · `apps/migration` | Web Archive restore; live-site migration |
| `apps/ai` · `apps/aigen` · `apps/seo` · `apps/publishing` | The Claude account; AI Generator; DataForSEO and SEO QA; scheduled articles |
| `apps/cms` · `apps/visualeditor` · `apps/aieditor` | Content, Visual Editor, AI Editor |
| `apps/linkplacement` · `apps/interlinking` · `apps/redirects` | External links, internal links, redirects |
| `apps/monitoring` · `apps/traffic` · `apps/indexing` | Uptime, SSL and the backup watch; traffic from Caddy logs; the Google index |
| `apps/crawlers` | Crawler Access: rules, sources, response templates, A/B |
| `apps/notifications` · `apps/costs` | Notification Center; costs and budgets |

---

## Documentation

Every module is documented separately in [**`docs/`**](docs/README.md) (in Ukrainian):

| Sites and infrastructure | Content | Links and bots | Observability |
|---|---|---|---|
| [Infrastructure](docs/INFRASTRUCTURE.md) | [Wayback](docs/WAYBACK.md) | [Link Placement](docs/LINK_PLACEMENT.md) | [Monitoring](docs/MONITORING.md) |
| [Access](docs/ACCESS.md) | [Migration](docs/MIGRATION.md) | [Internal Linking](docs/INTERNAL_LINKING.md) | [Traffic](docs/TRAFFIC.md) |
| [Costs](docs/COSTS.md) · [Backups](docs/BACKUPS.md) · [Console tunnel](docs/CONSOLE_TUNNEL.md) | [AI Generator](docs/AI_GENERATOR.md) | [Redirects](docs/REDIRECTS.md) | [Notifications](docs/NOTIFICATIONS.md) |
| [Hreflang](docs/HREFLANG.md) | [Editors](docs/EDITORS.md) · [Publishing](docs/PUBLISHING.md) | [Crawler Access](docs/CRAWLER_ACCESS.md) | [Security audit](docs/SECURITY_AUDIT.md) |

The backlog is in [`docs/TODO.md`](docs/TODO.md).

---

## Status and known limitations

> [!CAUTION]
> Not everything has been verified on real accounts and at real scale.
>
> - **Registrars and hosting:** Namecheap, Dynadot, Vultr and DigitalOcean are built from their API documentation. The
>   Web Archive proxy pool has not been tried on real proxies.
> - **Network:** production has one site server and one Cloudflare account, so distribution and failover have not been
>   exercised live.
> - **20,000-site scale** is verified on synthetic data only.
> - **Backups:** the off-host copy (restic) is ready in code but works only with a repository and password in `.env`
>   ([`docs/TODO.md`](docs/TODO.md), item 2).
> - **Hreflang copies** are verified by tests and a real Caddy, not yet on a live pair of sites.
> - **CI/CD:** production builds its own image instead of pulling the verified one, because the registry is not reachable
>   from the server.
> - **AI editors:** the Visual Editor's assistant and the translation of laid-out pages are verified with the fake
>   provider only.
>
> The full list is in [`docs/TODO.md`](docs/TODO.md).

<div align="center">
<br />
<sub>PBNify · internal platform · Django + React</sub>
</div>
