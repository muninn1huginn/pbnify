/** What the Internal Linking tabs share: the API's shapes, the labels and colours, the query keys, starting a run. */
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { post } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";

export type Issue = { code: string; severity: "error" | "warning" | "info"; message: string; count: number; pages: string[]; target?: string };
export type Run = {
  id: number;
  kind: "analyze" | "suggest" | "auto" | "apply" | "rollback";
  dry_run: boolean;
  status: "running" | "done" | "failed" | "cancelled";
  job: number | null;
  job_status: string | null;
  release: string;
  stats: Record<string, number>;
  error: string;
  by: string;
  rolled_back: number | null;
  created_at: string;
  finished_at: string | null;
  summary: Record<string, unknown>;
  issues?: Issue[];
  result?: { pages?: { path: string; error: string; revision?: number | null; links?: { target: string; anchor?: string; error?: string }[] }[] } & Record<string, unknown>;
};
export type Status = "proposed" | "approved" | "rejected" | "applied" | "failed" | "rolled_back";
export type Suggestion = {
  id: number;
  source: string;
  target: string;
  anchor: string;
  anchor_type: string;
  context: string;
  score: number;
  signals: Record<string, number>;
  reasons: string[];
  warnings: string[];
  status: Status;
  error: string;
  decided_by: string;
  live: boolean;
};
export type Settings = {
  enabled: boolean;
  mode: "analyze" | "suggest" | "auto";
  max_links_per_run: number;
  max_links_per_source: number;
  max_links_per_target: number;
  max_content_links: number;
  min_score: number;
  auto_min_score: number;
  weights: Record<string, number>;
  anchor_types: string[];
  anchor_repeat_share: number;
  include_paths: string[];
  exclude_paths: string[];
  page_types: string[];
  strip_query: string[];
  min_inbound: number;
  max_outbound: number;
  max_depth: number;
  link_noindex: boolean;
  rescan_hours: number;
  schedule_hours: number;
  publish: "draft" | "publish";
  ai_enabled: boolean;
  ai_max_calls_per_run: number;
  ai_max_cost_per_run: string;
  ai_max_tokens_per_call: number;
  ai_batch_size: number;
  ai_cache_enabled: boolean;
  ai_fallback_only: boolean;
  can_edit_ai: boolean;
  anchor_choices: string[];
  signals: string[];
};
export type Overview = {
  domain: string;
  pages: number;
  links: number;
  orphans: number;
  broken: number;
  suggestions: Record<Status, number>;
  last_run: Run | null;
  last_scan: Run | null;
  ai: { enabled: boolean; calls: number; cost_usd: string };
  settings: Settings;
};
export type PageRow = { path: string; title: string; h1: string; page_type: string; inbound: number; content_inbound: number; outbound: number; content_outbound: number; depth: number | null; words: number; noindex: boolean; canonical: string; in_sitemap: boolean; editable: boolean };
export type GraphNode = { id: string; title: string; inbound: number; depth: number | null; orphan: boolean };
export type Graph = { nodes: GraphNode[]; edges: { source: string; target: string; content: boolean }[]; total: number };
export type Edge = { page: string; anchor: string; in_content: boolean; status: number | null; hops: number; final: string; rel: string; count: number };


export const SEVERITY = { error: "red", warning: "orange", info: "blue" } as const;
export const STATUS_COLOR: Record<Status, string> = { proposed: "blue", approved: "indigo", rejected: "gray", applied: "teal", failed: "red", rolled_back: "gray" };
export const KIND_LABEL: Record<Run["kind"], string> = { analyze: "Analyze", suggest: "Suggest", auto: "Auto", apply: "Apply", rollback: "Rollback" };
export const ISSUE_FILTERS = [
  { value: "", label: "All pages" },
  { value: "orphan", label: "No inbound links" },
  { value: "menu_only", label: "Only menus link to it" },
  { value: "low_inbound", label: "Few inbound links" },
  { value: "many_outbound", label: "Too many links on it" },
  { value: "deep", label: "Deep or unreachable" },
  { value: "noindex", label: "noindex" },
];

export const key = (siteId: number, ...rest: unknown[]) => ["interlinking", siteId, ...rest];

export function useRun(siteId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { kind: Run["kind"]; dry_run?: boolean; full?: boolean; ids?: number[]; undo?: number }) => post<Run>("/interlinking/runs/", { site: siteId, ...body }),
    onSuccess: (r) => (notifyOk(`${KIND_LABEL[r.kind]} run #${r.id}: ${r.status}`), qc.invalidateQueries({ queryKey: ["interlinking", siteId] })),
    onError: notifyError,
  });
}
