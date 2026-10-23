/**
 * CSV files made in the browser from lists the page already holds whole (the server makes the paginated ones,
 * apps/api/export.py, by the same rules): UTF-8 with a BOM for Excel, RFC 4180 quoting, and a cell starting
 * with = + - @ (or a tab or CR) prefixed with an apostrophe so a spreadsheet never runs it as a formula.
 */

export type CsvValue = string | number | boolean | null | undefined;

export interface CsvColumn<T> {
  label: string;
  value: (row: T) => CsvValue;
}

const FORMULA_START = /^[=+\-@\t\r]/;

export function csvCell(v: CsvValue): string {
  if (v === null || v === undefined) return "";
  let text = typeof v === "boolean" ? (v ? "yes" : "no") : String(v);
  if (typeof v === "string" && FORMULA_START.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

export function toCsv<T>(columns: CsvColumn<T>[], rows: T[]): string {
  const lines = [columns.map((c) => csvCell(c.label)).join(","), ...rows.map((r) => columns.map((c) => csvCell(c.value(r))).join(","))];
  return "﻿" + lines.join("\r\n") + "\r\n";
}

/** `name`-YYYY-MM-DD.csv, saved by the browser. */
export function downloadCsv<T>(name: string, columns: CsvColumn<T>[], rows: T[]): void {
  const blob = new Blob([toCsv(columns, rows)], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${name}-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
