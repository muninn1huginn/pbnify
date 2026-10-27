/** The Visual Editor's API (apps/api/visualeditor.py). History, restore and publishing: the Content editor's API. */
import { api, post, put } from "../../api";

export type Breakpoint = "base" | "tablet" | "mobile_l" | "mobile_p";
export type StyleProps = Record<string, string | boolean>;
export type BlockStyle = Partial<Record<Breakpoint, StyleProps>>;

export type Block = {
  id: string;
  type: "heading" | "paragraph" | "list" | "faq" | "callout" | "quote" | "cta" | "section";
  /** a section's blocks (one level: never a section) */
  children?: Block[];
  text?: string;
  level?: number;
  items?: string[];
  items_html?: string[];
  ordered?: boolean;
  qa?: { q: string; a: string; a_html?: string }[];
  href?: string;
  html?: string;
  style?: BlockStyle;
};

export type VisualDoc = {
  schema_version: number;
  title: string;
  description: string;
  summary: string;
  blocks: Block[];
};

export type PageDoc = VisualDoc & { path: string; revision: number; status: string };

export type EditorInfo = {
  support: { level: "native" | "limited" | "unsupported"; reason: string; content: boolean };
  schema: {
    schema_version: number;
    blocks: { type: Block["type"]; label: string; new: Omit<Block, "id"> }[];
    properties: { name: string; css: string; label: string; layout: boolean }[];
    breakpoints: { key: Breakpoint; max_width: number | null; label: string; canvas: number }[];
  };
  pages: { path: string; title: string; status: string; locale?: string; page_type?: string }[];
  can_publish: boolean;
};

export type Design = {
  revision: number;
  /** the tokens this site's design sets */
  set: Record<string, string | number>;
  /** what the site shows for each, set or its Look's own */
  shown: Record<string, string | number | null>;
  tokens: { name: string; kind: "color" | "choice"; choices: (string | number)[] | null }[];
  pages: number;
  history: { revision: number; author: string; created_at: string }[];
};

const base = (site: number) => `/sites/${site}/visual-editor`;
const q = (path: string) => `?path=${encodeURIComponent(path)}`;

export const visualApi = {
  info: (site: number) => api<EditorInfo>(`${base(site)}/`),
  open: (site: number, path: string) => api<PageDoc>(`${base(site)}/page/${q(path)}`),
  save: (site: number, path: string, document: VisualDoc, revision: number) => put<PageDoc>(`${base(site)}/page/${q(path)}`, { document, base: revision }),
  render: (site: number, blocks: Block[]) => post<{ blocks: Record<string, string>; css: string }>(`${base(site)}/render/`, { blocks }),
  canvas: (site: number) => post<{ url: string | null }>(`${base(site)}/canvas/`),
  design: (site: number) => api<Design>(`${base(site)}/design/`),
  setDesign: (site: number, changes: Record<string, string | number | null>, revision: number) => put<Design>(`${base(site)}/design/`, { changes, base: revision }),
  restoreDesign: (site: number, revision: number, current: number) => post<Design>(`${base(site)}/design/restore/`, { revision, base: current }),
};
