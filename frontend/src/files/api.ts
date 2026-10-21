/** Server file manager: types and calls for /api/servers/<id>/files/… (admins). */
import { api, post, postForm, put, qs } from "../api";

export type EntryType = "file" | "dir" | "link";

export interface Entry {
  name: string;
  path: string;
  type: EntryType;
  /** links only: what it leads to, null when that is outside the allowed directories */
  target_type?: EntryType | null;
  size: number | null;
  mode: string;
  mtime: string | null;
}

export interface Listing {
  path: string;
  root: string;
  roots: string[];
  parent: string | null;
  entries: Entry[];
}

export interface OpenedFile {
  path: string;
  content: string;
  sha256: string;
  size: number;
  bom: boolean;
  mtime: string | null;
  language: Language;
}

export type Language = "html" | "css" | "javascript" | "json" | "yaml" | "markdown" | "xml" | "text";

export interface Version {
  id: number;
  path: string;
  created_at: string;
  size: number;
  reason: "save" | "restore" | "upload";
  sha256: string;
  saved_by: string | null;
}

export interface Roots {
  roots: string[];
  custom: boolean;
  default: string[];
  system: string[];
}

export const isDir = (e: Entry) => e.type === "dir" || (e.type === "link" && e.target_type === "dir");
export const isFile = (e: Entry) => e.type === "file" || (e.type === "link" && e.target_type === "file");

export function filesApi(serverId: number | string) {
  const base = `/servers/${serverId}/files`;
  return {
    list: (path?: string) => api<Listing>(`${base}/${qs({ path })}`),
    read: (path: string) => api<OpenedFile>(`${base}/read/${qs({ path })}`),
    search: (path: string, q: string) => api<{ path: string; results: Entry[]; truncated: boolean }>(`${base}/search/${qs({ path, q })}`),
    save: (body: { path: string; content: string; expected_sha256: string; bom: boolean }) =>
      post<{ path: string; sha256: string; size: number; unchanged: boolean }>(`${base}/save/`, body),
    make: (directory: string, name: string, kind: "file" | "dir") => post<{ path: string }>(`${base}/make/`, { directory, name, kind }),
    rename: (path: string, name: string) => post<{ path: string }>(`${base}/rename/`, { path, name }),
    move: (items: string[], destination: string) => post<{ paths: string[] }>(`${base}/move/`, { items, destination }),
    copy: (items: string[], destination: string) => post<{ paths: string[] }>(`${base}/copy/`, { items, destination }),
    remove: (items: string[]) => post<{ deleted: string[] }>(`${base}/remove/`, { items, confirm: true }),
    upload: (directory: string, files: File[], overwrite: boolean) => {
      const form = new FormData();
      form.append("directory", directory);
      form.append("overwrite", String(overwrite));
      files.forEach((f) => form.append("files", f));
      return postForm<{ uploaded: string[] }>(`${base}/upload/`, form);
    },
    downloadUrl: (path: string) => `/api${base}/download/${qs({ path })}`,
    versions: (path: string) => api<Version[]>(`${base}/versions/${qs({ path })}`),
    version: (id: number) => api<{ id: number; path: string; content: string | null; sha256: string }>(`${base}/versions/${id}/`),
    restore: (id: number, expected_sha256: string) => post<{ sha256: string }>(`${base}/versions/${id}/restore/`, { expected_sha256 }),
    roots: () => api<Roots>(`${base}/roots/`),
    setRoots: (roots: string[]) => put<Roots>(`${base}/roots/`, { roots }),
  };
}

export type FilesApi = ReturnType<typeof filesApi>;

export function fmtSize(n: number | null): string {
  if (n == null) return "";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  for (; n >= 1024 && i < units.length - 1; i++) n /= 1024;
  return `${n.toFixed(n >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}
