/** The Content editor's API (apps/api/content.py). A page is named by its URL path, for both kinds of site. */
import { api, post, put } from "../../api";
import type { SourceKind } from "./extensions";

export type PageStatus = "original" | "draft" | "published" | "unpublished";

export type Capabilities = {
  kind: SourceKind;
  nodes: string[];
  fields: string[];
  html_mode: boolean;
  revert: boolean;
  discard: boolean;
  approval: string;
  notes: string[];
};

export type PageRow = { path: string; title: string; status: PageStatus; updated_at: string | null; locale?: string; page_type?: string };

export type Listing = {
  source: Capabilities;
  can_publish: boolean;
  pages: PageRow[];
  total: number;
  page: number;
  page_size: number;
};

export type Doc = { title: string; description: string; body: string; summary?: string };

export type Revision = { id: number; number: number; author: string; note: string; created_at: string; content_hash: string };

export type PageState = {
  path: string;
  status: PageStatus;
  document: Doc;
  original: Doc | null;
  revision: Revision | null;
  published: Revision | null;
  notes: string[];
  seo_notes: string[];
  /** links Link Placement adds to this page on every build: not part of the content */
  placements: { id: number; anchor: string; url: string; kind: "insert" | "new_page" }[];
  live_url: string | null;
};

export type HistoryRow = Revision & { document: Doc; published: boolean; current: boolean };

/** A restored or migrated site's own CSS (apps/cms/sitecss.py): after every page's own styles. */
export type SiteCss = {
  css: string;
  revision: number | null;
  published_revision: number | null;
  status: "none" | "draft" | "published";
  published_at: string | null;
  revisions: (Revision & { css: string })[];
  /** the properties it may set */
  properties: string[];
  job?: number | null;
};

export type CssRun = {
  id: number;
  prompt: string;
  status: string;
  status_label: string;
  summary: string;
  error: string;
  usd: string;
  changes: { kind: "css"; diff: string }[];
  checks: { level: string; message: string }[];
};

const base = (site: number) => `/sites/${site}/content`;
const q = (path: string) => `?path=${encodeURIComponent(path)}`;

export const contentApi = {
  list: (site: number, params: { q?: string; status?: string; page?: number }) => {
    const s = new URLSearchParams();
    if (params.q) s.set("q", params.q);
    if (params.status) s.set("status", params.status);
    if (params.page && params.page > 1) s.set("page", String(params.page));
    return api<Listing>(`${base(site)}/?${s}`);
  },
  open: (site: number, path: string) => api<PageState>(`${base(site)}/page/${q(path)}`),
  save: (site: number, path: string, document: Doc, baseRevision: number | null, note = "") =>
    put<PageState>(`${base(site)}/page/${q(path)}`, { document, base: baseRevision, note }),
  history: (site: number, path: string) => api<{ revisions: HistoryRow[] }>(`${base(site)}/revisions/${q(path)}`),
  restore: (site: number, path: string, revision: number) => post<PageState>(`${base(site)}/restore/`, { path, revision }),
  discard: (site: number, path: string) => post<PageState>(`${base(site)}/discard/`, { path }),
  revert: (site: number, path: string) => post<PageState>(`${base(site)}/revert/`, { path }),
  publish: (site: number, paths: string[]) => post<{ published: string[]; job: number | null; release?: number }>(`${base(site)}/publish/`, { paths }),
  preview: (site: number) => post<{ url: string | null }>(`${base(site)}/preview/`),
  css: (site: number) => api<SiteCss>(`${base(site)}/css/`),
  saveCss: (site: number, css: string, baseRevision: number | null) => put<SiteCss>(`${base(site)}/css/`, { css, base: baseRevision }),
  restoreCss: (site: number, revision: number) => post<SiteCss>(`${base(site)}/css/restore/`, { revision }),
  publishCss: (site: number) => post<SiteCss>(`${base(site)}/css/publish/`),
  /** the AI Editor's design edit: a run proposing the site's CSS (its diff in changes[0].diff) */
  askCss: (site: number, prompt: string, key: string) => post<CssRun>(`${base(site)}/css/ai/`, { prompt, key }),
  cssRun: (site: number, id: number) => api<CssRun>(`${base(site)}/css/ai/${id}/`),
  cssRunAction: (site: number, id: number, action: "apply" | "discard" | "cancel") => post<SiteCss | CssRun>(`${base(site)}/css/ai/${id}/${action}/`),
};

// --- AI Site Editor (apps/api/aieditor.py): a change asked in words, proposed, applied as the page's next revision ---
export type EditStatus = "queued" | "planning" | "proposed" | "clarify" | "failed" | "applied" | "discarded" | "stale" | "cancelled";

export type EditCheck = { level: "blocker" | "warning" | "info"; message: string };

export type EditChange = { kind: "field" | "block"; id: string; status: string; before: string; after: string };

export type EditRun = {
  id: number;
  path: string;
  prompt: string;
  status: EditStatus;
  status_label: string;
  summary: string;
  clarification: string;
  operations: { op: string; [k: string]: string }[];
  changes: EditChange[];
  checks: EditCheck[];
  blockers: string[];
  proposed: Doc | null;
  base_revision: number | null;
  applied_revision: number | null;
  error: string;
  usd: string;
  model: string;
  prompt_version: number | null;
  created_by: string | null;
  created_at: string;
  applied_by: string | null;
  applied_at: string | null;
  regenerated_from: number | null;
  job: number | null;
  /** the page is still what the plan was made on (only on a single run's GET) */
  current: boolean | null;
};

export type EditorInfo = {
  capabilities: { available: boolean; reason?: string; kind?: string; modes: Record<string, string>; not_supported: Record<string, string> };
  runs: EditRun[];
  estimate: { chars: number; too_large: boolean; usd: string; usd_max: string } | null;
};

const ai = (site: number) => `/sites/${site}/ai-editor`;

export const aiEditorApi = {
  info: (site: number, path: string) => api<EditorInfo>(`${ai(site)}/${q(path)}`),
  start: (site: number, path: string, prompt: string, key: string) => post<EditRun>(`${ai(site)}/runs/`, { path, prompt, key }),
  run: (site: number, id: number) => api<EditRun>(`${ai(site)}/runs/${id}/`),
  apply: (site: number, id: number) => post<{ run: EditRun; page: PageState }>(`${ai(site)}/runs/${id}/apply/`),
  discard: (site: number, id: number) => post<EditRun>(`${ai(site)}/runs/${id}/discard/`),
  cancel: (site: number, id: number) => post<EditRun>(`${ai(site)}/runs/${id}/cancel/`),
  regenerate: (site: number, id: number, key: string, prompt = "") => post<EditRun>(`${ai(site)}/runs/${id}/regenerate/`, { key, prompt }),
  preview: (site: number, id: number) => post<{ url: string | null }>(`${ai(site)}/runs/${id}/preview/`),
};
