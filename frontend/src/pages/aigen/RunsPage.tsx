import { Alert, Anchor, Badge, Button, Card, Checkbox, Group, MultiSelect, SimpleGrid, Stack, Table, Tabs, Text, Textarea, Title } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import { IconExternalLink, IconPlus } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { NewSiteModal } from "../Sites";
import { api, post, qs, type AiRun } from "../../api";
import { Loading, fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { RUN_ACTIVE, RunBadge, human, money } from "./shared";

type QueueRun = AiRun & { domain: string };
type Queue = { count: number; results: QueueRun[]; month_spend_usd: string; monthly_quota_usd: string | null };
type AiSite = {
  site: number;
  domain: string;
  site_status: string;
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

const STATUSES = ["queued", "planning", "generating", "awaiting_blueprint_review", "awaiting_structure_review", "draft_ready", "awaiting_approval", "ready_to_deploy", "deployed", "paused", "paused_budget", "failed", "cancelled"];

/** The AI sites: each opens its workspace. Below, every run at once and many sites from a CSV. */
export default function AiRunsPage() {
  const [tab, setTab] = useState<string | null>("sites");
  const [creating, { open, close }] = useDisclosure(false);
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>AI Generator</Title>
        <Button leftSection={<IconPlus size={16} />} onClick={open}>
          New AI site
        </Button>
      </Group>
      <NewSiteModal opened={creating} onClose={close} aiOnly />
      <Tabs value={tab} onChange={setTab}>
        <Tabs.List>
          <Tabs.Tab value="sites">Sites</Tabs.Tab>
          <Tabs.Tab value="runs">All runs</Tabs.Tab>
          <Tabs.Tab value="bulk">Many sites (CSV)</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="sites" pt="md">
          <SitesGrid onNew={open} />
        </Tabs.Panel>
        <Tabs.Panel value="runs" pt="md">
          <RunsQueue />
        </Tabs.Panel>
        <Tabs.Panel value="bulk" pt="md">
          <Bulk />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

/** Where each site is: one card per site, the stage in words and the way in. */
function stageOf(s: AiSite): [string, string] {
  if (["live", "deployed"].includes(s.site_status)) return ["Live", "green"];
  if (!s.has_spec) return ["Not set up", "gray"];
  if (!s.status) return ["Ready to generate", "blue"];
  if (RUN_ACTIVE.includes(s.status)) return ["Generating…", "blue"];
  if (["failed", "paused", "paused_budget"].includes(s.status)) return [human(s.status), "orange"];
  return ["Draft to check", "yellow"];
}

function SitesGrid({ onNew }: { onNew: () => void }) {
  const sites = useQuery({
    queryKey: ["ai-sites"],
    queryFn: () => api<AiSite[]>("/ai-generator/sites/"),
    refetchInterval: (q) => (q.state.data?.some((s) => s.status && RUN_ACTIVE.includes(s.status)) ? 5000 : false),
  });
  if (!sites.data) return <Loading />;
  if (!sites.data.length)
    return (
      <Card withBorder padding="xl">
        <Stack align="center" gap="sm">
          <Title order={4}>No AI sites yet</Title>
          <Text c="dimmed" ta="center" maw={420}>
            Pick a domain, describe the site, and Claude writes, designs and publishes it after you check it.
          </Text>
          <Button leftSection={<IconPlus size={16} />} onClick={onNew}>
            New AI site
          </Button>
        </Stack>
      </Card>
    );
  return (
    <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }}>
      {sites.data.map((s) => {
        const [stage, color] = stageOf(s);
        return (
          <Card key={s.site} withBorder padding="lg" component={Link} to={`/sites/${s.site}?tab=ai`} style={{ textDecoration: "none", color: "inherit" }}>
            <Group justify="space-between" mb={6} wrap="nowrap">
              <Text fw={700} truncate>
                {s.domain}
              </Text>
              <Badge color={color} variant="light">
                {stage}
              </Badge>
            </Group>
            <Text size="sm" c="dimmed" lineClamp={1} mb="sm">
              {s.topic || "No topic yet"}
            </Text>
            <Group justify="space-between">
              <Text size="xs" c="dimmed">
                {s.has_spec ? `${s.page_target} pages · ${s.locales.join(", ")}` : "Open to set it up"}
                {s.cost_usd ? ` · ${money(s.cost_usd)}` : ""}
              </Text>
              {stage === "Live" && (
                <Text
                  span
                  size="xs"
                  c="blue"
                  role="link"
                  aria-label={`Open ${s.domain}`}
                  onClick={(e) => {
                    e.preventDefault();
                    window.open(`https://${s.domain}/`, "_blank", "noopener");
                  }}
                >
                  <IconExternalLink size={14} />
                </Text>
              )}
            </Group>
          </Card>
        );
      })}
    </SimpleGrid>
  );
}

function RunsQueue() {
  const qc = useQueryClient();
  const [statuses, setStatuses] = useState<string[]>([]);
  const [picked, setPicked] = useState<number[]>([]);
  const queue = useQuery({
    queryKey: ["ai-queue", statuses],
    queryFn: () => api<Queue>(`/ai-generator/runs/${qs({ status: statuses.join(",") || undefined })}`),
    refetchInterval: (q) => (q.state.data?.results.some((r) => RUN_ACTIVE.includes(r.status)) ? 4000 : false),
  });
  const act = useMutation({
    mutationFn: (action: string) => post<{ done: number[]; skipped: { run: number; reason: string }[] }>("/ai-generator/bulk/runs/", { run_ids: picked, action }),
    onSuccess: (r, action) => {
      notifyOk(`${human(action)}: ${r.done.length} runs${r.skipped.length ? `, ${r.skipped.length} skipped (${r.skipped[0].reason})` : ""}`);
      qc.invalidateQueries({ queryKey: ["ai-queue"] });
    },
    onError: notifyError,
  });
  if (!queue.data) return <Loading />;
  const rows = queue.data.results;
  return (
    <Stack>
      <Group justify="space-between">
        <MultiSelect placeholder="All statuses" data={STATUSES.map((s) => ({ value: s, label: human(s) }))} value={statuses} onChange={setStatuses} clearable w={420} />
        <Text size="sm">
          Claude this month: <b>{money(queue.data.month_spend_usd)}</b>
          {queue.data.monthly_quota_usd ? ` of ${money(queue.data.monthly_quota_usd)} (Costs → budgets, “claude”)` : " (no monthly cap set)"}
        </Text>
      </Group>
      {picked.length > 0 && (
        <Group>
          <Text size="sm">{picked.length} selected:</Text>
          {["pause", "resume", "cancel"].map((a) => (
            <Button key={a} size="xs" variant={a === "cancel" ? "light" : "default"} color={a === "cancel" ? "red" : undefined} onClick={() => (a !== "cancel" || confirm(`Cancel ${picked.length} runs?`)) && act.mutate(a)}>
              {human(a)}
            </Button>
          ))}
        </Group>
      )}
      <Table.ScrollContainer minWidth={760}>
        <Table striped fz="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th w={30}>
                <Checkbox aria-label="All" checked={rows.length > 0 && picked.length === rows.length} onChange={(e) => setPicked(e.currentTarget.checked ? rows.map((r) => r.id) : [])} />
              </Table.Th>
              <Table.Th>Run</Table.Th>
              <Table.Th>Site</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th>Pages</Table.Th>
              <Table.Th>Spent / cap</Table.Th>
              <Table.Th>Started</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((r) => (
              <Table.Tr key={r.id}>
                <Table.Td>
                  <Checkbox aria-label={`Run ${r.id}`} checked={picked.includes(r.id)} onChange={(e) => setPicked(e.currentTarget.checked ? [...picked, r.id] : picked.filter((x) => x !== r.id))} />
                </Table.Td>
                <Table.Td>#{r.id}</Table.Td>
                <Table.Td>
                  <Anchor component={Link} to={`/sites/${r.site}?tab=ai`}>
                    {r.domain}
                  </Anchor>
                </Table.Td>
                <Table.Td>
                  <RunBadge status={r.status} />
                  {r.error && (
                    <Text size="xs" c="dimmed" lineClamp={1} maw={260}>
                      {r.error}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  {Object.entries(r.pages_by_status)
                    .map(([s, n]) => `${n} ${human(s)}`)
                    .join(", ") || "—"}
                </Table.Td>
                <Table.Td>
                  {money(r.cost_usd)} / {money(r.budget_cap_usd)}
                </Table.Td>
                <Table.Td>
                  {fmtDate(r.created_at)} · {r.started_by}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {!rows.length && <Text c="dimmed">No runs yet: start one on a site's AI Generator tab or under Many sites.</Text>}
    </Stack>
  );
}

function Bulk() {
  const qc = useQueryClient();
  const sites = useQuery({ queryKey: ["ai-sites"], queryFn: () => api<AiSite[]>("/ai-generator/sites/") });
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
          Columns: domain, brand_name, topic (required), primary_locale, extra_locales (separated by ;), page_target, budget_cap_usd, audience, length. Only your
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
        <Title order={5}>Start many</Title>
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
              {sites.data.filter((s) => s.has_spec).map((s) => (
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
