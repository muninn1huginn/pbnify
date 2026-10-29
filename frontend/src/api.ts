export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, body: unknown) {
    super(ApiError.describe(body) || `HTTP ${status}`);
    this.status = status;
    this.body = body;
  }

  static describe(body: unknown): string {
    if (!body || typeof body !== "object") return "";
    const b = body as Record<string, unknown>;
    if (typeof b.detail === "string") return b.detail;
    return Object.entries(b)
      .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : String(v)}`)
      .join("; ");
  }
}

function csrfToken(): string {
  return document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/)?.[1] ?? "";
}

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const res = await fetch(`/api${path}`, {
    method,
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      ...(init.body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(method !== "GET" ? { "X-CSRFToken": csrfToken() } : {}),
    },
    body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

/** multipart/form-data (file uploads): the browser sets the boundary, errors read like api()'s. */
export async function postForm<T>(path: string, form: FormData): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method: "POST",
    credentials: "same-origin",
    headers: { Accept: "application/json", "X-CSRFToken": csrfToken() },
    body: form,
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, data);
  return data as T;
}

export const post = <T>(path: string, body: unknown = {}) => api<T>(path, { method: "POST", body });
export const patch = <T>(path: string, body: unknown) => api<T>(path, { method: "PATCH", body });
export const put = <T>(path: string, body: unknown) => api<T>(path, { method: "PUT", body });

export function qs(params: Record<string, string | number | undefined | null>): string {
  const entries = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "");
  return entries.length ? "?" + new URLSearchParams(entries.map(([k, v]) => [k, String(v)])).toString() : "";
}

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

export interface Placement {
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

// --- crawler access ------------------------------------------------------------------
export type CrawlerAction = "allow" | "forbid" | "throttle" | "log" | "not_found" | "gone" | "error" | "unavailable";
export type ExperimentEnvironment = "controlled" | "sandbox" | "all_traffic";

export interface CrawlerRule {
  id: number;
  name: string;
  category: string;
  pattern: string;
  match: "contains" | "regex";
  action: CrawlerAction;
  enabled: boolean;
  retry_after: number;
  rate_events: number;
  rate_window: number;
  sample_user_agent: string;
  notes: string;
  sites_overridden: number;
  updated_at: string;
}

/** Every request from a Network Sources group answered alike, whatever its User-Agent (search engines exempt). */
export interface NetworkRule {
  id: number;
  name: string;
  group: string;
  action: CrawlerAction;
  enabled: boolean;
  retry_after: number;
  notes: string;
  /** the group's enabled networks now: 0 answers nobody */
  networks: number;
  sites_overridden: number;
  updated_at: string;
}

/** A gate: its sites open only to these clients; everyone else gets the template's answer (apps.crawlers AccessGate). */
export interface AccessGate {
  id: number;
  name: string;
  enabled: boolean;
  /** registry rules let in by User-Agent */
  rules: number[];
  /** published IP lists let in by address */
  lists: number[];
  /** Network Sources groups let in by address */
  groups: string[];
  template: number;
  retry_after: number;
  notes: string;
  site_ids: number[];
  updated_at: string;
}

/** A published IP list, read from its URL daily (Google's groups, Bing, OpenAI, or any list in that form). */
export interface IpList {
  id: number;
  name: string;
  label: string;
  url: string;
  builtin: boolean;
  prefixes: number;
  fetched_at: string | null;
  error: string;
  gates: number;
}

export interface CrawlerOverview {
  categories: Choice[];
  actions: Choice[];
  matches: Choice[];
  search_engine_tokens: string[];
  rules: number;
  enabled: number;
  deployed_count: number;
  /** sites waiting for an apply: how many, and the first few by name (the page never carries every site) */
  pending_count: number;
  pending_sample: { id: number; domain: string }[];
  running_experiments: number;
  network_rules: number;
  network_rules_enabled: number;
  gates: number;
  /** the statuses a gate may answer with */
  gate_statuses: number[];
  /** what a network rule may do (no 429: that is a User-Agent rule's rate limit) */
  network_actions: Choice[];
  /** answering action → the HTTP status it responds with (in precedence order) */
  action_statuses: Partial<Record<CrawlerAction, number>>;
  environments: Choice[];
  purposes: Choice[];
  template_statuses: { value: number; label: string; action: CrawlerAction | null }[];
  sources: number;
  sources_enabled: number;
  templates: number;
  default_templates: Record<string, { id: number; name: string }>;
}

/** A deployed site, as /crawler/sites/ finds it (searched on the server). */
export interface CrawlerSite {
  id: number;
  domain: string;
  server: string;
}

export interface NetworkSource {
  id: number;
  name: string;
  group: string;
  purpose: string;
  cidr: string;
  enabled: boolean;
  notes: string;
  experiments: number;
  updated_at: string;
}

export interface TemplateVersion {
  id: number;
  number: number;
  html: string;
  css: string;
  headers: Record<string, string>;
  note: string;
  created_by: string | null;
  created_at: string;
}

export interface ResponseTemplate {
  id: number;
  name: string;
  status: number;
  description: string;
  is_default: boolean;
  builtin: boolean;
  current: TemplateVersion | null;
  versions: number;
  variants: number;
  updated_at: string;
}

export interface TemplatePreview {
  status: number;
  body: string;
  headers: Record<string, string>;
  bytes: number;
  caddy: string;
}

export interface SimulationRow {
  address: string;
  ip: string | null;
  source: number | null;
  client: string;
  ua: string;
  action: CrawlerAction | null;
  status: number;
  answered_by: "policy" | "site";
  rule: string | null;
  rule_source: string | null;
  template: { id: number; name: string; version: number } | null;
  scoped: boolean;
}

export interface ApplyResult {
  domain?: string;
  ok: boolean;
  rolled_back?: boolean;
  validated?: boolean;
  error?: string;
  warnings?: string[];
  skipped?: string;
  at?: string;
  probes?: ProbeCheck[];
}

/** One answer checked after an apply: the status the policy says, and the template's exact page. */
export interface ProbeCheck {
  name: string;
  ua: string;
  expected: number;
  got?: number;
  template: string | null;
  template_ok: boolean | null;
  scoped: boolean;
  ok: boolean;
  ms?: number;
  error?: string;
}

export interface Rollout {
  id: number;
  reason: string;
  status: "pending" | "running" | "succeeded" | "halted";
  site_ids: number[];
  batch_size: number;
  results: Record<string, ApplyResult>;
  created_by: string | null;
  created_at: string;
  finished_at: string | null;
  failed: number;
  done: number;
}

export interface ExperimentVariant {
  key: string;
  name: string;
  action: CrawlerAction;
  weight: number;
  template?: number | null;
  template_name?: string | null;
}

export interface Experiment {
  id: number;
  name: string;
  hypothesis: string;
  status: "draft" | "running" | "stopped";
  environment: ExperimentEnvironment;
  sources: number[];
  rules: number[];
  sites: number[];
  variants: ExperimentVariant[];
  seed: string;
  started_at: string | null;
  stopped_at: string | null;
  created_at: string;
  site_count: number;
}

export interface VariantMetrics {
  requests: number;
  statuses: Record<string, number>;
  p50_ms: number | null;
  p95_ms: number | null;
  false_blocks: number;
  search_engines_blocked: number;
  repeats: number;
  repeat_rate: number | null;
}

export interface ExperimentResults {
  seed: string;
  status: string;
  started_at: string | null;
  variants: (ExperimentVariant & {
    sites: string[];
    samples: number;
    all: VariantMetrics;
    test: VariantMetrics;
    server: { cpu_pct: number | null; ram_pct: number | null; caddy_rss_mb: number | null; caddy_cpu_pct: number | null };
    /** answers probed at collection (real servers): status as the policy says; templated ones, the exact page */
    probes: { checked: number; ok: number; template_checked: number; template_ok: number; failures: string[] };
    template: { id: number; name: string } | null;
  })[];
  assignments: { site: string; variant: string; bucket: number; assigned_at: string }[];
}

export interface CrawlerChange {
  id: number;
  at: string;
  actor: string;
  action: string;
  object: string;
  details: Record<string, unknown>;
}

export interface CrawlerPolicyEntry {
  rule: number;
  name: string;
  category: string;
  action: CrawlerAction;
  source: string;
  template: string | null;
}

export interface SiteCrawlerPolicy {
  site: number;
  domain: string;
  deployed: boolean;
  logging: boolean;
  entries: CrawlerPolicyEntry[];
  /** a controlled experiment: what its test sources get instead */
  scoped: { scope: string[]; entries: CrawlerPolicyEntry[] } | null;
  overrides: Record<string, CrawlerAction>;
  /** network rules in force on the site, decided by client address before everything else */
  networks: { rule: number; name: string; action: CrawlerAction; source: string; networks: number; template: string | null }[];
  network_overrides: Record<string, CrawlerAction>;
  /** the gate the site is behind: only what it lets in gets through */
  gate: { id: number; name: string; action: CrawlerAction; status: number; user_agents: number; networks: number; template: string | null } | null;
  caddy: string;
  pending: boolean;
  applied_at: string | null;
  has_previous: boolean;
  last_result: ApplyResult & { via?: string };
}

// --- AI Generator ----------------------------------------------------------------------------------------
export type AiBlockType = "heading" | "paragraph" | "list" | "faq" | "callout" | "cta" | "quote";
export type AiBlock = { type: AiBlockType; text: string; level: number; items: string[]; qa: { q: string; a: string }[]; href: string };
export type AiContent = {
  title: string;
  summary: string;
  meta_description: string;
  slug: string;
  blocks: AiBlock[];
  claims: { claim: string; basis: "verified_fact" | "general_knowledge" | "needs_source" }[];
  media?: AiMediaRef[];
};
export type AiHeaderButton = { label: string; href: string };
export type AiSpec = {
  site: number;
  brand_name: string;
  topic: string;
  subtopics: string[];
  keywords: AiKeyword[];
  audience: string;
  countries: string[];
  content_policy: string;
  facts: Record<string, string>;
  contacts: Record<string, string>;
  legal_disclosures: string;
  primary_locale: string;
  extra_locales: string[];
  x_default: boolean;
  page_target: number;
  page_mix: Record<string, number>;
  builder?: string; // always "jinja" for now; the field stays for other engines later
  design_brief: string;
  header_buttons: AiHeaderButton[];
  model: string;
  tone: string;
  length: string;
  forbidden_claims: string;
  quality_threshold: number;
  budget_cap_usd: string;
  review_blueprint: boolean;
  updated_at?: string;
};
export type AiIssue = { severity: "blocker" | "warning"; code: string; message: string };
export type AiPage = {
  id: number;
  run: number;
  site: number;
  logical_id: string;
  locale: string;
  page_type: string;
  category_id: string;
  slug: string;
  title: string;
  status: string;
  position: number;
  attempts: number;
  error: string;
  current_revision: number | null;
  approved_revision: number | null;
  is_approved: boolean;
  qa: { score?: number; issues?: AiIssue[]; revision?: number; seo?: SeoQa };
  seo: AiPageSeoSummary | null;
};
export type AiPageSeoSummary = {
  primary: string;
  keywords: number;
  serp: number;
  competitors: number;
  terms: number;
  structure: "approved" | "auto" | "draft" | null;
  questions: number;
  state: string;
  error: string;
  score: number | null;
};
export type AiRevision = {
  id: number;
  number: number;
  author_kind: "ai" | "operator";
  author: string | null;
  model: string;
  note: string;
  created_at: string;
  hash: string;
  prompt_version: number | null;
  content: AiContent;
};
export type AiPageDetail = AiPage & {
  brief: string;
  revisions: AiRevision[];
  approvals: { decision: string; approver: string | null; revision: number | null; notes: string; at: string }[];
};
export type AiRelease = {
  id: number;
  number: number;
  status: "built" | "approved" | "deployed" | "superseded";
  content_hash: string;
  pages: number;
  excluded: { logical_id: string; locale: string; why: string }[];
  locales: string[];
  problems: string[];
  seo_audit: { pages?: number; errors?: string[]; warnings?: string[] };
  files: number;
  approved_by: string | null;
  approved_at: string | null;
  deployed_release: string;
  created_at: string;
  preview_url: string | null;
};
export type AiEstimate = {
  is_estimate: true;
  counted_with_api: boolean;
  model: string;
  logical_pages: number;
  locales: string[];
  localized_urls: number;
  page_mix: Record<string, number>;
  mode: string;
  steps: { step: string; calls: number; input_tokens: number; output_tokens: number; usd: string; batch: boolean }[];
  usd: string;
  budget_cap_usd: string;
  within_budget: boolean;
  problems: Record<string, string>;
};
/** What adding a language to a written draft would cost, and why it cannot be added. */
export type AiLocaleEstimate = {
  is_estimate: true;
  locale: string;
  pages: number;
  mode: string;
  usd: string;
  spent_usd: string;
  budget_cap_usd: string;
  problems: string[];
};
export type AiBlueprint = {
  tagline: string;
  description: string;
  categories: { id: string; title: string; slug: string; description: string }[];
  pages: {
    id: string;
    page_type: string;
    category_id: string;
    title: string;
    slug: string;
    intent: string;
    brief: string;
    outline: string[];
    meta_description: string;
    keywords?: string[];
  }[];
  navigation: string[];
  _problems?: string[];
};
export type AiRun = {
  id: number;
  site: number;
  status: string;
  error: string;
  created_at: string;
  finished_at: string | null;
  started_by: string | null;
  job: number | null;
  cost_usd: string;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  estimate: Partial<AiEstimate>;
  batch_id: string;
  pause_requested: boolean;
  cancel_requested: boolean;
  budget_cap_usd: string;
  model: string;
  locales: string[];
  pages_by_status: Record<string, number>;
  pages_total: number;
  retry_count: number;
};
export type AiRunDetail = AiRun & {
  blueprint: { version: number; data: AiBlueprint; author_kind: string } | null;
  pages: AiPage[];
  releases: AiRelease[];
  tokens: Record<string, unknown>;
  design: {
    revision: number | null;
    buttons: { label: string; href: string; variant: string }[];
    has_css: boolean;
    problems: string[];
    not_done: string[];
  };
  usage: { step: string; calls: number }[];
  prompts: Record<string, number>;
  look_seed: string;
};
export type AiSiteSpec = { spec: AiSpec | null; default_mix: Record<string, number>; runs: AiRun[]; site_kind: string; domain: string; site_status: string; look_seed: string };
export type AiMeta = {
  models: Choice[];
  default_model: string;
  priced_models: string[];
  page_types: string[];
  block_types: AiBlockType[];
  lengths: Choice[];
  can_approve: boolean;
  provider: string;
  stock: boolean;
  image_generation: boolean;
  licenses: Choice[];
};
export type AiMedia = {
  id: number;
  site: number;
  source_kind: "upload" | "stock" | "generated";
  provider: string;
  filename: string;
  mime: string;
  width: number;
  height: number;
  size: number;
  sha256: string;
  license: string;
  license_proof_url: string;
  attribution: string;
  expires_at: string | null;
  allowed_domains: string[];
  original_url: string;
  depicts_real_people: boolean;
  shows_third_party_brands: boolean;
  alt: Record<string, string>;
  status: "pending" | "approved" | "rejected";
  notes: string;
  rights_confirmed_by: string | null;
  rights_confirmed_at: string | null;
  created_at: string;
  problems: string[];
  url: string;
};
export type AiMediaRef = { asset: number; placement: "hero" | "inline"; alt: string; caption: string };
export type AiPrompt = {
  id: number;
  slug: string;
  purpose: string;
  description: string;
  system: string;
  template: string;
  default_system: string;
  default_template: string;
  placeholders: string[];
  placeholders_system: string[];
  updated_at: string | null;
  updated_by: string | null;
};

// --- SEO of AI pages ----------------------------------------------------------------------------------------
export type AiKeyword = { keyword: string; volume: number | null; primary?: boolean };
export type SeoHeading = { level: number; text: string };
export type SeoTermStatus = "missing" | "too_few" | "in_range" | "too_many";
export type SeoTerm = {
  key: string;
  term: string;
  n: number;
  df: number;
  coverage: number;
  weight: number;
  avg: number;
  importance: "must" | "should" | "lsi";
  range: [number, number];
  typical: number;
  rate_median: number;
  tfidf: number;
  percentile: number;
  counts: number[];
  count: number;
  status: SeoTermStatus;
};
export type SeoStats = {
  h2?: number;
  h3?: number;
  h4?: number;
  paragraphs?: number;
  images?: number;
  lists?: number;
  tables?: number;
  questions?: number;
  readability?: number | null;
  grade?: number | null;
};
export type SeoCompetitor = { url: string; domain: string; title: string; h1: string; headings: SeoHeading[]; words: number; error: string; stats: SeoStats; seo_score: number };
export type SeoSerpRow = {
  url: string;
  domain: string;
  title: string;
  description: string;
  position: number | null;
  keywords: { keyword: string; position: number }[];
  manual?: boolean;
  words?: number;
  error?: string;
};
export type SeoRange = { median: number; range: [number, number] };
export type SeoTargets = {
  pages?: number;
  words?: SeoRange;
  h2?: SeoRange;
  h3?: SeoRange;
  paragraphs?: SeoRange;
  images?: SeoRange;
  lists?: SeoRange;
  tables?: SeoRange;
  tables_on?: number;
  lists_on?: number;
  faq_on?: number;
  faq_questions?: number;
};
export type SeoGroup = { text: string; level: number; competitors: number; also: string[]; first: number };
/** What a site's and a page's research both have. */
export type SeoResearchBase = {
  state: "idle" | "serp" | "pages" | "structure";
  error: string;
  job: number | null;
  keywords: AiKeyword[];
  serp: SeoSerpRow[];
  selected_urls: string[];
  competitors: SeoCompetitor[];
  terms: SeoTerm[];
  terms_info: { competitors?: number; median_words?: number; background?: number };
  questions: { question: string; keywords: string[] }[];
  selected_questions: string[];
  cost_usd: string;
  max_competitors: number;
  dataforseo: boolean;
  location_code: number | null;
  location_name: string;
  language_code: string;
  device: "desktop" | "mobile";
  se_domain: string;
  languages: Record<string, string>;
  term_plan: Record<string, number>;
  excluded_terms: string[];
  targets: SeoTargets;
  groups: SeoGroup[];
  docs: string[];
  progress: { total: number; done: number; failed: number };
  depth: number;
};
export type SeoCheck = { code: string; ok: boolean; level: "error" | "warning" | "info"; message: string };
export type SeoQa = {
  score: number;
  checks: SeoCheck[];
  keywords: {
    keyword: string;
    volume: number | null;
    primary: boolean;
    title: boolean;
    meta: boolean;
    first_100: boolean;
    headings: number;
    slug: boolean | null;
    count: number;
    density: number;
    status: "missing" | "ok" | "too_many";
  }[];
  words: number;
  target_words: number;
};
export type PageSeo = SeoResearchBase & {
  page: number;
  primary: string;
  term_score: number | null;
  structure: SeoHeading[];
  structure_approved: boolean;
  structure_approved_at: string | null;
  structure_approved_by: string | null;
  target_words: number;
  target_words_effective: number;
  qa: SeoQa | null;
  missing_sections: SeoGroup[];
};
export type SiteResearch = SeoResearchBase & { countries: string[]; locale: string };

// --- Link Placement (apps.linkplacement) ---------------------------------------------
export type LpType = "homepage" | "existing_page" | "new_page";
export type LpStatus =
  | "draft"
  | "queued"
  | "analyzing"
  | "generating"
  | "ready_for_review"
  | "approved"
  | "deploying"
  | "published"
  | "failed"
  | "rolled_back";
export type LpNav = "none" | "footer" | "header";
export type LpLinkKind = "sponsored" | "affiliate" | "editorial";

export interface LpMeta {
  types: Choice[];
  statuses: Choice[];
  disclosures: Choice[];
  navs: Choice[];
  link_kinds: Choice[];
  acceptor_statuses: Choice[];
  models: Choice[];
  can_approve: boolean;
  is_admin: boolean;
}

export interface Acceptor {
  id: number;
  name: string;
  target_url: string;
  domain: string;
  topic: string;
  description: string;
  status: "active" | "inactive";
  /** admins only: operators who may use it; empty = everybody */
  allowed_users?: number[];
  placement_count: number;
  live_count: number;
  created_at: string;
  updated_at: string;
}

export interface LpDonor {
  id: number;
  domain: string;
  server: string | null;
  topic: string;
  locale: string;
  look: string;
  kind: string;
  status: string;
  health_ok: boolean;
  available: boolean;
  problems: string[];
}

export interface AnchorPlan {
  id: number;
  name: string;
  notes: string;
  status: "draft" | "running" | "done";
  created_by_name: string | null;
  counts: Partial<Record<LpStatus, number>>;
  created_at: string;
  updated_at: string;
}

export interface LpJobInfo {
  id: number;
  job_type: string;
  status: string;
  error: string;
  created_at: string;
  finished_at: string | null;
  steps?: { name: string; status: string; error: string }[];
}

export interface Placement {
  id: number;
  plan: number;
  plan_name: string;
  acceptor: number;
  acceptor_name: string;
  target_url: string;
  donor_site: number;
  donor_domain: string;
  anchor_text: string;
  placement_type: LpType;
  source_page_url: string;
  new_page_topic: string;
  new_page_path: string;
  nav_placement: LpNav;
  link_kind: LpLinkKind;
  disclosure_type: string;
  /** the page the link is on, from the current revision */
  page_path: string;
  link: { kind: LpLinkKind; type: LpType; target_url: string; anchor: string; page: string; rel: string; label: string; paid: boolean };
  duplicate_confirmed_at: string | null;
  status: LpStatus;
  error: string;
  suggestion: { relevance?: number; reason?: string; alternative_page?: string; new_page_topic?: string };
  in_site: boolean;
  revision: number | null;
  approved_revision_number: number | null;
  published_revision_number: number | null;
  submitted_at: string | null;
  approved_by_name: string | null;
  approved_at: string | null;
  deployed_release: string;
  published_at: string | null;
  last_verified_at: string | null;
  cost_usd: string;
  job_info: LpJobInfo | null;
  created_at: string;
  updated_at: string;
}

export interface LpBlock {
  type: "heading" | "paragraph" | "list";
  level: number;
  text: string;
  items: string[];
}

export interface LpChange {
  kind: "insert" | "new_page";
  anchor: string;
  url: string;
  rel: string;
  label: string;
  // insert
  file?: string;
  /** where the passage goes: after the section, or after its `after`-th paragraph */
  section?: { id: string; heading: string; after?: number };
  text?: string;
  // new page
  path?: string;
  title?: string;
  meta_description?: string;
  nav_label?: string;
  nav?: LpNav;
  blocks?: LpBlock[];
  template_file?: string;
}

export interface LpCheck {
  code: string;
  ok: boolean;
  severity?: "blocker" | "warning";
  detail: string;
}

export interface LpRevision {
  id: number;
  number: number;
  change: LpChange;
  content_hash: string;
  author_kind: "ai" | "operator";
  author: string | null;
  model: string;
  prompt_version: number | null;
  analysis: { reason?: string; relevance?: number; section_id?: string; sections?: { id: string; heading: string; words: number; points?: { after: number; excerpt: string }[] }[] };
  checks: LpCheck[];
  note: string;
  created_at: string;
}

export interface PlacementDetail extends Placement {
  current: LpRevision | null;
  approved: LpRevision | null;
  published: LpRevision | null;
  preview: { available: boolean; url: string | null; before_url: string | null; path: string; revision: number | null; notes: string[]; changed: number };
  /** The published page on the donor site (null until the placement is in the site) */
  live_url: string | null;
  revisions: { id: number; number: number; author_kind: string; author: string | null; note: string; created_at: string; content_hash: string }[];
  verifications: { id: number; ok: boolean; http_status: number | null; release: string; url: string; checks: LpCheck[]; checked_at: string }[];
  job: LpJobInfo | null;
  can: { edit: boolean; prepare: boolean; submit: boolean; approve: boolean; deploy: boolean; rollback: boolean; unpublish: boolean; verify: boolean };
}

export interface LpDiff {
  available: boolean;
  more: number;
  files: { file: string; new: boolean; lines: string[]; truncated: boolean }[];
}

export interface LpJob extends LpJobInfo {
  placement: number;
  placement_name: string;
  progress: [number, number];
  step: string;
}

export interface LpSettings {
  link_rel: string;
  disclosure_labels: Record<string, Record<string, string>>;
  max_parallel: number;
  max_per_site: number;
  default_nav: LpNav;
  model: string;
  new_page_words: number;
  daily_verify: boolean;
}

export interface LpPageCheck {
  path: string;
  exists: boolean;
  title?: string;
  status?: number | null;
  error?: string;
  suggest: "homepage" | "existing_page" | "new_page" | "";
  topic?: string;
  detail?: string;
}

export interface LpDuplicate {
  blocking: boolean;
  placement: number | null;
  reason: string;
}

export interface LpImportResult {
  rows: { line: number; ok: boolean; errors: Record<string, string>; duplicates: LpDuplicate[]; donor: string; acceptor: string; anchor: string; type: string; page: string }[];
  applied: boolean;
  why?: string;
  created: number[];
  started: number;
  errors: number;
  duplicates: number;
}

// --- Notification Center ------------------------------------------------------------------
export type Severity = "info" | "success" | "warning" | "critical";
export type NotifyChannel = "in_app" | "telegram" | "email";

export interface NotificationItem {
  id: number;
  event_type: string;
  event_label: string;
  module: string;
  severity: Severity;
  title: string;
  message: string;
  object: string;
  target_url: string;
  occurrences: number;
  created_at: string;
  last_seen_at: string;
  read_at: string | null;
  acknowledged_at: string | null;
  is_incident: boolean;
  resolved_at: string | null;
  needs_ack: boolean;
}

export interface UnreadCount {
  unread: number;
  critical: number;
  latest: NotificationItem[];
}

export interface NotifyEventType {
  key: string;
  label: string;
  severity: Severity;
  incident: boolean;
}

export interface NotificationsMeta {
  modules: { module: string; label: string; events: NotifyEventType[] }[];
  severities: Choice[];
  channels: Choice[];
  delivery_statuses: Choice[];
  modes: Choice[];
  is_admin: boolean;
}

export interface NotifyRule {
  event_type: string;
  channel: NotifyChannel;
  enabled: boolean;
  minimum_severity: Severity;
  mode: "immediate" | "digest";
}

export interface NotifyProfile {
  email: string;
  account_email: string;
  digest_hour: number;
  quiet_start: string | null;
  quiet_end: string | null;
  telegram_linked: boolean;
  telegram_username: string;
  telegram_linked_at: string | null;
  /** a summary of the last day over Telegram, at the digest hour */
  daily_report: boolean;
}

export interface NotifyPreferences {
  rules: NotifyRule[];
  defaults: Record<NotifyChannel, Omit<NotifyRule, "event_type" | "channel">>;
  profile: NotifyProfile;
  /** event types silenced with the 🔕 button under a Telegram message, until a time */
  mutes: { id: number; event_type: string; until: string }[];
}

export interface NotifyChannelConfig {
  channel: "telegram" | "email";
  enabled: boolean;
  configured: boolean;
  last_check: { ok?: boolean; error?: string; checked_at?: string; bot_username?: string };
  updated_at: string;
  // telegram
  bot_username?: string;
  token_hint?: string;
  token_from_env?: boolean;
  // email
  host?: string;
  port?: number;
  username?: string;
  from_email?: string;
  use_tls?: boolean;
  use_ssl?: boolean;
  password_set?: boolean;
}

export interface NotifyDelivery {
  id: number;
  channel: "telegram" | "email";
  purpose: "notify" | "escalation";
  status: string;
  attempts: number;
  last_error: string;
  next_attempt_at: string | null;
  delivered_at: string | null;
  created_at: string;
  updated_at: string;
  recipient: string;
  notification: number;
  title: string;
  severity: Severity;
  event_type: string;
}

export interface NotifySettings {
  retention_days: number;
  group_window_minutes: number;
  escalation_minutes: number;
  max_attempts: number;
  max_per_user_hour: number;
  /** empty: links follow console_url */
  public_url: string;
  /** read-only: the console's own address (SITE_ADDRESS, set by deploy.sh --domain / --ip) */
  console_url?: string;
}

// --- traffic (apps.traffic, docs/TRAFFIC.md) -------------------------------------------------------------
/** Data Quality of a site's numbers (apps.traffic.report.quality), worst first */
export type TrafficQuality = "error" | "pending" | "stale" | "incomplete" | "catching_up" | "ok";
export interface TrafficTotals {
  /** page views of estimated people (a browser's User-Agent; not known bots, not unknown clients) */
  pageviews: number;
  /** distinct people summed over the days (a day's are distinct, the days' sum is not) */
  visitors: number;
  /** verified: the address is in Google's published ranges */
  googlebot: number;
  /** said they were Googlebot, verified or not */
  googlebot_claimed: number;
  /** verified Bingbot */
  bingbot: number;
  bot_requests: number;
  unknown_requests: number;
  human_requests: number;
  not_found: number;
  requests: number;
}
export interface TrafficDayPoint {
  date: string;
  pageviews: number;
  visitors: number;
  googlebot: number;
  bot_requests: number;
  not_found: number;
}
type SiteRef = { id: number; domain: string };
export interface TrafficSummary {
  days: number;
  now: TrafficTotals;
  before: TrafficTotals;
  series: TrafficDayPoint[];
  sites: number;
  signals: {
    googlebot_gone: (SiteRef & { last_seen: string | null })[];
    traffic_zero: (SiteRef & { before_per_day: number })[];
    not_found_spike: (SiteRef & { not_found: number; usual: number; cause: "links" | "scan"; paths: string[] })[];
    /** verified search engines answered 403/410/429/503 yesterday: a gate or rule cuts the indexing */
    search_engine_refused: (SiteRef & { refused: Record<string, number> })[];
    /** sites whose data cannot carry a signal now (not current, not complete, an error, lost log) */
    unsure: number;
    googlebot_verified: boolean;
  };
  quality: Record<Exclude<TrafficQuality, "incomplete">, number>;
  /** whether each bot's published ranges are known (no ranges: nobody is verified) */
  ranges: Record<string, boolean>;
  /** admins only: servers whose last collection missed sites, or that are not read for hours */
  stale_servers: { id: number; name: string; status: string; collected_at: string | null; error: string; failed_sites: number; logs_bytes: number | null }[];
  collected_at: string | null;
}
export interface TrafficSiteRow {
  id: number;
  domain: string;
  status: string;
  server: string;
  pageviews: number;
  visitors_per_day: number;
  googlebot: number;
  bot_requests: number;
  not_found: number;
  requests: number;
  googlebot_last: string | null;
  incomplete: boolean;
  trend: number[];
  quality: TrafficQuality;
}
export interface SiteTraffic {
  days: number;
  series: TrafficDayPoint[];
  totals: TrafficTotals & { bytes: number; visitors_per_day: number };
  pages: Record<string, number>;
  referrers: Record<string, number>;
  not_found_paths: Record<string, number>;
  bots: Record<string, number>;
  verified: Record<string, number>;
  /** turned away by a policy (403/410/429/503): by human / bot / unknown, and verified bots by name */
  refused: Record<string, number>;
  verified_refused: Record<string, number>;
  googlebot_last: string | null;
  first_googlebot_at: string | null;
  timeline: { bot: string; last: string; verified_last: string | null }[];
  new_pages: { path: string; first: string; last: string; hits: number }[];
  deploys: { at: string; job_id: number; kind: string; days_after: number; before: { pageviews: number; googlebot: number }; after: { pageviews: number; googlebot: number } }[];
  incomplete_days: string[];
  quality: TrafficQuality;
  collected_at: string | null;
  error: string;
  googlebot_verified: boolean;
}

// --- website migration (apps.migration, docs/MIGRATION.md) ---------------------------------------------
export interface Migration {
  site: number;
  source_url: string;
  source_host: string;
  mode: "full" | "selected";
  max_pages: number;
  status: "draft" | "analyzing" | "importing" | "built" | "approved" | "failed";
  error: string;
  analysis: {
    sitemap_urls?: number;
    forms?: number;
    logins?: boolean;
    uses_api?: boolean;
    js_rendered?: boolean;
    renderer_available?: boolean;
    will_not_move?: string[];
    /** what the isolated renderer did during the scan (rendering on) */
    render?: { rendered: number; render_failed: number; scripts_removed: number; blocked: string[] };
  };
  attested_by: string | null;
  attested_at: string | null;
  pages: { found: number; saved: number; failed: number; selected: number };
  assets: { saved: number; failed: number };
  bytes_downloaded: number;
  snapshot_hash: string;
  artifact_hash: string;
  approved_hash: string;
  report: {
    pages?: number;
    files?: number;
    pages_failed?: { url: string; error: string }[];
    assets_failed?: string[];
    cleanup?: Record<string, unknown>;
    url_map?: { from: string; to: string; moved: boolean }[];
    transform?: { rules?: Record<string, number>; pages_changed?: number; leftovers?: Record<string, Record<string, number>>; brand_images?: { page: string; src: string }[] };
  };
  approved_by: string | null;
  approved_at: string | null;
  /** the last build, as it would deploy */
  preview: string | null;
  task: { id: number; type: string; status: string; error: string } | null;
  profile: number | null;
  /** regular expressions allowed in the rules (admins switch it) */
  advanced: boolean;
  rules: number;
  rules_hash: string;
  translate: boolean;
  source_lang: string;
  /** the pages' own <html lang> when no source language is given */
  detected_lang: string;
  target_langs: string[];
  translate_mode: "replace" | "add";
  translate_metadata: boolean;
  translate_slugs: boolean;
  glossary: { term: string; translation: string }[];
  translation: { source_lang?: string; usd?: string; langs?: Record<string, { segments: number; translated: number; failed: number; batch?: number; batches?: number }>; failed?: { lang: string; text: string }[] };
  /** pages written by JavaScript opened by the isolated renderer (their copy is static: scripts removed) */
  render_js: boolean;
  renderer_available: boolean;
  /** no JavaScript at all on the new site, its own included (served with scripts forbidden) */
  strip_scripts: boolean;
}
export interface MigrationEstimate {
  source_lang?: string;
  langs: Record<string, { segments: number; to_translate: number; chars: number; usd: string }>;
  usd: string;
  problems: string[];
}
export interface BlockRewrite {
  id: number;
  page_id: number;
  lang: string;
  source: string;
  target: string;
  instruction: string;
  status: "writing" | "proposed" | "accepted" | "rejected" | "failed";
  error: string;
  created_at: string;
}
export interface MigrationSegment {
  source: string;
  target: string | null;
}
export interface MigrationPageRow {
  id: number;
  url: string;
  path: string;
  status: "found" | "saved" | "failed";
  selected: boolean;
  http_status: number | null;
  size: number;
  error: string;
}
export interface BrandReplacementProfile {
  id: number;
  project: number | null;
  name: string;
  old_brand: string;
  new_brand: string;
  old_domain: string;
  new_domain: string;
  old_company: string;
  new_company: string;
  old_email: string;
  new_email: string;
  old_phone: string;
  new_phone: string;
  dictionary: { find: string; replace: string }[];
}
export interface ReplacementRule {
  id: number;
  find: string;
  replace: string;
  kind: "text" | "domain" | "email" | "phone";
  match: "exact" | "ci" | "word" | "phrase" | "regex";
  scope: "everywhere" | "main" | "headings" | "navigation" | "metadata" | "contact";
  pages: number[];
  priority: number;
  enabled: boolean;
}
export interface MigrationDryRun {
  rules: { key: string; id: number; source: "rule" | "profile"; find: string; hits: number }[];
  pages: number;
  pages_changed: number;
  leftovers: Record<string, number>;
  rules_hash: string;
}
