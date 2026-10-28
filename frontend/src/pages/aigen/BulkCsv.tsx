import { Alert, Badge, Button, Card, Checkbox, Group, Modal, Stack, Table, Text, Textarea, TextInput, Title } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconSearch } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, post, qs } from "../../api";
import { Loading, Pager } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { RunBadge, money } from "./shared";

type AiSite = {
  site: number;
  domain: string;
  has_spec: boolean;
  topic: string;
  page_target: number;
  locales: string[];
  budget_cap_usd: string | null;
  run: number | null;
  status: string | null;
  cost_usd: string | null;
};
type GroupEstimate = { usd: string; monthly_budget_left: string | null; within_monthly_budget: boolean; sites: { site: number; domain: string; usd: string; within_budget: boolean; localized_urls: number }[]; without_spec: number[] };
type ImportResult = { valid: number; applied: number; dry_run: boolean; errors: { line: number; domain?: string; errors: Record<string, string> }[] };

/** Many AI sites at once: their settings from a CSV, then one estimate and one start for all of them. */
export function BulkCsvModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  return (
    <Modal opened={opened} onClose={onClose} title="Many AI sites from a CSV" size="xl">
      {opened && <Bulk />}
    </Modal>
  );
}

function Bulk() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [q] = useDebouncedValue(search, 300);
  const [page, setPage] = useState(1);
  // one page of the sites with a spec (a network has thousands); what is ticked stays ticked on the others
  const sites = useQuery({
    queryKey: ["ai-sites", q, page],
    queryFn: () => api<{ results: AiSite[]; count: number; page: number; page_size: number }>(`/ai-generator/sites/${qs({ has_spec: 1, q, page })}`),
    placeholderData: keepPreviousData,
  });
  const [csv, setCsv] = useState("domain,brand_name,topic,primary_locale,extra_locales,page_target,budget_cap_usd\n");
  const [imported, setImported] = useState<ImportResult | null>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const [estimate, setEstimate] = useState<GroupEstimate | null>(null);
  const [key] = useState(() => `group-${Date.now()}`);
  const runImport = useMutation({
    mutationFn: (dry: boolean) => post<ImportResult>("/ai-generator/bulk/import/", { csv, dry_run: dry }),
    onSuccess: (r) => {
      setImported(r);
      if (r.applied) {
        notifyOk(`${r.applied} specs saved`);
        qc.invalidateQueries({ queryKey: ["ai-sites"] });
      }
    },
    onError: notifyError,
  });
  const estimateGroup = useMutation({
    mutationFn: () => post<GroupEstimate>("/ai-generator/bulk/start/", { site_ids: picked, dry_run: true }),
    onSuccess: setEstimate,
    onError: notifyError,
  });
  const start = useMutation({
    mutationFn: () => post<{ started: { domain: string; run: number }[]; refused: { domain: string; reason: string }[] }>("/ai-generator/bulk/start/", { site_ids: picked, dry_run: false, idempotency_key: key }),
    onSuccess: (r) => {
      notifyOk(`${r.started.length} runs started${r.refused.length ? `; ${r.refused.length} refused: ${r.refused.map((x) => `${x.domain} (${x.reason})`).join("; ")}` : ""}`);
      qc.invalidateQueries({ queryKey: ["ai-queue"] });
      qc.invalidateQueries({ queryKey: ["ai-sites"] });
      setEstimate(null);
    },
    onError: notifyError,
  });
  return (
    <Stack>
      <Card withBorder>
        <Title order={5}>Specs from a CSV</Title>
        <Text size="xs" c="dimmed" mb="xs">
          Columns: domain, brand_name, topic (required), primary_locale, extra_locales (separated by ;), page_target, budget_cap_usd, audience. Only your
          generated sites; a file with any error changes nothing.
        </Text>
        <Textarea autosize minRows={4} maxRows={14} ff="monospace" value={csv} onChange={(e) => setCsv(e.currentTarget.value)} />
        <Group mt="xs">
          <Button variant="light" onClick={() => runImport.mutate(true)} loading={runImport.isPending}>
            Check
          </Button>
          <Button onClick={() => runImport.mutate(false)} disabled={!imported || imported.errors.length > 0 || !imported.dry_run}>
            Save {imported?.valid ?? 0} specs
          </Button>
        </Group>
        {imported && imported.errors.length > 0 && (
          <Alert color="red" mt="xs" title={`${imported.errors.length} rows with errors`}>
            {imported.errors.slice(0, 20).map((e) => (
              <Text key={e.line} size="sm">
                line {e.line} {e.domain}: {Object.entries(e.errors).map(([k, v]) => `${k}: ${v}`).join("; ")}
              </Text>
            ))}
          </Alert>
        )}
      </Card>
      <Card withBorder>
        <Group justify="space-between" mb="xs">
          <Title order={5}>Start many</Title>
          <TextInput placeholder="Search site" value={search} onChange={(e) => (setSearch(e.currentTarget.value), setPage(1))} w={220} leftSection={<IconSearch size={14} />} />
        </Group>
        {!sites.data ? (
          <Loading />
        ) : (
          <Table fz="sm" striped>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={30} />
                <Table.Th>Site</Table.Th>
                <Table.Th>Topic</Table.Th>
                <Table.Th>Pages × locales</Table.Th>
                <Table.Th>Cap</Table.Th>
                <Table.Th>Latest run</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {sites.data.results.map((s) => (
                <Table.Tr key={s.site}>
                  <Table.Td>
                    <Checkbox aria-label={s.domain} checked={picked.includes(s.site)} onChange={(e) => (setEstimate(null), setPicked(e.currentTarget.checked ? [...picked, s.site] : picked.filter((x) => x !== s.site)))} />
                  </Table.Td>
                  <Table.Td>{s.domain}</Table.Td>
                  <Table.Td>{s.topic}</Table.Td>
                  <Table.Td>
                    {s.page_target} × {s.locales.length}
                  </Table.Td>
                  <Table.Td>{money(s.budget_cap_usd ?? "0")}</Table.Td>
                  <Table.Td>{s.status ? <RunBadge status={s.status} /> : "—"}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
        {sites.data && sites.data.count > sites.data.page_size && <Pager count={sites.data.count} page={sites.data.page} onChange={setPage} size={sites.data.page_size} />}
        <Group mt="sm">
          <Button variant="light" disabled={!picked.length} onClick={() => estimateGroup.mutate()} loading={estimateGroup.isPending}>
            Estimate {picked.length} sites
          </Button>
          <Button disabled={!estimate || !estimate.within_monthly_budget} onClick={() => confirm(`Start ${picked.length} runs (estimate ${money(estimate?.usd)})?`) && start.mutate()} loading={start.isPending}>
            Generate drafts
          </Button>
        </Group>
        {estimate && (
          <Stack gap={4} mt="xs">
            <Group>
              <Badge variant="light">estimate {money(estimate.usd)}</Badge>
              {estimate.monthly_budget_left !== null && <Badge color={estimate.within_monthly_budget ? "teal" : "red"}>monthly budget left {money(estimate.monthly_budget_left)}</Badge>}
            </Group>
            {estimate.sites.map((s) => (
              <Text key={s.site} size="sm" c={s.within_budget ? undefined : "red"}>
                {s.domain}: {money(s.usd)} · {s.localized_urls} URLs {s.within_budget ? "" : "— over its own cap, will be refused"}
              </Text>
            ))}
          </Stack>
        )}
      </Card>
    </Stack>
  );
}
