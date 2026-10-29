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
