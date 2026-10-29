/** Traffic: people and bots on every site, from the servers' logs (docs/TRAFFIC.md). */
import { Alert, Anchor, Badge, Card, Group, SegmentedControl, SimpleGrid, Stack, Table, Text, TextInput, Title, Tooltip, UnstyledButton } from "@mantine/core";
import { IconAlertTriangle, IconChevronDown, IconChevronUp, IconSearch } from "@tabler/icons-react";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, qs, type Page, type TrafficSiteRow, type TrafficSummary } from "../../api";
import { Delta, Sparkline, VIZ_CSS } from "../../components/charts";
import { Loading, Pager, ago, useMe } from "../../components/common";
import { CsvLink } from "../../components/Export";
import { useCurrentProject } from "../../components/project";
import { TagFilter } from "../../components/tags";
import { Freshness, QualityBadge, Tile, TrafficChart } from "./parts";

type Sort = { key: string; dir: "asc" | "desc" };
// the server's natural direction per column (apps.traffic.report.SORTS): what needs a look comes first
const NATURAL: Record<string, "asc" | "desc"> = {
  name: "asc",
  pageviews: "desc",
  visitors: "desc",
  googlebot: "desc",
  googlebot_last: "asc",
  bots: "desc",
  not_found: "desc",
};

function SortHeader({ k, sort, onSort, children, align }: { k: string; sort: Sort; onSort: (s: Sort) => void; children: ReactNode; align?: "right" }) {
  const active = sort.key === k;
  const Icon = sort.dir === "asc" ? IconChevronUp : IconChevronDown;
  return (
    <Table.Th ta={align}>
      <UnstyledButton
        onClick={() =>
          onSort({
            key: k,
            dir: active ? (sort.dir === "asc" ? "desc" : "asc") : NATURAL[k],
          })
        }
        style={{
          fontWeight: 600,
          fontSize: "inherit",
          display: "inline-flex",
          alignItems: "center",
          gap: 4,
        }}
      >
        {children}
        {active && <Icon size={13} />}
      </UnstyledButton>
    </Table.Th>
  );
}

/** How much of what the page shows can be trusted: sites by Data Quality, and what the signals leave out. */
function DataQuality({ data }: { data: TrafficSummary }) {
  const q = data.quality;
  const order = ["ok", "catching_up", "stale", "pending", "error"] as const;
  if (!order.some((k) => k !== "ok" && q[k] > 0) && !data.signals.unsure) return null;
  return (
    <Group gap="xs">
      <Text size="sm" c="dimmed">
        Data quality:
      </Text>
      {order
        .filter((k) => q[k] > 0)
        .map((k) => (
          <Group key={k} gap={4}>
            <QualityBadge q={k} />
            <Text size="sm">{q[k]}</Text>
          </Group>
        ))}
      {data.signals.unsure > 0 && (
        <Text size="xs" c="dimmed">
          · signals leave out {data.signals.unsure} sites whose data is not whole yet
        </Text>
      )}
    </Group>
  );
}

function Signals({ data, isAdmin }: { data: TrafficSummary; isAdmin: boolean }) {
  const s = data.signals;
  const groups = [
    {
      key: "gone",
      title: "Googlebot stopped visiting",
      hint: "Live for two weeks or more, verified Googlebot came in the two weeks before and not in the last 3 days (sites with whole data only)",
      color: "red",
      items: s.googlebot_gone.map((x) => ({
        id: x.id,
        domain: x.domain,
        note: x.last_seen ? `last seen ${ago(x.last_seen)}` : "",
      })),
    },
    {
      key: "zero",
      title: "Traffic dropped to zero",
      hint: "No page views for 2 days after two weeks of 10 or more a day",
      color: "orange",
      items: s.traffic_zero.map((x) => ({
        id: x.id,
        domain: x.domain,
        note: `was ${x.before_per_day}/day`,
      })),
    },
    {
      key: "404",
      title: "Many 404s",
      hint: "Yesterday: 100 or more, and over 5× the usual",
      color: "yellow",
      items: s.not_found_spike.map((x) => ({
        id: x.id,
        domain: x.domain,
        note: `${x.not_found} (usually ${x.usual})${x.cause === "scan" ? ", a scanner" : ""}`,
      })),
    },
    {
      key: "refused",
      title: "Search engines turned away",
      hint: "Yesterday: Googlebot or Bingbot, verified by address, answered 403/410/429/503 — a gate or a rule cuts the indexing",
      color: "red",
      items: s.search_engine_refused.map((x) => ({
        id: x.id,
        domain: x.domain,
        note: Object.entries(x.refused)
          .map(([bot, n]) => `${bot} ${n}×`)
          .join(", "),
      })),
    },
  ].filter((g) => g.items.length);
  if (!groups.length && !(isAdmin && data.stale_servers.length)) return null;
  return (
    <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} spacing="sm">
      {groups.map((g) => (
        <Card key={g.key} withBorder padding="sm" style={{ borderLeft: `3px solid var(--mantine-color-${g.color}-6)` }}>
          <Group justify="space-between" mb={6}>
            <Tooltip label={g.hint} multiline maw={300} withArrow>
              <Text fw={600} size="sm">
                {g.title}
              </Text>
            </Tooltip>
            <Badge color={g.color} variant="light">
              {g.items.length}
            </Badge>
          </Group>
          <Stack gap={2}>
            {g.items.slice(0, 6).map((i) => (
              <Text key={i.id} size="sm" lineClamp={1}>
                <Anchor component={Link} to={`/sites/${i.id}?tab=traffic`} fw={600}>
                  {i.domain}
                </Anchor>
                {i.note && <Text span c="dimmed" size="sm">{` · ${i.note}`}</Text>}
              </Text>
            ))}
            {g.items.length > 6 && (
              <Text size="xs" c="dimmed">
                and {g.items.length - 6} more
              </Text>
            )}
          </Stack>
        </Card>
      ))}
      {isAdmin && data.stale_servers.length > 0 && (
        <Card withBorder padding="sm" style={{ borderLeft: "3px solid var(--mantine-color-gray-6)" }}>
          <Group justify="space-between" mb={6}>
            <Text fw={600} size="sm">
              Servers not reporting
            </Text>
            <Badge color="gray" variant="light">
              {data.stale_servers.length}
            </Badge>
          </Group>
          <Stack gap={2}>
            {data.stale_servers.slice(0, 6).map((s) => (
              <Text key={s.id} size="sm" lineClamp={2}>
                <Text span fw={600}>
                  {s.name}
                </Text>
                <Text span c="dimmed" size="sm">
                  {` · ${s.status === "partial" ? `${s.failed_sites} sites not read: ` : ""}${s.error || (s.collected_at ? `last read in full ${ago(s.collected_at)}` : "never read in full")}`}
                </Text>
              </Text>
            ))}
          </Stack>
        </Card>
      )}
    </SimpleGrid>
  );
}

export default function TrafficPage() {
  const [params, setParams] = useSearchParams();
  const isAdmin = useMe().data?.role === "admin";
  const project = useCurrentProject().id ?? "";
  const days = params.get("days") ?? "7";
  const tags = params.get("tags") ?? "";
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  // a link may ask for an order (the Dashboard's "Googlebot stopped visiting": the longest gone first)
  const [sort, setSort] = useState<Sort>(() => {
    const key = params.get("sort") ?? "";
    return key in NATURAL ? { key, dir: NATURAL[key] } : { key: "pageviews", dir: "desc" };
  });
  const [page, setPage] = useState(1);
  const set = (key: string, value: string | null) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
    setPage(1);
  };
  const filters = { days, tags, project };
  const head = useQuery({
    queryKey: ["traffic", filters],
    queryFn: () => api<TrafficSummary>(`/traffic/${qs(filters)}`),
    placeholderData: keepPreviousData,
  });
  const listFilters = {
    ...filters,
    q: debouncedQ,
    sort: sort.key,
    dir: sort.dir,
  };
  const list = useQuery({
    queryKey: ["traffic", "sites", listFilters, page],
    queryFn: () => api<Page<TrafficSiteRow>>(`/traffic/sites/${qs({ ...listFilters, page })}`),
    placeholderData: keepPreviousData,
  });
  const onSort = (s: Sort) => (setSort(s), setPage(1));
  const d = head.data;

  return (
    <Stack>
      <style>{VIZ_CSS}</style>
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={2}>Traffic</Title>
          <Freshness at={d?.collected_at ?? null} empty="No collection has answered yet" />
        </div>
        <Group gap="xs">
          <TagFilter value={tags} onChange={(v) => set("tags", v)} />
          <SegmentedControl
            value={days}
            onChange={(v) => set("days", v === "7" ? null : v)}
            data={[
              { value: "7", label: "7 days" },
              { value: "30", label: "30 days" },
              { value: "90", label: "90 days" },
            ]}
          />
        </Group>
      </Group>
      {!d ? (
        <Loading />
      ) : (
        <>
          {d.now.requests === 0 && d.before.requests === 0 && (
            <Alert color="blue" variant="light" icon={<IconAlertTriangle size={18} />} title="No traffic counted yet">
              Servers are read once an hour. Every site writes its access log once its Caddy snippet is applied again: an admin runs <code>manage.py traffic_enable_logs</code> (a
              Crawler Access rollout) or presses Apply all in Crawler Access.
            </Alert>
          )}
          <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }} spacing="sm">
            <Tile label="Page views" value={d.now.pageviews} hint="Pages opened by estimated people: a browser's User-Agent, not a known bot">
              <Delta now={d.now.pageviews} before={d.before.pageviews} />
            </Tile>
            <Tile label="Visitors a day" value={Math.round(d.now.visitors / d.days)} hint="Distinct estimated people each day, averaged over the period (±3 %)">
              <Delta now={Math.round(d.now.visitors / d.days)} before={Math.round(d.before.visitors / d.days)} />
            </Tile>
            <Tile
              label="Googlebot ✓"
              value={d.now.googlebot}
              hint={`Verified: its address is in Google's published ranges. ${d.now.googlebot_claimed - d.now.googlebot} more requests only said they were Googlebot.`}
            >
              {d.ranges.googlebot ? (
                <Delta now={d.now.googlebot} before={d.before.googlebot} />
              ) : (
                <Text size="xs" c="orange">
                  Google's ranges not loaded yet
                </Text>
              )}
            </Tile>
            <Tile label="Bingbot ✓" value={d.now.bingbot} hint="Verified against Bing's published ranges">
              <Delta now={d.now.bingbot} before={d.before.bingbot} />
            </Tile>
            <Tile label="Unknown clients" value={d.now.unknown_requests} hint="Requests from neither a browser nor a known bot: not counted as people">
              <Delta now={d.now.unknown_requests} before={d.before.unknown_requests} upIsGood={false} />
            </Tile>
            <Tile label="404s" value={d.now.not_found}>
              <Delta now={d.now.not_found} before={d.before.not_found} upIsGood={false} />
            </Tile>
          </SimpleGrid>
          <DataQuality data={d} />
          <Signals data={d} isAdmin={isAdmin} />
          <TrafficChart series={d.series} />
        </>
      )}
      <Group justify="space-between">
        <TextInput placeholder="Search a site" leftSection={<IconSearch size={14} />} value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={240} />
        <CsvLink href={`/api/traffic/sites/export/${qs(listFilters)}`} />
      </Group>
      {list.isLoading || !list.data ? (
        <Loading />
      ) : (
        <>
          <Table.ScrollContainer minWidth={900}>
            <Table striped highlightOnHover verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <SortHeader k="name" sort={sort} onSort={onSort}>
                    Site
                  </SortHeader>
                  <Table.Th>Data</Table.Th>
                  <SortHeader k="pageviews" sort={sort} onSort={onSort} align="right">
                    Page views
                  </SortHeader>
                  <Table.Th w={130}>Trend</Table.Th>
                  <SortHeader k="visitors" sort={sort} onSort={onSort} align="right">
                    Visitors/day
                  </SortHeader>
                  <SortHeader k="googlebot" sort={sort} onSort={onSort} align="right">
                    Googlebot ✓
                  </SortHeader>
                  <SortHeader k="googlebot_last" sort={sort} onSort={onSort}>
                    Googlebot last
                  </SortHeader>
                  <SortHeader k="bots" sort={sort} onSort={onSort} align="right">
                    Bot requests
                  </SortHeader>
                  <SortHeader k="not_found" sort={sort} onSort={onSort} align="right">
                    404s
                  </SortHeader>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {list.data.results.map((r) => (
                  <Table.Tr key={r.id}>
                    <Table.Td>
                      <Anchor component={Link} to={`/sites/${r.id}?tab=traffic`} fw={500}>
                        {r.domain}
                      </Anchor>
                      <Text size="xs" c="dimmed">
                        {r.server}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <QualityBadge q={r.quality} />
                    </Table.Td>
                    <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
                      {r.pageviews.toLocaleString()}
                    </Table.Td>
                    <Table.Td className="viz">
                      <Sparkline values={r.trend} width={110} height={26} />
                    </Table.Td>
                    <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
                      {r.visitors_per_day}
                    </Table.Td>
                    <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
                      {r.googlebot.toLocaleString()}
                    </Table.Td>
                    <Table.Td>
                      {r.googlebot_last ? (
                        ago(r.googlebot_last)
                      ) : (
                        <Text size="sm" c="dimmed">
                          not in {days} days
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
                      {r.bot_requests.toLocaleString()}
                    </Table.Td>
                    <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
                      {r.not_found.toLocaleString()}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
          {list.data.results.length === 0 && (
            <Text size="sm" c="dimmed" ta="center">
              No deployed sites match
            </Text>
          )}
          <Pager count={list.data.count} page={page} onChange={setPage} />
        </>
      )}
    </Stack>
  );
}
