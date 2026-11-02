/**
 * A list described once by its columns: the same definitions render the cells, sort, page and export the CSV,
 * so what is on screen and what is downloaded cannot drift apart. Filtering stays with the page (it knows its
 * data); the table sorts and pages whatever rows it is given, and exports all of them in the shown order.
 * A list too long for the browser is the server's to filter, sort and page (`remote`): the table then shows the page
 * it is given, asks for another page or order, and its CSV link downloads every match from the server.
 */
import { Checkbox, Group, Table, Text, UnstyledButton } from "@mantine/core";
import { IconChevronDown, IconChevronUp, IconSelector } from "@tabler/icons-react";
import { useMemo, useState, type ReactNode } from "react";

import type { CsvColumn, CsvValue } from "../lib/csv";
import { Pager } from "./common";
import { CsvButton, CsvLink } from "./Export";

export interface Column<T> {
  key: string;
  label: string;
  /** The raw value: sorting, the CSV and (without `render`) the cell. */
  value: (row: T) => CsvValue;
  render?: (row: T) => ReactNode;
  align?: "left" | "right" | "center";
  width?: number | string;
  sortable?: boolean;
  /** false: on screen only (an action column); a string: the CSV header if it differs from `label` */
  csv?: boolean | string;
  /** extra CSV columns this one stands for (e.g. a "Sites 3/25" cell exports sites and capacity apart) */
  extraCsv?: CsvColumn<T>[];
}

export type Sort = { key: string; desc: boolean };

export interface Remote {
  /** matching rows, all pages */
  count: number;
  page: number;
  pageSize: number;
  onPage: (page: number) => void;
  sort: Sort;
  onSort: (sort: Sort) => void;
  /** the server's CSV of every matching row, in this order */
  csvHref: string;
  /** the totals row, over every matching row (the server's) */
  footer?: Partial<Record<string, ReactNode>>;
}

function compare(a: CsvValue, b: CsvValue): number {
  if (a === b) return 0;
  if (a === null || a === undefined || a === "") return 1; // empty last, whichever way
  if (b === null || b === undefined || b === "") return -1;
  const na = typeof a === "string" ? Number(a) : a;
  const nb = typeof b === "string" ? Number(b) : b;
  if (typeof na === "number" && typeof nb === "number" && !Number.isNaN(na) && !Number.isNaN(nb)) return na - nb;
  return String(a).localeCompare(String(b), undefined, { numeric: true });
}

export function csvColumns<T>(columns: Column<T>[]): CsvColumn<T>[] {
  return columns
    .filter((c) => c.csv !== false)
    .flatMap((c) => [{ label: typeof c.csv === "string" ? c.csv : c.label, value: c.value }, ...(c.extraCsv ?? [])]);
}

/** Checkboxes before the rows: the keys chosen, kept by the page (its bulk actions use them). The header box takes
 * every row given (all pages, as filtered), or none. */
export interface Selection {
  selected: (string | number)[];
  onChange: (keys: (string | number)[]) => void;
}

export default function DataTable<T>({
  rows,
  columns,
  rowKey,
  initialSort,
  exportName,
  pageSize = 50,
  minWidth = 800,
  toolbar,
  footer,
  empty = "Nothing to show",
  remote,
  selection,
}: {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T) => string | number;
  initialSort?: Sort;
  exportName?: string;
  pageSize?: number;
  minWidth?: number;
  /** filters and actions, shown left of the CSV button */
  toolbar?: ReactNode;
  /** a totals row over the given rows (all of them, not one page) */
  footer?: (rows: T[]) => Partial<Record<string, ReactNode>>;
  empty?: string;
  remote?: Remote;
  selection?: Selection;
}) {
  const [localSort, setLocalSort] = useState<Sort | undefined>(initialSort);
  const [localPage, setPage] = useState(1);
  const sort = remote ? remote.sort : localSort;
  const sorted = useMemo(() => {
    const col = columns.find((c) => c.key === localSort?.key);
    if (remote || !col || !localSort) return rows;
    const out = [...rows].sort((a, b) => compare(col.value(a), col.value(b)));
    return localSort.desc ? out.reverse() : out;
  }, [rows, columns, localSort, remote]);
  const count = remote ? remote.count : sorted.length;
  const size = remote ? remote.pageSize : pageSize;
  const current = remote ? remote.page : Math.min(localPage, Math.max(1, Math.ceil(sorted.length / pageSize)));
  const shown = remote ? rows : sorted.slice((current - 1) * pageSize, current * pageSize);
  const totals = remote ? remote.footer : footer?.(sorted);
  const chosen = new Set(selection?.selected ?? []);
  const keys = rows.map(rowKey);
  const allChosen = keys.length > 0 && keys.every((k) => chosen.has(k));
  const toggle = (k: string | number) => selection?.onChange(chosen.has(k) ? selection.selected.filter((x) => x !== k) : [...selection.selected, k]);
  const span = columns.length + (selection ? 1 : 0);
  const changeSort = (next: Sort) => (remote ? remote.onSort(next) : (setLocalSort(next), setPage(1)));

  const head = (c: Column<T>) => {
    if (c.sortable === false) return <Text size="sm" fw={600}>{c.label}</Text>;
    const active = sort?.key === c.key;
    const Icon = !active ? IconSelector : sort!.desc ? IconChevronDown : IconChevronUp;
    return (
      <UnstyledButton onClick={() => changeSort({ key: c.key, desc: active ? !sort!.desc : false })}>
        <Group gap={2} wrap="nowrap" justify={c.align === "right" ? "flex-end" : undefined}>
          <Text size="sm" fw={600}>
            {c.label}
          </Text>
          <Icon size={13} opacity={active ? 1 : 0.35} />
        </Group>
      </UnstyledButton>
    );
  };

  return (
    <div>
      {(toolbar || exportName || remote) && (
        <Group justify="space-between" mb="xs" gap="xs" align="flex-end">
          <Group gap="xs" align="flex-end">
            {toolbar}
          </Group>
          {remote ? (
            <CsvLink href={remote.csvHref} />
          ) : (
            exportName && <CsvButton name={exportName} columns={csvColumns(columns)} rows={sorted} />
          )}
        </Group>
      )}
      <Table.ScrollContainer minWidth={minWidth}>
        <Table highlightOnHover verticalSpacing={6} horizontalSpacing="sm" striped>
          <Table.Thead>
            <Table.Tr>
              {selection && (
                <Table.Th w={36}>
                  <Checkbox
                    aria-label="Select all"
                    checked={allChosen}
                    indeterminate={!allChosen && keys.some((k) => chosen.has(k))}
                    onChange={() => selection.onChange(allChosen ? [] : keys)}
                  />
                </Table.Th>
              )}
              {columns.map((c) => (
                <Table.Th key={c.key} w={c.width} ta={c.align}>
                  {head(c)}
                </Table.Th>
              ))}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {shown.map((r) => (
              <Table.Tr key={rowKey(r)} bg={chosen.has(rowKey(r)) ? "var(--mantine-primary-color-light)" : undefined}>
                {selection && (
                  <Table.Td>
                    <Checkbox aria-label="Select" checked={chosen.has(rowKey(r))} onChange={() => toggle(rowKey(r))} />
                  </Table.Td>
                )}
                {columns.map((c) => (
                  <Table.Td key={c.key} ta={c.align}>
                    {c.render ? c.render(r) : <Text size="sm">{c.value(r) == null || c.value(r) === "" ? "—" : String(c.value(r))}</Text>}
                  </Table.Td>
                ))}
              </Table.Tr>
            ))}
            {shown.length === 0 && (
              <Table.Tr>
                <Table.Td colSpan={span}>
                  <Text size="sm" c="dimmed" ta="center" py="md">
                    {empty}
                  </Text>
                </Table.Td>
              </Table.Tr>
            )}
          </Table.Tbody>
          {totals && count > 0 && (
            <Table.Tfoot>
              <Table.Tr>
                {selection && <Table.Th />}
                {columns.map((c) => (
                  <Table.Th key={c.key} ta={c.align}>
                    {totals[c.key] ?? null}
                  </Table.Th>
                ))}
              </Table.Tr>
            </Table.Tfoot>
          )}
        </Table>
      </Table.ScrollContainer>
      {count > size && <Pager count={count} page={current} onChange={remote ? remote.onPage : setPage} size={size} />}
    </div>
  );
}
