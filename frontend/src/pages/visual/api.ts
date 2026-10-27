/** The Visual Editor's API (apps/api/visualeditor.py). History, restore and publishing: the Content editor's API. */
import { api, patch, post, put } from "../../api";

export type Breakpoint = "base" | "tablet" | "mobile_l" | "mobile_p";
export type StyleProps = Record<string, string | boolean>;
/** a breakpoint, or the hover state (under the pointer or with the keyboard's focus, on every width) */
export type StyleKey = Breakpoint | "hover";
export type BlockStyle = Partial<Record<StyleKey, StyleProps>>;

export type Block = {
  id: string;
  type: "heading" | "paragraph" | "list" | "faq" | "callout" | "quote" | "cta" | "image" | "button" | "card" | "divider" | "table" | "tabs" | "link" | "icon" | "navigation" | "section";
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
  /** an image: one of the site's library (its id), its alt text and caption */
  asset?: number;
  alt?: string;
  caption?: string;
  /** a button's look */
  variant?: "primary" | "secondary";
  /** a card's heading and its link's label */
  heading?: string;
  link_text?: string;
  /** a divider: a line (true) or space */
  line?: boolean;
  /** a table: rows of the same number of cells; its first row the header when `header` */
  rows?: string[][];
  header?: boolean;
  /** an FAQ that folds: each question on its own ("all") or one open at a time ("one"); absent: always open */
  collapse?: "all" | "one";
  /** tabs: 2-6, one shown at a time */
  tabs?: { label: string; text: string }[];
  /** a link's rel ("": none) */
  rel?: "" | "nofollow" | "sponsored" | "ugc";
  /** an icon of the set (schema.icons) and its size */
  icon?: string;
  size?: "sm" | "md" | "lg";
  /** a navigation's links: pages of this site */
  links?: { text: string; href: string }[];
  style?: BlockStyle;
  /** its own name in the Navigator (never on the page) */
  name?: string;
  /** an instance of the site's reusable component (its master at that version) */
  component?: { ref: string; version: number; variant?: string };
};

export type VisualDoc = {
  schema_version: number;
  title: string;
  description: string;
  summary: string;
  blocks: Block[];
};

/** What the page as saved says about each of its instances: overrides are what differs from its master's version. */
export type InstanceInfo = {
  ref: string;
  name: string;
  version: number;
  current: number | null;
  variant: string;
  /** its variant's master changed since its version */
  stale: boolean;
  overrides: string[];
  /** the properties the component keeps its own */
  locked: string[];
};

export type PageDoc = VisualDoc & { path: string; revision: number; status: string; instances: Record<string, InstanceInfo> };

export type Component = {
  ref: string;
  name: string;
  description: string;
  version: number;
  /** the master (the default variant), without ids */
  block: Omit<Block, "id">;
  /** every variant's master, "default" too */
  variants: Record<string, Omit<Block, "id">>;
  /** what an instance may have of its own: text, style, a section's blocks (its slot)… */
  properties: { name: string; kind: string; open: boolean }[];
  history: { version: number; created_at: string }[];
  pages: string[];
  uses: number;
  updated_at: string;
};

/** What a new version of a master would do, before anything is saved. */
export type Impact = {
  ref: string;
  name: string;
  version: number;
  instances: number;
  blocked: boolean;
  /** components whose masters hold this one: each gets its next version too */
  holders: string[];
  pages: { path: string; problems: string[]; instances: { block: string; variant: string; kept: string[]; changes: { key: string; before: unknown; after: unknown }[] }[] }[];
};

export type EditorInfo = {
  support: { level: "native" | "limited" | "unsupported"; reason: string; content: boolean };
  schema: {
    schema_version: number;
    blocks: { type: Block["type"]; label: string; new: Omit<Block, "id"> }[];
    properties: { name: string; css: string; label: string; layout: boolean }[];
    breakpoints: { key: Breakpoint; max_width: number | null; label: string; canvas: number }[];
    /** the properties the hover state takes */
    hover: string[];
    /** ready sections for Add: a section with its blocks, ids given on insert */
    presets: { key: string; label: string; block: Omit<Block, "id"> }[];
    /** the icons an icon block may show */
    icons: string[];
  };
  pages: { path: string; title: string; status: string; locale?: string; page_type?: string }[];
  can_publish: boolean;
};

/** The assistant's proposal for the design: each token it changes, as the site shows it now and after. */
export type DesignRun = {
  id: number;
  prompt: string;
  status: AssistantRun["status"];
  status_label: string;
  summary: string;
  error: string;
  usd: string;
  changes: { kind: "token"; name: string; before: string | number | null; after: string | number }[];
  checks: { level: string; message: string }[];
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

/** An image of the site's library as the editor shows it: its rights' state and the pages that show it. */
export type Asset = {
  id: number;
  filename: string;
  width: number;
  height: number;
  status: "pending" | "approved" | "rejected";
  /** why a release would not take it now (rights, licence): empty when it would */
  problems: string[];
  url: string;
  alt: Record<string, string>;
  used_on: string[];
};

/** A page as the Page Manager shows it (apps/visualeditor/services.page_list). */
export type ManagedPage = {
  path: string;
  logical_id: string;
  locale: string;
  page_type: string;
  category_id: string;
  category: string;
  slug: string;
  title: string;
  status: string;
  archived: boolean;
  /** on the site now (in the deployed release) */
  live: boolean;
  in_menu: boolean;
  /** the site's primary locale (a new page is made in it) */
  primary: boolean;
  /** a primary page: the site's languages it has no text in yet */
  untranslated: string[];
  linked_from: string[];
  broken_links: string[];
};

/** What translating a page would cost (aigen/services/locales.py), and what stops it. */
export type TranslationEstimate = { locales: string[]; missing: string[]; usd: string; budget_cap_usd: string; problems: string[] };

export type Scope = { level: "block" | "section" | "page"; target?: string };

/** A page's blocks kept for the site (apps/visualeditor/templates.py). */
export type PageTemplate = { id: number; name: string; description: string; source: string; blocks: number; types: string[]; author: string | null; created_at: string };

/** What a template would make of a page: its blocks for the page's, nothing saved. */
export type TemplatePreview = { template: PageTemplate; changes: AssistantRun["changes"]; notes: string[]; removed: number; added: number };

/** A run of the assistant (an AI Editor run of the "visual" engine): asked on the editor's document, within a scope. */
export type AssistantRun = {
  id: number;
  prompt: string;
  status: "queued" | "planning" | "proposed" | "clarify" | "failed" | "applied" | "discarded" | "stale" | "cancelled";
  status_label: string;
  scope: Scope;
  summary: string;
  clarification: string;
  error: string;
  /** the document with the plan in it */
  proposed: VisualDoc | null;
  changes: { kind: "page" | "added" | "removed" | "moved" | "field" | "style"; block: string | null; type: string | null; key: string | null; before: string | null; after: string | null }[];
  checks: { level: "blocker" | "warning" | "info"; message: string }[];
  blockers: string[];
  usd: string;
  created_by: string | null;
  created_at: string;
  regenerated_from: number | null;
};

export type BatchEditor = "visual" | "content";
const batches = (site: number, editor: BatchEditor) => (editor === "visual" ? `/sites/${site}/visual-editor/assistant/batches` : `/sites/${site}/ai-editor/batches`);

/** A request for several pages: each page's run, and what applying them did. */
export type Batch = {
  id: number;
  prompt: string;
  paths: string[];
  estimate_usd: string;
  usd: string;
  counts: Record<string, number>;
  done: boolean;
  created_at: string;
  runs: (AssistantRun & { path: string })[];
};
export type BatchEstimate = { pages: { path: string; usd: string; too_large: boolean }[]; usd: string; usd_max: string; budget_left: string | null };
export type BatchResult = { run: number; path: string; result: "applied" | "stale" | "refused" | "skipped"; message?: string; revision?: number };

const base = (site: number) => `/sites/${site}/visual-editor`;
const q = (path: string) => `?path=${encodeURIComponent(path)}`;

export const visualApi = {
  info: (site: number) => api<EditorInfo>(`${base(site)}/`),
  open: (site: number, path: string) => api<PageDoc>(`${base(site)}/page/${q(path)}`),
  save: (site: number, path: string, document: VisualDoc, revision: number) => put<PageDoc>(`${base(site)}/page/${q(path)}`, { document, base: revision }),
  render: (site: number, blocks: Block[]) => post<{ blocks: Record<string, string>; css: string }>(`${base(site)}/render/`, { blocks }),
  canvas: (site: number) => post<{ url: string | null }>(`${base(site)}/canvas/`),
  components: (site: number) => api<{ components: Component[] }>(`${base(site)}/components/`),
  makeComponent: (site: number, path: string, block: string, name: string, description: string, revision: number) =>
    post<{ ref: string; page: PageDoc }>(`${base(site)}/components/${q(path)}`, { block, name, description, base: revision }),
  addVariant: (site: number, ref: string, path: string, block: string, name: string, revision: number) =>
    post<{ version: number; page: PageDoc }>(`${base(site)}/components/${ref}/variants/${q(path)}`, { block, name, base: revision }),
  editComponent: (site: number, ref: string, fields: { name?: string; description?: string; properties?: string[] | null }) => patch<{ ref: string }>(`${base(site)}/components/${ref}/`, fields),
  removeVariant: (site: number, ref: string, name: string) => api<{ version: number }>(`${base(site)}/components/${ref}/variants/${encodeURIComponent(name)}/`, { method: "DELETE" }),
  deleteComponent: (site: number, ref: string) => api<void>(`${base(site)}/components/${ref}/`, { method: "DELETE" }),
  pushImpact: (site: number, ref: string, path: string, block: string, revision: number) => post<Impact>(`${base(site)}/components/${ref}/push/${q(path)}`, { block, base: revision, dry_run: true }),
  push: (site: number, ref: string, path: string, block: string, revision: number) => post<{ version: number; pages: number; page: PageDoc }>(`${base(site)}/components/${ref}/push/${q(path)}`, { block, base: revision }),
  revertImpact: (site: number, ref: string, version: number) => post<Impact>(`${base(site)}/components/${ref}/revert/`, { version, dry_run: true }),
  revert: (site: number, ref: string, version: number) => post<{ version: number; pages: number }>(`${base(site)}/components/${ref}/revert/`, { version }),
  sync: (site: number, ref: string) => post<{ pages: number }>(`${base(site)}/components/${ref}/sync/`),
  assets: (site: number) => api<{ assets: Asset[] }>(`${base(site)}/assets/`),
  /** an image out of the library: refused while a page or a release in use shows it */
  deleteAsset: (id: number) => api<void>(`/ai-generator/media/${id}/`, { method: "DELETE" }),
  pages: (site: number) => api<{ pages: ManagedPage[]; types: string[]; locales: string[]; primary: string; categories: { id: string; title: string }[] }>(`${base(site)}/pages/`),
  createPage: (site: number, body: { title: string; page_type: string; category_id?: string; slug?: string; in_menu: boolean; template?: number; locales?: string[] }) =>
    post<{ path: string; translating?: string[] }>(`${base(site)}/pages/`, body),
  translationEstimate: (site: number, path: string, locales: string[]) => post<TranslationEstimate>(`${base(site)}/pages/translate/${q(path)}`, { locales, dry_run: true }),
  templates: (site: number) => api<{ templates: PageTemplate[] }>(`${base(site)}/templates/`),
  saveTemplate: (site: number, path: string, name: string, description: string, revision: number) =>
    post<PageTemplate>(`${base(site)}/templates/${q(path)}`, { name, description, base: revision }),
  deleteTemplate: (site: number, id: number) => api<void>(`${base(site)}/templates/${id}/`, { method: "DELETE" }),
  previewTemplate: (site: number, path: string, id: number, revision: number) =>
    post<TemplatePreview>(`${base(site)}/templates/${id}/apply/${q(path)}`, { base: revision, dry_run: true }),
  applyTemplate: (site: number, path: string, id: number, revision: number) =>
    post<{ page: PageDoc; notes: string[] }>(`${base(site)}/templates/${id}/apply/${q(path)}`, { base: revision }),
  pageAction: (site: number, path: string, action: "duplicate" | "slug" | "menu" | "archive" | "restore" | "translate", body: Record<string, unknown> = {}) =>
    post<{ path: string; moved?: Record<string, string>; pages_rewritten?: number; redirects?: number[] }>(`${base(site)}/pages/${action}/${q(path)}`, body),
  // a request for several pages (apps/aieditor/batch.py): the Visual Editor's (an AI site's blocks) or the Content
  // editor's (any page's HTML: a restored site's too)
  batchEstimate: (site: number, paths: string[], editor: BatchEditor = "visual") => post<BatchEstimate>(`${batches(site, editor)}/estimate/`, { paths }),
  startBatch: (site: number, paths: string[], prompt: string, key: string, editor: BatchEditor = "visual") => post<Batch>(`${batches(site, editor)}/`, { paths, prompt, key }),
  batch: (site: number, id: number, editor: BatchEditor = "visual") => api<Batch>(`${batches(site, editor)}/${id}/`),
  applyBatch: (site: number, id: number, runs: number[] | null, editor: BatchEditor = "visual") => post<{ results: BatchResult[]; batch: Batch }>(`${batches(site, editor)}/${id}/apply/`, runs ? { runs } : {}),
  discardBatch: (site: number, id: number, editor: BatchEditor = "visual") => post<Batch>(`${batches(site, editor)}/${id}/discard/`),
  assistantRuns: (site: number, path: string) => api<{ runs: AssistantRun[] }>(`${base(site)}/assistant/${q(path)}`),
  ask: (site: number, path: string, body: { prompt: string; scope: Scope; document: VisualDoc; base: number; key: string }) =>
    post<AssistantRun>(`${base(site)}/assistant/${q(path)}`, body),
  /** three versions of one request on a block or a section, each in its own direction */
  askVariants: (site: number, path: string, body: { prompt: string; scope: Scope; document: VisualDoc; base: number; key: string }) =>
    post<{ runs: AssistantRun[] }>(`${base(site)}/assistant/variants/${q(path)}`, body),
  assistantRun: (site: number, id: number) => api<AssistantRun>(`${base(site)}/assistant/${id}/`),
  assistantAction: (site: number, id: number, action: "keep" | "discard" | "cancel") => post<AssistantRun>(`${base(site)}/assistant/${id}/${action}/`),
  regenerate: (site: number, id: number, body: { prompt?: string; scope: Scope; document: VisualDoc; base: number; key: string }) =>
    post<AssistantRun>(`${base(site)}/assistant/${id}/regenerate/`, body),
  design: (site: number) => api<Design>(`${base(site)}/design/`),
  setDesign: (site: number, changes: Record<string, string | number | null>, revision: number) => put<Design>(`${base(site)}/design/`, { changes, base: revision }),
  restoreDesign: (site: number, revision: number, current: number) => post<Design>(`${base(site)}/design/restore/`, { revision, base: current }),
  /** the assistant on the design system (apps/visualeditor/design_ai.py): a run proposing token changes */
  askDesign: (site: number, prompt: string, key: string) => post<DesignRun>(`${base(site)}/design/ai/`, { prompt, key }),
  designRun: (site: number, id: number) => api<DesignRun>(`${base(site)}/design/ai/${id}/`),
  designRunAction: (site: number, id: number, action: "apply" | "discard" | "cancel") => post<Design | DesignRun>(`${base(site)}/design/ai/${id}/${action}/`),
};
