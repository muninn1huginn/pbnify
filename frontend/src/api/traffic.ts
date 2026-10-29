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
