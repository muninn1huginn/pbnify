/** Types and formatting the Costs tabs share (shapes: apps/costs/ledger.py, overview.py and usage.py). */
import { Text, Tooltip } from "@mantine/core";

export type PriceSource = "registrar" | "purchase" | null;
export type Budget = { bucket: string; label?: string; limit: string | null; spent: string };
export type Bucket = "domains" | "servers" | "claude" | "dataforseo";
export const BUCKETS: Bucket[] = ["domains", "servers", "claude", "dataforseo"];
export const BUCKET_LABEL: Record<string, string> = { domains: "Domains", servers: "Servers", claude: "Claude", dataforseo: "DataForSEO" };
export type KindRow = { bucket: string; kind: string; calls: number; amount: string };

export type ServerRow = {
  id: number;
  name: string;
  provider: string;
  provider_id: number;
  provider_type: string;
  status: string;
  region: string;
  ipv4: string | null;
  ssh_host: string;
  asn: string;
  ingress: string;
  capacity: number;
  sites: number;
  live_sites: number;
  utilization_pct: number | null;
  monthly_cost: string;
  cost_source: string;
  cost_per_site: string | null;
  idle: boolean;
  unpriced: boolean;
  projects: { id: number | null; name: string; sites: number }[];
  disk_pct: number | null;
  ram_pct: number | null;
  resources_at: string | null;
  paid_until: string | null;
  created_at: string;
};

export type DomainRow = {
  id: number;
  name: string;
  status: string;
  source: string;
  registered: boolean;
  project_id: number | null;
  project: string | null;
  registrar_id: number | null;
  registrar: string | null;
  site_id: number | null;
  site_status: string | null;
  server: string | null;
  expires_at: string | null;
  days_left: number | null;
  auto_renew: boolean;
  renewal_price: string | null;
  renewal_years: number | null;
  yearly_cost: string | null;
  price_source: PriceSource;
  purchase_price: string | null;
  purchased_at: string | null;
  synced_at: string | null;
  lapsing: boolean;
  /** the registry check (apps/domains/health.py); null: never checked */
  health: "ok" | "warning" | "critical" | "unknown" | null;
  health_problems: { code: string; severity: "critical" | "warning"; message: string }[];
  health_checked_at: string | null;
  registry_statuses: string[];
  can_renew: boolean;
  can_set_auto_renew: boolean;
};

export type SyncState = {
  id: number;
  name: string;
  api_type: string;
  synced_at?: string;
  ok?: boolean;
  error?: string;
  unsupported?: boolean;
  updated?: number;
  not_in_platform?: string[];
  missing_at_registrar?: string[];
  month_to_date?: string | null;
  credit?: string | null;
};

export type Overview = {
  today: string;
  summary: {
    total_monthly: string;
    run_rate_monthly: string;
    servers_monthly: string;
    proxies_monthly: string;
    api_30d: string;
    proxies: number;
    spent_month_by_bucket: Record<string, string>;
    domains_monthly: string;
    domains_yearly: string;
    annual: string;
    next_12_months: string;
    at_risk_12_months: string;
    live_sites: number;
    per_live_site: string | null;
    servers: number;
    idle_servers: number;
    idle_monthly: string;
    domains: number;
    spent_month: string;
    billed_month_to_date: string | null;
  };
  quality: { unpriced_servers: string[]; unpriced_proxies: string[]; at_risk_domains: string[]; unchecked_domains: number; unpriced_domains: number; estimated_domains: number; never_synced_domains: number };
  providers: { provider: string; provider_id: number; servers: number; sites: number; monthly: string; idle_servers: number; idle_monthly: string }[];
  proxies: { id: number; name: string; api_type: string; purposes: string[]; monthly_cost: string; unpriced: boolean }[];
  projects: { project: string; project_id: number | null; sites: number; servers_monthly: string; domains_monthly: string; api_30d: string; monthly: string; per_site: string | null; share_pct: number | null }[];
  api: {
    days: number;
    by_bucket: Record<string, string>;
    this_month: Record<string, string>;
    kinds: KindRow[];
    top_sites: { site_id: number | null; label: string; project: string | null; claude: string; dataforseo: string; total: string }[];
    estimated: boolean;
  };
  top_servers: ServerRow[];
  forecast: { month: string; servers: string; domains_auto: string; domains_manual: string; api: string; total: string }[];
  history: { month: string; values: Record<string, number> }[];
  buckets: string[];
  budgets: Budget[];
  lapsing: Pick<DomainRow, "id" | "name" | "registrar" | "project" | "expires_at" | "days_left" | "renewal_price" | "renewal_years" | "purchase_price">[];
  recent: { id: number; at: string; bucket: string; kind: string; label: string; amount: string; currency: string; site_id: number | null }[];
  sync: { registrars: SyncState[]; hosting: SyncState[] };
};

export type UsageRow = {
  site_id: number | null;
  site: string;
  project_id: number | null;
  project: string | null;
  calls: number;
  total: string;
} & Record<Bucket, string>;

export type Usage = {
  month: string;
  months: string[];
  /** the months shown (yyyy-mm-01), newest first: their charges summed */
  selected: string[];
  /** month (yyyy-mm-01) → what it charged in all */
  month_totals: Record<string, string>;
  buckets: { value: Bucket; label: string }[];
  rows: UsageRow[];
  kinds: KindRow[];
  totals: Record<Bucket | "total", string> & { calls: number };
  estimated: boolean;
};

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
export const usd = (v: string | number | null | undefined, digits = 2) =>
  v == null ? "—" : `$${Number(v).toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
export const monthLabel = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: "short", year: "2-digit" });

/** Where a price comes from: the registrar's API, or the purchase price as an estimate. */
export function SourceMark({ source }: { source: PriceSource }) {
  if (source !== "purchase") return null;
  return (
    <Tooltip label="Estimate: the purchase price. Sync reads the registrar's renewal price where its API has one.">
      <Text span size="xs" c="dimmed">
        {" "}
        est.
      </Text>
    </Tooltip>
  );
}
