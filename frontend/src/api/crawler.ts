import type { Choice } from "./models";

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
