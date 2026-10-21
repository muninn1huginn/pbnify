import { ActionIcon, Anchor, Badge, Button, Card, Group, SegmentedControl, Select, SimpleGrid, Stack, Switch, Table, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconBell, IconCalendarDue, IconCheck, IconClockQuestion, IconHeartbeat, IconRefresh, IconSearch, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, qs } from "../api";
import type { CsvColumn } from "../lib/csv";
import { StateBar, VIZ_CSS } from "../components/charts";
import { CsvButton } from "../components/Export";
import { Loading, Pager, ago, fmtDate, useMe } from "../components/common";
import { notifyOk } from "../components/notify";
import { useCurrentProject } from "../components/project";

type SiteRow = {
  id: number;
  domain: string;
  status: string;
  server: string;
  up: boolean | null;
  status_code: number | null;
  response_ms: number | null;
  ssl_days_left: number | null;
  problems: string[];
  checked_at: string | null;
  uptime_pct: number | null;
  checks: number;
  avg_response_ms: number | null;
  daily: (number | null)[];
};
type AlertRow = { id: number; key: string; severity: string; message: string; affected: string[]; opened_at: string; resolved_at: string | null };
type Expiring = { kind: "domain" | "ssl"; name: string; date: string | null; days_left: number; auto_renew: boolean; site_id: number | null };
type Monitoring = {
  days: number;
  dates: string[];
  summary: {
    sites: number;
    up: number;
    down: number;
    unchecked: number;
    uptime_pct: number | null;
    avg_response_ms: number | null;
    checks: number;
    open_alerts: number;
    expiring_30: number;
  };
  alerts: AlertRow[];
  sites: SiteRow[];
  expiring: Expiring[];
};

const siteCsv = (days: number): CsvColumn<SiteRow>[] => [
  { label: "Site", value: (s) => s.domain },
  { label: "Site status", value: (s) => s.status },
  { label: "Server", value: (s) => s.server },
  { label: "Up", value: (s) => s.up },
  { label: "HTTP status", value: (s) => s.status_code },
  { label: "Response ms", value: (s) => s.response_ms },
  { label: `Uptime % (${days} d)`, value: (s) => s.uptime_pct },
  { label: "Checks", value: (s) => s.checks },
  { label: "Avg response ms", value: (s) => s.avg_response_ms },
  { label: "Certificate days left", value: (s) => s.ssl_days_left },
  { label: "Problems", value: (s) => s.problems.join("; ") },
  { label: "Checked", value: (s) => s.checked_at },
];
const ALERT_CSV: CsvColumn<AlertRow>[] = [
  { label: "Severity", value: (a) => a.severity },
  { label: "Alert", value: (a) => a.message },
  { label: "Affected", value: (a) => a.affected.join("; ") },
  { label: "Opened", value: (a) => a.opened_at },
  { label: "Resolved", value: (a) => a.resolved_at },
];
const EXPIRING_CSV: CsvColumn<Expiring>[] = [
  { label: "What", value: (e) => (e.kind === "ssl" ? "certificate" : "domain") },
  { label: "Name", value: (e) => e.name },
  { label: "Expires", value: (e) => e.date },
  { label: "Days left", value: (e) => e.days_left },
  { label: "Auto-renew", value: (e) => e.auto_renew },
];

const GREEN = "#0ca30c";
const YELLOW = "#fab219";
const RED = "#d03b3b";
const GRAY = "#c3c2b7";

/** One cell per day, like a status page: green when fully up, amber for a dip, red below 95 %, grey without checks. */
function UptimeStrip({ daily, dates }: { daily: (number | null)[]; dates: string[] }) {
  const w = 100 / Math.max(daily.length, 1);
  return (
    <svg width="100%" height={18} viewBox="0 0 100 18" preserveAspectRatio="none" role="img" aria-label="Uptime per day">
      {daily.map((v, i) => (
        <rect key={i} x={i * w + w * 0.12} y={0} width={w * 0.76} height={18} rx={0.8} fill={v == null ? GRAY : v >= 99.9 ? GREEN : v >= 95 ? YELLOW : RED}>
          <title>{`${dates[i]}: ${v == null ? "no checks" : `${v}% up`}`}</title>
        </rect>
      ))}
    </svg>
  );
}

function Now({ s }: { s: SiteRow }) {
  if (s.up == null)
    return (
      <Group gap={6} wrap="nowrap">
        <IconClockQuestion size={15} color="#898781" />
        <Text size="sm" c="dimmed">
          Not checked
        </Text>
      </Group>
    );
  const label = s.up ? `Up${s.status_code ? ` · ${s.status_code}` : ""}` : `Down${s.status_code ? ` · ${s.status_code}` : ""}`;
  const badge = (
    <Group gap={6} wrap="nowrap">
      {s.up ? <IconCheck size={15} color={GREEN} /> : <IconX size={15} color={RED} />}
      <Text size="sm" c={s.up ? undefined : "red.7"} fw={s.up ? undefined : 600}>
        {label}
      </Text>
    </Group>
  );
  return s.problems.length ? (
    <Tooltip label={s.problems.join("; ")} multiline maw={380} withArrow>
      {badge}
    </Tooltip>
  ) : (
    badge
  );
}

function Tile({
  icon: Icon,
  title,
  value,
  color,
  active,
  onClick,
  children,
}: {
  icon: typeof IconCheck;
  title: string;
  value: React.ReactNode;
  color?: string;
  active?: boolean;
  onClick?: () => void;
  children: React.ReactNode;
}) {
  return (
    <Card
      withBorder
      padding="md"
      onClick={onClick}
      className={onClick ? "pb-lift" : undefined}
      style={{ cursor: onClick ? "pointer" : undefined, outline: active ? "2px solid var(--mantine-primary-color-filled)" : undefined }}
    >
      <Group justify="space-between" mb={6} wrap="nowrap">
        <Group gap={8} wrap="nowrap">
          <Icon size={20} />
          <Text fw={600}>{title}</Text>
        </Group>
        <Text fz={26} fw={600} lh={1} c={color}>
          {value}
        </Text>
      </Group>
      <Stack gap={6}>{children}</Stack>
    </Card>
  );
}

const daysColor = (d: number) => (d <= 7 ? "red" : d <= 30 ? "orange" : "gray");

const PAGE = 50;

export default function MonitoringPage() {
  const qc = useQueryClient();
  const isAdmin = useMe().data?.role === "admin";
  const project = useCurrentProject().id;
  const [days, setDays] = useState("7");
  const [state, setState] = useState<"all" | "down" | "up" | "unchecked">("all");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState("problems");
  const [showResolved, setShowResolved] = useState(false);
  const [page, setPage] = useState(1);
  const { data, isLoading } = useQuery({
    queryKey: ["monitoring", days, project],
    queryFn: () => api<Monitoring>(`/monitoring/${qs({ days, project })}`),
    refetchInterval: 60_000,
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["monitoring"] });
  const checkNow = useMutation({ mutationFn: (id: number) => post(`/sites/${id}/health_check/`), onSuccess: () => (notifyOk("Checked"), refresh()) });
  const resolve = useMutation({
    mutationFn: (id: number) => post(`/monitoring/alerts/${id}/resolve/`),
    onSuccess: () => (notifyOk("Alert closed: the next failing check opens a new one"), refresh()),
  });

  if (isLoading || !data) return <Loading />;
  const sum = data.summary;
  const alerts = data.alerts.filter((a) => showResolved || !a.resolved_at);
  const rows = data.sites
    .filter((s) => (state === "all" ? true : state === "down" ? s.up === false : state === "up" ? s.up === true : s.up == null))
    .filter((s) => !q || `${s.domain} ${s.server}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) =>
      sort === "name"
        ? a.domain.localeCompare(b.domain)
        : sort === "uptime"
          ? (a.uptime_pct ?? 101) - (b.uptime_pct ?? 101)
          : sort === "slow"
            ? (b.avg_response_ms ?? -1) - (a.avg_response_ms ?? -1)
            : Number(a.up !== false) - Number(b.up !== false) || (a.uptime_pct ?? 101) - (b.uptime_pct ?? 101) || a.domain.localeCompare(b.domain),
    );
  // Filter and sort over every site; render one page of them (thousands of rows with a day strip each are slow).
  const shown = rows.slice((page - 1) * PAGE, page * PAGE);

  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={2}>Monitoring</Title>
          <Text size="sm" c="dimmed" mt={2}>
            Every placed site is checked over HTTPS each hour (status, response time, certificate); alerts go to Telegram.
          </Text>
        </div>
        <SegmentedControl
          value={days}
          onChange={setDays}
          data={[
            { value: "7", label: "7 days" },
            { value: "30", label: "30 days" },
            { value: "90", label: "90 days" },
          ]}
        />
      </Group>

      <style>{VIZ_CSS}</style>
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
        <Tile
          icon={IconHeartbeat}
          title="Up now"
          value={`${sum.up}/${sum.sites}`}
          color={sum.down ? "red.7" : undefined}
          active={state === "down"}
          onClick={() => (setState(state === "down" ? "all" : "down"), setPage(1))}
        >
          <StateBar
            parts={[
              { key: "up", label: "Up", color: GREEN, n: sum.up },
              { key: "down", label: "Down", color: RED, n: sum.down },
              { key: "never", label: "Not checked", color: GRAY, n: sum.unchecked },
            ]}
            empty="no placed sites yet"
          />
          {sum.down > 0 && (
            <Text size="xs" c="red.7" fw={600}>
              {sum.down} down — click to list them
            </Text>
          )}
        </Tile>
        <Tile icon={IconCheck} title="Uptime" value={sum.uptime_pct == null ? "—" : `${sum.uptime_pct}%`}>
          <Text size="sm">{sum.avg_response_ms == null ? "no checks in this period" : `${sum.avg_response_ms} ms average response`}</Text>
          <Text size="xs" c="dimmed">
            {sum.checks} checks in {data.days} days
          </Text>
        </Tile>
        <Tile icon={IconBell} title="Open alerts" value={sum.open_alerts} color={sum.open_alerts ? "red.7" : undefined}>
          <Text size="sm">{sum.open_alerts ? "see the list below" : "all quiet"}</Text>
          <Text size="xs" c="dimmed">
            One alert per incident: a whole server down is one alert, not one per site
          </Text>
        </Tile>
        <Tile icon={IconCalendarDue} title="Expiring ≤ 30 d" value={sum.expiring_30} color={sum.expiring_30 ? "orange.7" : undefined}>
          <Text size="sm">domains and certificates</Text>
          <Text size="xs" c="dimmed">
            Certificates renew on their own; a short one means renewal is failing
          </Text>
        </Tile>
      </SimpleGrid>

      <Card withBorder padding="md">
        <Group justify="space-between" mb="xs">
          <Group gap={8}>
            <IconAlertTriangle size={18} />
            <Text fw={600}>Alerts</Text>
          </Group>
          <Group gap="sm">
            <Switch size="sm" label={`Resolved in ${data.days} days`} checked={showResolved} onChange={(e) => setShowResolved(e.currentTarget.checked)} />
            <CsvButton name="alerts" columns={ALERT_CSV} rows={alerts} />
          </Group>
        </Group>
        {alerts.length === 0 ? (
          <Text size="sm" c="dimmed" py="xs">
            {showResolved ? "No alerts in this period." : "No open alerts: every check passes."}
          </Text>
        ) : (
          <Stack gap={0}>
            {alerts.map((a) => (
              <Group
                key={a.id}
                justify="space-between"
                wrap="nowrap"
                py={8}
                style={{ borderTop: "1px solid var(--mantine-color-default-border)", opacity: a.resolved_at ? 0.6 : 1 }}
              >
                <Group gap="sm" wrap="nowrap" style={{ minWidth: 0 }}>
                  <Badge color={a.resolved_at ? "gray" : a.severity === "critical" ? "red" : "orange"} variant="light" radius="sm" w={86}>
                    {a.resolved_at ? "resolved" : a.severity}
                  </Badge>
                  <div style={{ minWidth: 0 }}>
                    <Text size="sm" fw={500}>
                      {a.message}
                    </Text>
                    <Text size="xs" c="dimmed" truncate>
                      {a.affected.slice(0, 6).join(", ")}
                      {a.affected.length > 6 ? ` +${a.affected.length - 6} more` : ""}
                    </Text>
                  </div>
                </Group>
                <Group gap="sm" wrap="nowrap">
                  <Tooltip label={fmtDate(a.opened_at)}>
                    <Text size="xs" c="dimmed">
                      {a.resolved_at ? `closed ${ago(a.resolved_at)}` : `since ${ago(a.opened_at).replace(" ago", "")}`}
                    </Text>
                  </Tooltip>
                  {isAdmin && !a.resolved_at && (
                    <Button size="compact-xs" variant="subtle" onClick={() => resolve.mutate(a.id)} loading={resolve.isPending && resolve.variables === a.id}>
                      Resolve
                    </Button>
                  )}
                </Group>
              </Group>
            ))}
          </Stack>
        )}
      </Card>

      <Group gap="sm" align="center" wrap="wrap">
        <SegmentedControl
          value={state}
          onChange={(v) => (setState(v as typeof state), setPage(1))}
          data={[
            { value: "all", label: `All ${sum.sites}` },
            { value: "down", label: `Down ${sum.down}` },
            { value: "up", label: "Up" },
            { value: "unchecked", label: "Not checked" },
          ]}
        />
        <TextInput placeholder="Search site or server" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={220} leftSection={<IconSearch size={14} />} />
        <Select
          w={170}
          value={sort}
          onChange={(v) => (setSort(v ?? "problems"), setPage(1))}
          allowDeselect={false}
          data={[
            { value: "problems", label: "Problems first" },
            { value: "uptime", label: "Lowest uptime" },
            { value: "slow", label: "Slowest" },
            { value: "name", label: "Name" },
          ]}
        />
        <div style={{ marginLeft: "auto" }}>
          <CsvButton name="monitoring" columns={siteCsv(data.days)} rows={rows} />
        </div>
      </Group>

      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={900}>
          <Table highlightOnHover verticalSpacing="sm" horizontalSpacing="md">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Site</Table.Th>
                <Table.Th>Now</Table.Th>
                <Table.Th w={260}>Uptime, {data.days} days</Table.Th>
                <Table.Th>Response</Table.Th>
                <Table.Th>Certificate</Table.Th>
                <Table.Th>Checked</Table.Th>
                <Table.Th w={50} />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {shown.map((s) => (
                <Table.Tr key={s.id}>
                  <Table.Td>
                    <Anchor component={Link} to={`/sites/${s.id}`} fw={600} size="sm">
                      {s.domain}
                    </Anchor>
                    <Text size="xs" c="dimmed">
                      {s.server} · {s.status}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Now s={s} />
                  </Table.Td>
                  <Table.Td>
                    <UptimeStrip daily={s.daily} dates={data.dates} />
                    <Text size="xs" c="dimmed" mt={2}>
                      {s.uptime_pct == null ? "no checks yet" : `${s.uptime_pct}% · ${s.checks} checks`}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{s.avg_response_ms == null ? "—" : `${s.avg_response_ms} ms`}</Text>
                    {s.response_ms != null && (
                      <Text size="xs" c="dimmed">
                        last {s.response_ms} ms
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>
                    {s.ssl_days_left == null ? (
                      <Text size="sm" c="dimmed">
                        —
                      </Text>
                    ) : (
                      <Badge variant="light" radius="sm" color={daysColor(s.ssl_days_left)}>
                        {s.ssl_days_left} days
                      </Badge>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <Tooltip label={s.checked_at ? fmtDate(s.checked_at) : "never"}>
                      <Text size="sm" c="dimmed">
                        {ago(s.checked_at)}
                      </Text>
                    </Tooltip>
                  </Table.Td>
                  <Table.Td>
                    <Tooltip label="Check now">
                      <ActionIcon
                        variant="subtle"
                        onClick={() => checkNow.mutate(s.id)}
                        loading={checkNow.isPending && checkNow.variables === s.id}
                        aria-label={`Check ${s.domain} now`}
                      >
                        <IconRefresh size={16} />
                      </ActionIcon>
                    </Tooltip>
                  </Table.Td>
                </Table.Tr>
              ))}
              {rows.length === 0 && (
                <Table.Tr>
                  <Table.Td colSpan={7}>
                    <Text size="sm" c="dimmed" ta="center" py="md">
                      {data.sites.length ? "No sites match these filters" : "No placed sites yet: monitoring starts once a site is on a server"}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      {rows.length > PAGE && <Pager count={rows.length} page={page} onChange={setPage} size={PAGE} />}

      <Card withBorder padding="md">
        <Group justify="space-between" mb="xs">
          <Group gap={8}>
            <IconCalendarDue size={18} />
            <Text fw={600}>Expiring in the next 90 days</Text>
          </Group>
          <CsvButton name="expiring" columns={EXPIRING_CSV} rows={data.expiring} />
        </Group>
        {data.expiring.length === 0 ? (
          <Text size="sm" c="dimmed">
            Nothing expires in the next 90 days.
          </Text>
        ) : (
          <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }} spacing="xs">
            {data.expiring.map((e) => (
              <Group key={`${e.kind}-${e.name}`} justify="space-between" wrap="nowrap" p={8} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 8 }}>
                <div style={{ minWidth: 0 }}>
                  {e.site_id ? (
                    <Anchor component={Link} to={`/sites/${e.site_id}`} size="sm" fw={500} truncate>
                      {e.name}
                    </Anchor>
                  ) : (
                    <Text size="sm" fw={500} truncate>
                      {e.name}
                    </Text>
                  )}
                  <Text size="xs" c="dimmed">
                    {e.kind === "domain" ? `domain · ${e.date}${e.auto_renew ? " · auto-renew" : ""}` : "certificate (should renew on its own)"}
                  </Text>
                </div>
                <Badge variant="light" radius="sm" color={daysColor(e.days_left)}>
                  {e.days_left} d
                </Badge>
              </Group>
            ))}
          </SimpleGrid>
        )}
      </Card>
    </Stack>
  );
}
