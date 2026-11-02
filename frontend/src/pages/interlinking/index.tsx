/**
 * Internal Linking: links between a site's own pages. A run reads the live release (nothing is fetched), reports
 * what is wrong with its links and proposes new ones from words the pages already have; an approved proposal is
 * put into the page as a Content revision (a draft, unless the site's settings publish), and a run can be rolled
 * back. No AI is called. The same tabs, for one site, on its page.
 */
import { Alert, Badge, Button, Card, Group, SimpleGrid, Stack, Switch, Table, Tabs, Text, Title } from "@mantine/core";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, qs } from "../../api";
import { Pager, ago, fmtDate } from "../../components/common";
import { SiteSearchSelect } from "../redirects/shared";
import HistoryPanel from "./History";
import { GraphPanel, PagesPanel } from "./Pages";
import SettingsPanel from "./Settings";
import { KIND_LABEL, SEVERITY, key, useRun, type Overview, type Settings } from "./shared";
import SuggestionsPanel from "./Suggestions";

function RunBar({ siteId, settings }: { siteId: number; settings: Settings }) {
  const run = useRun(siteId);
  const [full, setFull] = useState(false);
  const [dry, setDry] = useState(true);
  const allowed = { analyze: true, suggest: settings.mode !== "analyze", auto: settings.mode === "auto" };
  return (
    <Group gap="xs" align="center">
      <Button variant="light" disabled={!settings.enabled} loading={run.isPending} onClick={() => run.mutate({ kind: "analyze", full })}>
        Analyze
      </Button>
      <Button disabled={!settings.enabled || !allowed.suggest} loading={run.isPending} onClick={() => run.mutate({ kind: "suggest", full })}>
        Suggest links
      </Button>
      {allowed.auto && (
        <Button color="grape" disabled={!settings.enabled} loading={run.isPending} onClick={() => run.mutate({ kind: "auto", full, dry_run: dry })}>
          Auto {dry ? "(dry run)" : ""}
        </Button>
      )}
      <Switch size="xs" label="Read every page again" checked={full} onChange={(e) => setFull(e.currentTarget.checked)} />
      {allowed.auto && <Switch size="xs" label="Dry run" checked={dry} onChange={(e) => setDry(e.currentTarget.checked)} />}
    </Group>
  );
}

function OverviewPanel({ data }: { data: Overview }) {
  const issues = data.last_scan?.issues ?? [];
  const tile = (label: string, value: number | string, color?: string) => (
    <Card withBorder padding="sm">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text fw={700} size="xl" c={color}>
        {value}
      </Text>
    </Card>
  );
  const s = data.suggestions;
  return (
    <Stack>
      <SimpleGrid cols={{ base: 2, sm: 4 }}>
        {tile("Pages scanned", data.pages)}
        {tile("Internal links", data.links)}
        {tile("Pages without inbound links", data.orphans, data.orphans ? "orange" : undefined)}
        {tile("Broken links", data.broken, data.broken ? "red" : undefined)}
        {tile("Proposed", s.proposed)}
        {tile("Approved / applied", `${s.approved} / ${s.applied}`)}
        {tile("Rejected", s.rejected)}
        {tile("AI calls", data.ai.enabled ? `${data.ai.calls} ($${data.ai.cost_usd})` : "off")}
      </SimpleGrid>
      {data.last_run && (
        <Text size="sm" c="dimmed">
          Last run: {KIND_LABEL[data.last_run.kind]} #{data.last_run.id}, {data.last_run.status} {ago(data.last_run.created_at)}
          {data.last_run.error && ` — ${data.last_run.error}`}
        </Text>
      )}
      {!data.last_scan ? (
        <Alert variant="light">Not scanned yet: Analyze reads the site's live release (no request goes to the site).</Alert>
      ) : (
        <Card withBorder padding="sm">
          <Text fw={600} mb="xs">
            Problems in release {data.last_scan.release} ({fmtDate(data.last_scan.created_at)})
          </Text>
          {issues.length === 0 && <Text size="sm">Nothing found.</Text>}
          <Stack gap={6}>
            {issues.map((i, n) => (
              <Group key={n} gap="xs" wrap="nowrap" align="flex-start">
                <Badge color={SEVERITY[i.severity]} variant="light" miw={70}>
                  {i.severity}
                </Badge>
                <div>
                  <Text size="sm">
                    {i.message} {i.count > 1 && <Text span c="dimmed">({i.count})</Text>}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {i.pages.join(", ")}
                    {i.count > i.pages.length && " …"}
                  </Text>
                </div>
              </Group>
            ))}
          </Stack>
        </Card>
      )}
    </Stack>
  );
}

export function SiteInterlinking({ siteId }: { siteId: number }) {
  const { data } = useQuery({ queryKey: key(siteId, "overview"), queryFn: () => api<Overview>(`/interlinking/overview/${qs({ site: siteId })}`), refetchInterval: 10_000 });
  if (!data) return null;
  return (
    <Stack>
      <RunBar siteId={siteId} settings={data.settings} />
      <Tabs defaultValue="overview" keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="overview">Overview</Tabs.Tab>
          <Tabs.Tab value="suggestions">Suggestions {data.suggestions.proposed ? <Badge size="xs" ml={4}>{data.suggestions.proposed}</Badge> : null}</Tabs.Tab>
          <Tabs.Tab value="pages">Pages</Tabs.Tab>
          <Tabs.Tab value="graph">Graph</Tabs.Tab>
          <Tabs.Tab value="history">History</Tabs.Tab>
          <Tabs.Tab value="settings">Settings</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="overview" pt="md">
          <OverviewPanel data={data} />
        </Tabs.Panel>
        <Tabs.Panel value="suggestions" pt="md">
          <SuggestionsPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="pages" pt="md">
          <PagesPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="graph" pt="md">
          <GraphPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="history" pt="md">
          <HistoryPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="settings" pt="md">
          <SettingsPanel siteId={siteId} settings={data.settings} />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

export default function InterlinkingPage() {
  const [site, setSite] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const { data } = useQuery({
    queryKey: ["interlinking", "sites", page],
    queryFn: () => api<{ sites: { site: number; domain: string; pages: number; orphans: number }[]; count: number; page: number; page_size: number }>(`/interlinking/overview/${qs({ page })}`),
    enabled: !site,
    placeholderData: keepPreviousData,
  });
  return (
    <Stack>
      <Group justify="space-between" align="flex-end" wrap="nowrap">
        <div>
          <Title order={2}>Internal Linking</Title>
          <Text c="dimmed" size="sm" maw={820}>
            Links between a site's own pages, proposed from words its pages already have and put in as Content revisions. No AI is used.
          </Text>
        </div>
        <SiteSearchSelect value={site} onChange={setSite} label="Site" w={280} />
      </Group>
      {site ? (
        <SiteInterlinking siteId={Number(site)} />
      ) : (
        <Stack gap="sm">
          <Alert variant="light">The sites scanned so far. Choose one, here or above, to analyze it, see its proposals or change its settings.</Alert>
          <Table striped highlightOnHover verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Site</Table.Th>
                <Table.Th>Pages</Table.Th>
                <Table.Th>Without inbound links</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {(data?.sites ?? []).map((s) => (
                <Table.Tr key={s.site} style={{ cursor: "pointer" }} onClick={() => setSite(String(s.site))}>
                  <Table.Td>{s.domain}</Table.Td>
                  <Table.Td>{s.pages}</Table.Td>
                  <Table.Td c={s.orphans ? "orange" : undefined}>{s.orphans}</Table.Td>
                </Table.Tr>
              ))}
              {data && !data.sites.length && (
                <Table.Tr>
                  <Table.Td colSpan={3} c="dimmed">
                    No site scanned yet: choose a live site above and Analyze it.
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
          {data && data.count > data.page_size && <Pager count={data.count} page={data.page} onChange={setPage} size={data.page_size} />}
        </Stack>
      )}
    </Stack>
  );
}
