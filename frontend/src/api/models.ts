/** The platform's objects as the API returns them: sites, domains, servers, jobs, projects, monitoring… */
import { qs } from "./client";
import type { TrafficDayPoint } from "./traffic";

// --- types -------------------------------------------------------------------------
export interface Page<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface Choice {
  value: string;
  label: string;
}

export interface Meta {
  domain_statuses: Choice[];
  domain_sources: Choice[];
  site_statuses: Choice[];
  site_kinds: Choice[];
  niches: Choice[];
  job_statuses: Choice[];
  /** the isolated renderer is set up: a migration may render pages written by JavaScript */
  migration_renderer: boolean;
  review_statuses: Choice[];
  registrars: { id: number; name: string; api_type: string; balance: string | null }[];
  templates: { id: number; name: string; engine: string }[];
}

export interface Me {
  authenticated: boolean;
  username?: string;
  is_superuser?: boolean;
  /** admin: everything, people, providers, servers, Claude key; operator: own and shared projects only */
  role?: "admin" | "operator";
  otp_enabled?: boolean;
  needs_2fa_setup?: boolean;
}

export interface Tag {
  id: number;
  name: string;
  /** a Mantine colour name */
  color: string;
}
/** GET /tags/: with how many of the domains this user may see carry it */
export interface TagRow extends Tag {
  count: number;
}
export const TAG_COLORS = ["gray", "red", "pink", "grape", "violet", "indigo", "blue", "cyan", "teal", "green", "lime", "yellow", "orange"];

/** A row the bulk actions work on: a Domain, or one of GET /domains/matching/ ("select all" across pages). */
export interface DomainPick {
  id: number;
  name: string;
  status: string;
  site: { id: number; kind: string; status: string } | null;
}

export interface Domain {
  id: number;
  name: string;
  source: string;
  status: string;
  registrar: number | null;
  registrar_name: string | null;
  expires_at: string | null;
  auto_renew: boolean;
  metric_dr: number | null;
  metric_rd: number | null;
  spam_score: number | null;
  score: number | null;
  purchase_price: string | null;
  purchase_approved_at: string | null;
  site_id: number | null;
  site: {
    id: number;
    kind: string;
    status: string;
    locale: string;
    server_name: string | null;
    brand_name: string | null;
    went_live_at: string | null;
    /** the Content editor has pages to open (a restored archive, or AI Generator pages) */
    has_content: boolean;
    /** the list's rows: the last 7 days (null: nothing counted) */
    traffic?: { visitors_per_day: number; googlebot: number; pageviews: number } | null;
    /** admins only: where the site lies on its server, for the file manager (null until deployed) */
    server_id?: number | null;
    files_path?: string | null;
  } | null;
  project: number | null;
  project_name: string | null;
  created_at: string;
  tags: Tag[];
}

export interface BrandProfile {
  id?: number;
  brand_name: string;
  tagline: string;
  cosmetic_niche: string;
  market: string;
  locale: string;
  target_audience: string;
  positioning: string;
  tone_of_voice: string;
  primary_color: string;
  secondary_color: string;
  accent_color: string;
  font_heading: string;
  font_body: string;
  content_constraints: string;
  contacts: Record<string, string>;
  verified_business_facts: Record<string, string>;
  legal_disclosures: string;
  approval_status?: string;
  approved_at?: string | null;
}

export interface WaybackPlan {
  id: number;
  source_host: string;
  target_timestamp: string;
  cutoff_timestamp: string;
  timestamp_set_manually: boolean;
  from_timestamp: string;
  include_patterns: string;
  exclude_patterns: string;
  include_documents: boolean;
  strip_scripts: boolean;
  outbound_links: "remove" | "nofollow" | "keep";
  subdomains: string[];
  subdomain_prefixes: Record<string, string>;
  discovered_subdomains: Record<string, number>;
  selection_report: {
    chosen?: string | null;
    cutoff?: string;
    floor?: string;
    baseline_lang?: string;
    samples?: { timestamp: string; title?: string; lang?: string; text_len?: number; rejected: string[] }[];
  };
  cdx_stats: { captures?: number; unique_urls?: number; first?: string; last?: string; by_year?: Record<string, number> };
  url_count: number;
  quality_report: {
    summary?: {
      pages_total: number;
      pages_restored: number;
      assets_total: number;
      assets_restored?: number;
      assets_missing: number;
      assets_not_archived?: number;
      third_party_removed?: number;
      broken_links_pct: number;
      score: number;
      threshold: number;
      review_reasons: string[];
      security?: {
        malware_removed: string[];
        hidden_link_blocks_removed: string[];
        spam_pages: string[];
        sensitive_files_removed: string[];
        outdated_libraries?: string[];
        scripts_removed?: number;
        clamav: string;
      };
    };
    postprocess?: {
      trackers_removed?: number;
      tracking_attributes_removed?: number;
      tracking_js_files_neutralized?: number;
      external_resources_removed?: number;
      embeds_removed?: number;
      verification_meta_removed?: number;
      forms_removed?: number;
      outbound_links_removed?: number;
      outbound_links_nofollowed?: number;
      outbound_domains?: Record<string, number>;
      localized_cdn_files?: number;
      external_leftovers?: string[];
      /** "<page>: not found (soft 404)": deleted after the download, the links to them unwrapped */
      dead_pages_removed?: string[];
      [key: string]: unknown;
    };
  };
  review_status: string;
  quality_ok: boolean;
  files_summary: Record<string, number>;
  output_dir: string;
  progress: {
    phase?: string;
    label?: string;
    job?: number;
    captures?: number;
    files_total?: number;
    files_done?: number;
    by_status?: Record<string, number>;
    rate_per_min?: number;
    eta_min?: number | null;
    error?: string;
    updated_at?: string;
  };
  updated_at: string;
}

export interface SiteRow {
  id: number;
  domain: number;
  domain_name: string;
  kind: string;
  status: string;
  locale: string;
  server: number | null;
  server_name: string | null;
  brand_name: string | null;
  project: number | null;
  project_name: string | null;
  current_release: string;
  went_live_at: string | null;
  created_at: string;
}

export interface SiteDetail extends SiteRow {
  /** why Launch would be refused now (the content's approval), or null */
  launch_blocker: string | null;
  /** why Rebuild & redeploy would be refused now (a build or release not approved), or null */
  build_blocker: string | null;
  /** its domain's */
  tags: Tag[];
  template: number | null;
  template_name: string | null;
  previous_release: string;
  remote_path: string;
  last_health: { ok?: boolean; problems?: string[]; checked_at?: string; status_code?: number | null };
  brand: BrandProfile | null;
  has_ai: boolean; // made by the AI Generator: no cosmetic niche, the topic is in the generator
  has_content: boolean; // the Content editor has pages to open
  wayback_plan: WaybackPlan | null;
  /** Short-lived signed URLs; previews are served sandboxed and need no session cookie. */
  preview_urls: { wayback: string; build: string };
  overview: SiteOverview;
  hreflang: HreflangState;
}

export interface HreflangSide {
  id: number;
  domain: string;
  /** language-COUNTRY, e.g. en-CA ("" until set) */
  code: string;
  status: string;
  current_release: string;
  deployed: boolean;
}

/** A site's hreflang pair (apps.api.hreflang.state), from either side. */
export interface HreflangState {
  /** null: no pair yet (blocker says why a copy cannot be made) */
  role: "main" | "copy" | null;
  blocker: string | null;
  /** the main site's language-COUNTRY as its own settings say it, or "" */
  suggested_code: string;
  main: HreflangSide | null;
  copy: HreflangSide | null;
  x_default: boolean;
  /** what the Link header names now; empty until the copy is deployed */
  header: { hreflang: string; origin: string }[];
  /** the copy serves the main site's live release */
  in_step: boolean;
}

export interface HreflangCheck {
  sites: {
    site: string;
    ok: boolean | null;
    status?: number;
    detail?: string;
    expected: { hreflang: string; url: string }[];
    found?: { hreflang: string; url: string }[];
  }[];
}

export interface ProviderRef {
  id: number;
  name: string;
  api_type: string;
  is_active: boolean;
}

export interface SiteOverview {
  domain: {
    name: string;
    status: string;
    source: string;
    registrar: ProviderRef | null;
    purchased_at: string | null;
    expires_at: string | null;
    days_left: number | null;
    expiry_warning: boolean;
    auto_renew: boolean;
    whois_privacy: boolean;
    purchase_price: string | null;
  };
  dns: {
    provider: ProviderRef | null;
    zone_id: string;
    dashboard_url: string;
    nameservers: string[];
    records: { type: string; name: string; content: string; ttl: number }[];
    live: {
      checked_at: string;
      ok: boolean;
      problems: string[];
      nameservers?: { expected: string[]; actual: string[]; ok: boolean };
      a?: { name: string; expected: string | null; actual: string[]; ok: boolean }[];
    } | null;
  };
  server: {
    id: number;
    name: string;
    status: string;
    provider: ProviderRef;
    ipv4: string | null;
    ipv6: string | null;
    region: string;
    asn: string;
    site_count: number;
    capacity: number;
    /** admins only: how the platform reaches the server and what it costs */
    monthly_cost?: string;
    ingress: "direct" | "cloudflare_tunnel";
    tunnel_id?: string;
    ssh_address?: string | null;
  } | null;
  uptime: {
    last: { ok?: boolean; status_code?: number | null; response_ms?: number | null; problems?: string[]; checked_at?: string; mode?: string } | null;
    windows: Record<"24h" | "7d" | "30d", { checks: number; uptime_pct: number | null; avg_response_ms: number | null }>;
    ssl_days_left: number | null;
    open_alerts: { severity: string; message: string; opened_at: string }[];
  };
  releases: {
    name: string;
    created_at: string;
    activated_at: string | null;
    files: number;
    size_bytes: number;
    on_server: boolean;
    current: boolean;
    previous: boolean;
  }[];
  launch_path: { key: string; label: string; state: "done" | "pending" | "failed"; error?: string; job?: number }[];
}

export interface JobStep {
  order: number;
  name: string;
  status: string;
  attempts: number;
  output: Record<string, unknown>;
  error: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Job {
  id: number;
  job_type: string;
  status: string;
  object_repr: string;
  object_id: string;
  target_model: string;
  error: string;
  created_at: string;
  finished_at: string | null;
}

export interface JobDetail extends Job {
  params: Record<string, unknown>;
  log: string;
  steps: JobStep[];
}

export interface Server {
  id: number;
  name: string;
  provider: number;
  provider_name: string;
  provider_type: string;
  ingress: "direct" | "cloudflare_tunnel";
  tunnel_provider: number | null;
  tunnel_id: string;
  ipv4: string | null;
  ipv6: string | null;
  ssh_host: string;
  ssh_user: string;
  ssh_port: number;
  provisioned_at: string | null;
  security: {
    checked_at?: string;
    ok?: boolean;
    fake?: boolean;
    error?: string;
    checks?: { key: string; label: string; ok: boolean; value: string; hint?: string }[];
    listening_ports?: string[];
    firewall_ports?: string[];
    foreign_keys?: string[];
  };
  /** Last "Collect stats" snapshot (apps.infra.resources); bytes throughout */
  resources: ServerResources;
  region: string;
  asn: string;
  subnet24: string;
  status: string;
  capacity: number;
  site_count: number;
  monthly_cost: string;
  paid_until: string | null;
  created_at: string;
}

export interface DiskUsage {
  total: number;
  used: number;
  free: number;
  pct: number;
  mount?: string;
}

export interface ServerResources {
  collected_at?: string;
  ok?: boolean;
  fake?: boolean;
  error?: string;
  disk?: DiskUsage | null;
  sites_disk?: DiskUsage | null;
  sites_bytes?: number | null;
  memory?: { total: number; available: number; pct: number } | null;
  /** host: a container that sees its host's load average; pct is then its own CPU use (cgroup) */
  load?: { "1m": number; "5m": number; "15m": number; cpus: number; pct: number | null; host?: boolean } | null;
  uptime_s?: number | null;
  services?: Record<string, string>;
  warnings?: string[];
}

/** The file manager opened at a directory of a server (admins). */
export const filesLink = (serverId: number, path?: string | null) => `/servers/${serverId}/files${path ? qs({ path }) : ""}`;

export interface TrafficMover {
  id: number;
  domain: string;
  views: number;
  views_before: number;
  /** -0.8 = fell 80 %; null: nothing the week before */
  change: number | null;
  googlebot: number;
  googlebot_before: number;
}

export interface Dashboard {
  /** the period's traffic per day, for the chart */
  traffic_daily: TrafficDayPoint[];
  /** the last whole week against the one before */
  movers: { falling: TrafficMover[]; rising: TrafficMover[] };
  days: number;
  daily: {
    date: string;
    uptime_pct: number | null;
    avg_response_ms: number | null;
    sites_live: number;
  }[];
  kpis: {
    sites_live: number;
    sites_total: number;
    went_live: number;
    went_live_before: number;
    uptime: { checks: number; uptime_pct: number | null; avg_response_ms: number | null };
    uptime_before: { checks: number; uptime_pct: number | null; avg_response_ms: number | null };
    jobs: { ok: number; failed: number; success_pct: number | null };
    jobs_before: { ok: number; failed: number; success_pct: number | null };
    jobs_active: number;
    jobs_waiting: number;
    traffic: { pageviews: number; pageviews_before: number; visitors_per_day: number; visitors_per_day_before: number; googlebot: number; googlebot_before: number };
    /** pages in Google: each live site's latest successful index check */
    index: { pages: number; sites_checked: number; sites_in_google: number };
  };
  attention: {
    alerts: { severity: string; message: string; opened_at: string }[];
    sites_down: { id: number; domain: string; problems: string[] }[];
    sites_down_total: number;
    /** sites with an open "Googlebot stopped visiting" incident (apps.traffic.alerts) */
    googlebot_gone: { id: number; domain: string }[];
    domains_expiring: { name: string; expires_at: string; days_left: number; site_id: number | null }[];
    reviews: { site_id: number; domain: string }[];
    failed_jobs: { id: number; job_type: string; object: string; error: string }[];
    servers_insecure: { name: string; failing: string[] }[];
  };
  sites_by_status: Record<string, number>;
  domains_by_status: Record<string, number>;
  servers: {
    id: number;
    name: string;
    provider: string;
    status: string;
    sites: number;
    capacity: number;
    monthly_cost: string;
    security_ok: boolean | null;
    tunnel: boolean;
  }[];
  /** every server's, while `servers` lists the busiest few (a failing audit first) */
  server_totals: { servers: number; sites: number; capacity: number };
  monthly_cost: string;
  spend: { bucket: string; spent: string; limit: string | null }[];
  is_admin: boolean;
  recent_jobs: { id: number; job_type: string; status: string; object: string; created_at: string }[];
}

export type ProviderKind = "registrar" | "dns" | "hosting" | "proxy";

export interface ProviderField {
  name: string;
  label: string;
  secret: boolean;
  required: boolean;
  type?: "bool";
  help?: string;
}

export interface Provider {
  kind: ProviderKind;
  id: number;
  name: string;
  api_type: string;
  is_active: boolean;
  fields: ProviderField[];
  credentials: Record<string, string | boolean>;
  configured: Record<string, boolean>;
  complete: boolean;
  last_check: {
    ok?: boolean;
    error?: string;
    checked_at?: string;
    cheapest_plan?: { region: string; plan: string; monthly_cost: string; description: string };
    [key: string]: unknown;
  };
  paid_operations_enabled?: boolean;
  auto_provision?: boolean;
  regions?: string[];
  default_plan?: string;
  default_capacity?: number;
  monthly_cost?: string;
  max_zones?: number | null;
  balance?: string | null;
  low_balance_threshold?: string;
  purposes?: string[];
  requests_per_minute?: number;
  usage: Record<string, number | string>;
  health: "failing" | "warning" | "incomplete" | "unchecked" | "ok" | "inactive";
  health_reason: string;
}

export interface ProvidersResponse {
  paid_operations_enabled: boolean;
  public_ip: string;
  types: Record<ProviderKind, Choice[]>;
  purposes?: Choice[];
  providers: Provider[];
  can_edit: boolean;
}

export interface PlacementServerOption {
  id: number;
  name: string;
  provider: string;
  status: string;
  sites: number;
  capacity: number;
  subnet24: string;
  asn: string;
  tunnel: boolean;
  tunnel_provider: number | null;
  warnings: string[];
}

/** Where a site runs: its server and DNS account (GET /sites/<id>/placement/); not a link placement */
export interface SitePlacement {
  deployed: boolean;
  server: { manual: boolean; id: number | null; name: string | null; reason: string; options: PlacementServerOption[] };
  dns: {
    manual: boolean;
    locked: boolean;
    id: number | null;
    name: string | null;
    reason: string;
    /** network sites on the chosen account and the NS pair it gives its zones ("" before its first zone) */
    sites: number;
    nameservers: string;
    options: { id: number; name: string; api_type: string; zones: number; max_zones: number | null; sites: number; nameservers: string }[];
  };
  conflict: string;
}

export interface Project {
  id: number;
  name: string;
  description: string;
  owner: number;
  owner_name: string;
  members: { id: number; username: string }[];
  sites: number;
  domains: number;
  /** owner or admin: may rename, share, transfer and delete */
  can_manage: boolean;
  created_at: string;
}

export interface UserRow {
  id: number;
  username: string;
  email: string;
  role: "admin" | "operator";
  is_active: boolean;
  otp_enabled: boolean;
  last_login: string | null;
  date_joined: string;
  projects: { id: number; name: string; owner: boolean }[];
}

export interface Invite {
  id: number;
  email: string;
  role: "admin" | "operator";
  projects: number[];
  created_by: string | null;
  created_at: string;
  expires_at: string;
  accepted_at: string | null;
  accepted_by: string | null;
  revoked_at: string | null;
  is_open: boolean;
  /** only in the response that created it: the platform keeps just a hash */
  url?: string;
}

export interface DataForSeoSettings {
  has_key: boolean;
  login: string;
  is_active: boolean;
  last_check: { ok?: boolean; error?: string; balance?: number; login?: string; checked_at?: string };
  updated_at: string;
}

export interface ClaudeSettings {
  has_key: boolean;
  key_hint: string;
  model: string;
  models: Choice[];
  is_active: boolean;
  last_check: { ok?: boolean; error?: string; model?: string; display_name?: string; checked_at?: string };
  updated_at: string;
}
