import { Alert, Anchor, Badge, Box, Button, Card, CloseButton, Grid, Group, SegmentedControl, SimpleGrid, Stack, Table, Text, ThemeIcon, Title, Tooltip } from "@mantine/core";
import { IconBell, IconSpider, IconBolt, IconCalendarDue, IconCircleCheck, IconEye, IconShieldCheck, IconShieldExclamation, IconWorldOff } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";

import { api, post, qs, type Dashboard, type Me, type TrafficMover } from "../api";
import { TrafficChart } from "./traffic/parts";
import { BrandMark, CountUp, Orbits, Stars } from "../components/Brand";
import { ChartCard, Delta, HBars, LineChart, Meter, Sparkline, VIZ_CSS } from "../components/charts";
import { Loading, StatusBadge, fmtDate, labelOf, useMeta } from "../components/common";
import { useCurrentProject } from "../components/project";

function Tile({ label, value, children, to }: { label: string; value: ReactNode; children?: ReactNode; to?: string }) {
  const body = (
    <Card withBorder padding="md" h="100%" className="pb-lift">
      <Text size="sm" c="dimmed">
        {label}
      </Text>
      <Text fz={26} fw={600} lh={1.25}>
        {typeof value === "string" || typeof value === "number" ? <CountUp value={value} /> : value}
      </Text>
      {children}
    </Card>
  );
  return to ? (
    <Anchor component={Link} to={to} underline="never" c="inherit">
      {body}
    </Anchor>
  ) : (
    body
  );
}

type Issue = { key: string; node: ReactNode; onDismiss?: () => void };
type IssueKind = { key: string; title: string; color: string; icon: ReactNode; total: number; to: string; items: Issue[]; onDismissAll?: () => void };

/** One group of problems of a kind: its count, the first few, and the page that lists them all. */
function IssueGroup({ g }: { g: IssueKind }) {
  const shown = g.items.slice(0, 4);
  return (
    <Card withBorder padding="sm" h="100%" style={{ borderLeft: `3px solid var(--mantine-color-${g.color}-6)` }}>
      <Group justify="space-between" wrap="nowrap" mb={6}>
        <Group gap={8} wrap="nowrap">
          <ThemeIcon variant="light" color={g.color} size="md" radius="md">
            {g.icon}
          </ThemeIcon>
          <Text fw={600} size="sm">
            {g.title}
          </Text>
        </Group>
        <Badge color={g.color} variant="light" style={{ fontVariantNumeric: "tabular-nums" }}>
          {g.total}
        </Badge>
      </Group>
      <Stack gap={4}>
        {shown.map((i) => (
          <Group key={i.key} gap={4} wrap="nowrap" align="flex-start">
            <Text size="sm" style={{ wordBreak: "break-word", flex: 1 }} lineClamp={2}>
              {i.node}
            </Text>
            {i.onDismiss && (
              <Tooltip label="Dismiss: dealt with, off the Dashboard" withArrow>
                <CloseButton size="sm" aria-label="Dismiss" onClick={i.onDismiss} />
              </Tooltip>
            )}
          </Group>
        ))}
      </Stack>
      <Group justify="space-between" mt={6}>
        {g.total > shown.length ? (
          <Anchor component={Link} to={g.to} size="xs">
            See all {g.total} →
          </Anchor>
        ) : (
          <span />
        )}
        {g.onDismissAll && g.items.length > 1 && (
          <Button variant="subtle" color="gray" size="compact-xs" onClick={g.onDismissAll}>
            Dismiss all
          </Button>
        )}
      </Group>
    </Card>
  );
}

function Attention({ a }: { a: Dashboard["attention"] }) {
  const client = useQueryClient();
  // dismissed ones go at once; the Dashboard is asked again when the server has them
  const [gone, setGone] = useState<number[]>([]);
  const dismiss = useMutation({
    mutationFn: (ids: number[]) => Promise.all(ids.map((id) => post(`/jobs/${id}/dismiss/`))),
    onMutate: (ids) => setGone((g) => [...g, ...ids]),
    onError: (_e, ids) => setGone((g) => g.filter((id) => !ids.includes(id))),
    onSettled: () => client.invalidateQueries({ queryKey: ["dashboard"] }),
  });
  const failed = a.failed_jobs.filter((j) => !gone.includes(j.id));
  // the same for "Googlebot stopped visiting": hidden until Googlebot is back and goes again
  const [goneSites, setGoneSites] = useState<number[]>([]);
  const dismissGooglebot = useMutation({
    mutationFn: (sites: number[]) => post("/traffic/googlebot-gone/dismiss/", { sites }),
    onMutate: (ids) => setGoneSites((g) => [...g, ...ids]),
    onError: (_e, ids) => setGoneSites((g) => g.filter((id) => !ids.includes(id))),
    onSettled: () => client.invalidateQueries({ queryKey: ["dashboard"] }),
  });
  const googlebot = a.googlebot_gone.filter((s) => !goneSites.includes(s.id));
  const link = (to: string, text: ReactNode) => (
    <Anchor component={Link} to={to} fw={600}>
      {text}
    </Anchor>
  );
  // the order is how urgent each kind is: what visitors see broken first, what can wait last
  const groups: IssueKind[] = [
    {
      key: "down", title: "Sites down", color: "red", icon: <IconWorldOff size={16} />, total: a.sites_down_total,
      to: "/monitoring?state=down",
      items: a.sites_down.map((s) => ({ key: `down-${s.id}`, node: <>{link(`/sites/${s.id}`, s.domain)}{s.problems.length ? ` · ${s.problems[0]}` : ""}</> })),
    },
    {
      key: "alerts", title: "Open alerts", color: "orange", icon: <IconBell size={16} />, total: a.alerts.length, to: "/monitoring",
      items: a.alerts.map((x, i) => ({ key: `alert-${i}`, node: x.message })),
    },
    {
      key: "jobs", title: "Failed jobs", color: "red", icon: <IconBolt size={16} />, total: failed.length, to: "/jobs?status=failed",
      items: failed.map((j) => ({
        key: `job-${j.id}`,
        node: <>{link(`/jobs/${j.id}`, `${j.job_type.replace(/_/g, " ")} #${j.id}`)} · {j.object}{j.error ? `: ${j.error}` : ""}</>,
        onDismiss: () => dismiss.mutate([j.id]),
      })),
      onDismissAll: () => dismiss.mutate(failed.map((j) => j.id)),
    },
    {
      key: "servers", title: "Server audits failing", color: "orange", icon: <IconShieldExclamation size={16} />, total: a.servers_insecure.length, to: "/servers",
      items: a.servers_insecure.map((s) => ({ key: `sec-${s.name}`, node: <>{link("/servers", s.name)} · {s.failing.join(", ")}</> })),
    },
    {
      key: "expiring", title: "Domains expiring", color: "yellow", icon: <IconCalendarDue size={16} />, total: a.domains_expiring.length, to: "/sites?expiring_days=30",
      items: a.domains_expiring.map((d) => ({
        key: `exp-${d.name}`,
        node: <>{link(d.site_id ? `/sites/${d.site_id}` : "/sites?expiring_days=30", d.name)} · {d.days_left < 0 ? `expired ${-d.days_left} days ago` : `in ${d.days_left} days`}</>,
      })),
    },
    {
      key: "googlebot", title: "Googlebot stopped visiting", color: "red", icon: <IconSpider size={16} />, total: googlebot.length, to: "/traffic?sort=googlebot_last",
      items: googlebot.map((s) => ({
        key: `gb-${s.id}`,
        node: link(`/sites/${s.id}?tab=traffic`, s.domain),
        onDismiss: () => dismissGooglebot.mutate([s.id]),
      })),
      onDismissAll: () => dismissGooglebot.mutate(googlebot.map((s) => s.id)),
    },
    {
      key: "reviews", title: "Restores to review", color: "blue", icon: <IconEye size={16} />, total: a.reviews.length, to: "/sites?kind=wayback",
      items: a.reviews.map((r) => ({ key: `rev-${r.site_id}`, node: link(`/sites/${r.site_id}?tab=wayback`, r.domain) })),
    },
  ].filter((g) => g.total > 0); // prettier-ignore
  if (!groups.length)
    return (
      <Alert color="teal" variant="light" icon={<IconCircleCheck size={18} />} title="Nothing needs you right now">
        No sites down, open alerts, failed jobs, failing audits, expiring domains, sites Googlebot left or restores to review.
      </Alert>
    );
  return (
    <SimpleGrid cols={{ base: 1, sm: 2, lg: Math.min(groups.length, 3) }} spacing="sm">
      {groups.map((g) => (
        <IssueGroup key={g.key} g={g} />
      ))}
    </SimpleGrid>
  );
}

function MoverRow({ m }: { m: TrafficMover }) {
  const pct = m.change === null ? "new" : `${m.change > 0 ? "+" : ""}${Math.round(m.change * 100)}%`;
  const gb = m.googlebot - m.googlebot_before;
  return (
    <Group justify="space-between" wrap="nowrap" gap="xs">
      <Anchor component={Link} to={`/sites/${m.id}?tab=traffic`} size="sm" fw={500} truncate style={{ minWidth: 0 }}>
        {m.domain}
      </Anchor>
      <Group gap={6} wrap="nowrap">
        <Text size="xs" c="dimmed" style={{ fontVariantNumeric: "tabular-nums" }}>
          {m.views_before} → {m.views}
        </Text>
        <Badge size="sm" variant="light" color={m.change !== null && m.change < 0 ? "red" : "teal"} style={{ fontVariantNumeric: "tabular-nums" }}>
          {pct}
        </Badge>
        {gb !== 0 && (
          <Tooltip label={`Verified Googlebot: ${m.googlebot_before} → ${m.googlebot}`} withArrow>
            <Text size="xs" c={gb < 0 ? "red" : "teal"}>
              G{gb > 0 ? "+" : ""}
              {gb}
            </Text>
          </Tooltip>
        )}
      </Group>
    </Group>
  );
}

/** The week's biggest falls and rises in page views: where to look before an alert says so. */
function Movers({ movers }: { movers: Dashboard["movers"] }) {
  const empty = !movers.falling.length && !movers.rising.length;
  return (
    <Card withBorder h="100%">
      <Group justify="space-between" mb={4}>
        <Text fw={600}>Biggest moves</Text>
        <Anchor component={Link} to="/traffic" size="sm">
          Traffic
        </Anchor>
      </Group>
      <Text size="xs" c="dimmed" mb="sm">
        Page views, last week against the one before
      </Text>
      {empty ? (
        <Text size="sm" c="dimmed">
          No site moved 30 % or more (sites with 30+ views a week)
        </Text>
      ) : (
        <Stack gap="sm">
          {movers.falling.length > 0 && (
            <Stack gap={4}>
              <Text size="xs" fw={600} c="red">
                FALLING
              </Text>
              {movers.falling.map((m) => (
                <MoverRow key={m.id} m={m} />
              ))}
            </Stack>
          )}
          {movers.rising.length > 0 && (
            <Stack gap={4}>
              <Text size="xs" fw={600} c="teal">
                RISING
              </Text>
              {movers.rising.map((m) => (
                <MoverRow key={m.id} m={m} />
              ))}
            </Stack>
          )}
        </Stack>
      )}
    </Card>
  );
}

export default function DashboardPage() {
  const meta = useMeta();
  const navigate = useNavigate();
  const me = useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/auth/me/"), staleTime: 60_000 });
  const [days, setDays] = useState("30");
  const project = useCurrentProject().id;
  const { data, isLoading, isFetching } = useQuery({
    queryKey: ["dashboard", days, project],
    queryFn: () => api<Dashboard>(`/dashboard/${qs({ days, project })}`),
    refetchInterval: 30_000,
    placeholderData: keepPreviousData,
  });
  if (isLoading || !data) return <Loading />;
  const k = data.kpis;
  const daily = data.daily;
  const { sites: used, capacity, servers: serverCount } = data.server_totals;
  const a = data.attention;
  const attentionCount =
    a.sites_down_total + a.alerts.length + a.servers_insecure.length + a.failed_jobs.length + a.reviews.length + a.domains_expiring.length + a.googlebot_gone.length;
  const hour = new Date().getHours();
  const greeting = hour < 5 ? "Good night" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const rise = (i: number) => ({ className: "pb-rise", style: { animationDelay: `${i * 0.07}s` } });

  return (
    <Stack style={{ opacity: isFetching ? 0.7 : 1, transition: "opacity .2s" }}>
      <style>{VIZ_CSS}</style>
      <Box className="pb-space pb-on-dark pb-rise" p={{ base: "md", sm: "xl" }} style={{ borderRadius: 16 }}>
        <Stars count={40} />
        <Orbits />
        <Group justify="space-between" align="center" wrap="wrap" gap="lg">
          <Group gap="lg" wrap="nowrap">
            <BrandMark size={112} />
            <div>
              <Text size="sm" c="#a9b3ae">
                {greeting}
                {me.data?.username ? `, ${me.data.username}` : ""}
              </Text>
              <Title order={2} c="#eef2f0">
                Dashboard
              </Title>
              <Group gap={8} mt={6} wrap="nowrap">
                <span className="pb-live-dot" style={attentionCount ? { background: "#fab219" } : undefined} />
                <Text size="sm" c="#cfe9dc">
                  {attentionCount ? (
                    <Anchor href="#attention" c="#fab219" fw={600} underline="hover">
                      {attentionCount} {attentionCount === 1 ? "thing needs" : "things need"} your attention
                    </Anchor>
                  ) : (
                    "All systems normal"
                  )}{" "}
                  · <CountUp value={k.sites_live} /> live ·{" "}
                  {k.uptime.uptime_pct === null ? (
                    "no checks yet"
                  ) : (
                    <>
                      uptime <CountUp value={`${k.uptime.uptime_pct}%`} />
                    </>
                  )}
                </Text>
              </Group>
            </div>
          </Group>
          <SegmentedControl
            value={days}
            onChange={setDays}
            data={[
              { value: "7", label: "7 days" },
              { value: "30", label: "30 days" },
              { value: "90", label: "90 days" },
            ]}
            styles={{ root: { background: "rgba(255,255,255,.06)" }, indicator: { background: "rgba(255,255,255,.2)" }, label: { color: "#cfe9dc" } }}
          />
        </Group>
      </Box>

      <div id="attention" {...rise(1)} style={{ ...rise(1).style, scrollMarginTop: 80 }}>
        <Attention a={data.attention} />
      </div>

      <Grid {...rise(2)}>
        <Grid.Col span={{ base: 12, md: 4 }}>
          <Card withBorder padding="lg" h="100%" className="pb-lift">
            <Text size="sm" c="dimmed">
              Sites live
            </Text>
            <Group justify="space-between" align="flex-end" wrap="nowrap">
              <Anchor component={Link} to="/sites?status=live" underline="never" c="inherit">
                <Text fz={56} fw={600} lh={1.1}>
                  <CountUp value={k.sites_live} />
                </Text>
              </Anchor>
              <Sparkline values={daily.map((d) => d.sites_live)} width={140} height={44} />
            </Group>
            <Text size="sm" c="dimmed">
              of {k.sites_total} sites · {k.went_live} went live in the last {data.days} days
            </Text>
            <Delta now={k.went_live} before={k.went_live_before} />
          </Card>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 8 }}>
          <SimpleGrid cols={{ base: 2, sm: 3 }} h="100%">
            <Tile label="Visitors a day" value={k.traffic.visitors_per_day} to="/traffic">
              <Text size="xs" c="dimmed">
                estimated people, averaged
              </Text>
              <Delta now={k.traffic.visitors_per_day} before={k.traffic.visitors_per_day_before} />
            </Tile>
            <Tile label="Googlebot ✓" value={k.traffic.googlebot} to="/traffic?sort=googlebot_last">
              <Text size="xs" c="dimmed">
                verified visits in {data.days} days
              </Text>
              <Delta now={k.traffic.googlebot} before={k.traffic.googlebot_before} />
            </Tile>
            <Tile label="Pages in Google" value={k.index.pages} to="/indexing">
              <Text size="xs" c="dimmed">
                {k.index.sites_checked ? `${k.index.sites_in_google} of ${k.index.sites_checked} checked sites in the index` : "no index check yet"}
              </Text>
            </Tile>
            <Tile label="Uptime" value={k.uptime.uptime_pct === null ? "—" : `${k.uptime.uptime_pct}%`} to="/monitoring">
              <Text size="xs" c="dimmed">
                {k.uptime.avg_response_ms === null ? `${k.uptime.checks} checks` : `answers in ${k.uptime.avg_response_ms} ms on average`}
              </Text>
              <Delta now={k.uptime.uptime_pct} before={k.uptime_before.uptime_pct} unit=" pp" digits={2} />
            </Tile>
            <Tile label="Job success" value={k.jobs.success_pct === null ? "—" : `${k.jobs.success_pct}%`} to="/jobs?status=failed">
              <Text size="xs" c="dimmed">
                {k.jobs.failed} failed · {k.jobs_active} running{k.jobs_waiting ? ` · ${k.jobs_waiting} waiting` : ""}
              </Text>
              <Delta now={k.jobs.success_pct} before={k.jobs_before.success_pct} unit=" pp" digits={1} />
            </Tile>
            <Tile label="Page views" value={k.traffic.pageviews} to="/traffic">
              <Text size="xs" c="dimmed">
                by estimated people in {data.days} days
              </Text>
              <Delta now={k.traffic.pageviews} before={k.traffic.pageviews_before} />
            </Tile>
          </SimpleGrid>
        </Grid.Col>
      </Grid>

      <Grid {...rise(3)}>
        <Grid.Col span={{ base: 12, lg: 8 }}>
          <TrafficChart series={data.traffic_daily} />
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 4 }}>
          <Movers movers={data.movers} />
        </Grid.Col>
      </Grid>

      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }} {...rise(4)}>
        <ChartCard
          h="100%"
          title="Uptime"
          subtitle="Health checks that passed, per day"
          table={{ columns: ["Day", "Uptime %", "Avg ms"], rows: daily.map((d) => [d.date, d.uptime_pct ?? "—", d.avg_response_ms ?? "—"]) }}
        >
          <LineChart
            label="Uptime per day"
            points={daily.map((d) => ({ date: d.date, value: d.uptime_pct }))}
            format={(v) => `${+v.toFixed(1)}%`}
            domain={[Math.min(90, ...daily.flatMap((d) => (d.uptime_pct === null ? [] : [Math.floor(d.uptime_pct)]))), 100]}
            height={150}
          />
        </ChartCard>
        <ChartCard
          h="100%"
          title="Sites by status"
          table={{ columns: ["Status", "Sites"], rows: Object.entries(data.sites_by_status).map(([s, n]) => [labelOf(meta.data?.site_statuses, s), n]) }}
        >
          <HBars
            items={Object.entries(data.sites_by_status)
              .sort((a, b) => b[1] - a[1])
              .map(([s, n]) => ({ key: s, value: n, label: <StatusBadge value={s} label={labelOf(meta.data?.site_statuses, s)} /> }))}
            onPick={(s) => navigate(`/sites?status=${s}`)}
          />
        </ChartCard>
        <ChartCard
          h="100%"
          title="Domains by status"
          table={{ columns: ["Status", "Domains"], rows: Object.entries(data.domains_by_status).map(([s, n]) => [labelOf(meta.data?.domain_statuses, s), n]) }}
        >
          <HBars
            items={Object.entries(data.domains_by_status)
              .sort((a, b) => b[1] - a[1])
              .map(([s, n]) => ({ key: s, value: n, label: <StatusBadge value={s} label={labelOf(meta.data?.domain_statuses, s)} /> }))}
            onPick={(s) => navigate(`/sites?domain_status=${s}`)}
          />
        </ChartCard>
        <Card withBorder h="100%">
          <Group justify="space-between" mb="xs">
            <Text fw={600}>Recent jobs</Text>
            <Anchor component={Link} to="/jobs" size="sm">
              All jobs
            </Anchor>
          </Group>
          <Stack gap={6}>
            {data.recent_jobs.map((j) => (
              <Group key={j.id} justify="space-between" wrap="nowrap" gap="xs">
                <div style={{ minWidth: 0 }}>
                  <Anchor component={Link} to={`/jobs/${j.id}`} size="sm">
                    {j.job_type.replace(/_/g, " ")} #{j.id}
                  </Anchor>
                  <Text size="xs" c="dimmed" truncate>
                    {j.object} · {fmtDate(j.created_at)}
                  </Text>
                </div>
                <StatusBadge value={j.status} />
              </Group>
            ))}
          </Stack>
        </Card>
      </SimpleGrid>

      <Grid {...rise(5)}>
        {data.is_admin && (
          <Grid.Col span={12}>
            <Card withBorder>
              <Group justify="space-between" mb={4}>
                <Text fw={600}>{serverCount > data.servers.length ? "Busiest servers" : "Servers"}</Text>
                <Anchor component={Link} to="/servers" size="sm">
                  {serverCount > data.servers.length ? `All ${serverCount} servers` : "Servers"}
                </Anchor>
              </Group>
              <Group gap="lg" mb="sm" align="flex-end">
                <Box w={200}>
                  <Text size="xs" c="dimmed">
                    Capacity: {used} / {capacity} sites
                  </Text>
                  <Meter value={used} max={capacity} />
                </Box>
                <div>
                  <Text size="xs" c="dimmed">
                    Servers / month
                  </Text>
                  <Text fw={600}>${data.monthly_cost}</Text>
                </div>
                {data.spend.length > 0 && (
                  <Text size="xs" c="dimmed">
                    {data.spend.map((x) => `${x.bucket} $${Number(x.spent).toFixed(2)}${x.limit ? ` of $${Number(x.limit).toFixed(2)}` : ""}`).join(" · ")}
                  </Text>
                )}
              </Group>
              {data.servers.length === 0 ? (
                <Text size="sm" c="dimmed">
                  No servers yet
                </Text>
              ) : (
                <Table.ScrollContainer minWidth={480}>
                  <Table verticalSpacing={6} fz="sm">
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Server</Table.Th>
                        <Table.Th>Load</Table.Th>
                        <Table.Th>Audit</Table.Th>
                        <Table.Th ta="right">$/month</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {data.servers.map((s) => (
                        <Table.Tr key={s.id}>
                          <Table.Td>
                            <Text size="sm" fw={500}>
                              {s.name}
                            </Text>
                            <Text size="xs" c="dimmed">
                              {s.provider}
                              {s.tunnel ? " · tunnel" : ""} · {s.status}
                            </Text>
                          </Table.Td>
                          <Table.Td w={180}>
                            <Meter value={s.sites} max={s.capacity} />
                            <Text size="xs" c="dimmed">
                              {s.sites} / {s.capacity} sites
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            {s.security_ok === null || s.security_ok === undefined ? (
                              <Badge variant="light" color="gray">
                                not checked
                              </Badge>
                            ) : s.security_ok ? (
                              <Badge variant="light" color="teal" leftSection={<IconShieldCheck size={12} />}>
                                passing
                              </Badge>
                            ) : (
                              <Badge variant="light" color="red" leftSection={<IconShieldExclamation size={12} />}>
                                failing
                              </Badge>
                            )}
                          </Table.Td>
                          <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
                            {s.monthly_cost}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Table.ScrollContainer>
              )}
            </Card>
          </Grid.Col>
        )}
      </Grid>
    </Stack>
  );
}
