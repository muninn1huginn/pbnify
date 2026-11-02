/** The sites scanned so far, with checkboxes: a run started on each one chosen (one site's run refused does not
 * stop the others; why is shown). A row opens the site. */
import { Button, Checkbox, Stack, Switch, Table, Text } from "@mantine/core";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, post, qs } from "../../api";
import BulkBar from "../../components/BulkBar";
import { Pager } from "../../components/common";
import { notifyBulk } from "../../components/notify";
import { KIND_LABEL, type Run } from "./shared";

type SiteRow = { site: number; domain: string; pages: number; orphans: number };
type Kind = "analyze" | "suggest" | "apply";

export default function SitesList({ onOpen }: { onOpen: (site: number) => void }) {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [chosen, setChosen] = useState<number[]>([]);
  const [full, setFull] = useState(false);
  const { data } = useQuery({
    queryKey: ["interlinking", "sites", page],
    queryFn: () => api<{ sites: SiteRow[]; count: number; page: number; page_size: number }>(`/interlinking/overview/${qs({ page })}`),
    placeholderData: keepPreviousData,
    refetchInterval: 15_000,
  });
  const rows = data?.sites ?? [];
  const picked = rows.filter((s) => chosen.includes(s.site));
  const all = rows.length > 0 && picked.length === rows.length;
  const toggle = (id: number) => setChosen((c) => (c.includes(id) ? c.filter((x) => x !== id) : [...c, id]));
  const start = useMutation({
    mutationFn: async (kind: Kind) => {
      // one after another: each takes its site's lock, and a refusal of one does not stop the rest
      const out: { site: SiteRow; ok: boolean; reason: string }[] = [];
      for (const site of picked) {
        try {
          await post<Run>("/interlinking/runs/", { site: site.site, kind, ...(kind === "apply" ? {} : { full }) });
          out.push({ site, ok: true, reason: "" });
        } catch (e) {
          out.push({ site, ok: false, reason: e instanceof Error ? e.message : String(e) });
        }
      }
      return out;
    },
    onSuccess: (out, kind) => {
      notifyBulk(`${KIND_LABEL[kind]} started`, out.filter((o) => o.ok).length, out.filter((o) => !o.ok).map((o) => ({ id: o.site.domain, reason: o.reason })));
      setChosen(out.filter((o) => !o.ok).map((o) => o.site.site));
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["interlinking"] }),
  });
  const button = (kind: Kind, label: string, variant = "light") => (
    <Button size="xs" variant={variant} loading={start.isPending && start.variables === kind} disabled={start.isPending} onClick={() => start.mutate(kind)}>
      {label} ({picked.length})
    </Button>
  );
  return (
    <Stack gap="sm">
      <Text size="sm" c="dimmed">
        The sites scanned so far. Tick some to run them all at once; click a site (or choose one above) for its proposals, pages and settings.
      </Text>
      <BulkBar count={picked.length} onClear={() => setChosen([])} note="A run a site, each on its own: a site switched off or in another mode (its settings), or with a run going, is skipped with the reason.">
        {button("analyze", "Analyze")}
        {button("suggest", "Suggest links", "filled")}
        {button("apply", "Apply approved")}
        <Switch size="xs" label="Read every page again" checked={full} onChange={(e) => setFull(e.currentTarget.checked)} />
      </BulkBar>
      <Table striped highlightOnHover verticalSpacing="xs">
        <Table.Thead>
          <Table.Tr>
            <Table.Th w={36}>
              <Checkbox aria-label="Select all" checked={all} indeterminate={!all && picked.length > 0} onChange={() => setChosen(all ? [] : rows.map((s) => s.site))} />
            </Table.Th>
            <Table.Th>Site</Table.Th>
            <Table.Th>Pages</Table.Th>
            <Table.Th>Without inbound links</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rows.map((s) => (
            <Table.Tr key={s.site} style={{ cursor: "pointer" }} onClick={() => onOpen(s.site)} bg={chosen.includes(s.site) ? "var(--mantine-primary-color-light)" : undefined}>
              <Table.Td onClick={(e) => e.stopPropagation()}>
                <Checkbox aria-label={`Select ${s.domain}`} checked={chosen.includes(s.site)} onChange={() => toggle(s.site)} />
              </Table.Td>
              <Table.Td>{s.domain}</Table.Td>
              <Table.Td>{s.pages}</Table.Td>
              <Table.Td c={s.orphans ? "orange" : undefined}>{s.orphans}</Table.Td>
            </Table.Tr>
          ))}
          {data && !rows.length && (
            <Table.Tr>
              <Table.Td colSpan={4} c="dimmed">
                No site scanned yet: choose a live site above and Analyze it.
              </Table.Td>
            </Table.Tr>
          )}
        </Table.Tbody>
      </Table>
      {data && data.count > data.page_size && <Pager count={data.count} page={data.page} onChange={(p) => (setPage(p), setChosen([]))} size={data.page_size} />}
    </Stack>
  );
}
