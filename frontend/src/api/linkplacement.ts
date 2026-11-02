import type { Choice } from "./models";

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
  /** the donor's page the link is on (live) or goes on, as an address; "" while a new page has none yet */
  page_url: string;
  /** that page in the preview of the current revision, while one is built */
  preview_url: string;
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
  can: { edit: boolean; prepare: boolean; submit: boolean; approve: boolean; deploy: boolean; rollback: boolean; unpublish: boolean; verify: boolean; delete: boolean };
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
