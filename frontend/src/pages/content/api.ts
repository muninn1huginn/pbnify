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
};
