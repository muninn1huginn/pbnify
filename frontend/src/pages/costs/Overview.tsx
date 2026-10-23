import { ActionIcon, Alert, Anchor, Badge, Button, Card, Group, List, Modal, NumberInput, SimpleGrid, Stack, Table, Text, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconCalendarDollar, IconCoin, IconPencil, IconReceipt, IconRefresh, IconServer, IconSparkles, IconTrendingUp, IconUsersGroup } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { put } from "../../api";
import { ChartCard, LegendKey, Meter, StackedColumns } from "../../components/charts";
import { ago, fmtDate } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";
import { CsvButton } from "../../components/Export";
import { notifyOk } from "../../components/notify";
import { BUCKET_LABEL, monthLabel, plural, usd, type Budget, type Overview } from "./shared";

// Fixed order and colours per bucket, so a bucket keeps its colour from month to month.
const BUCKET_COLORS: Record<string, string> = { domains: "var(--viz-accent)", servers: "#7a5af5", claude: "#e8590c", dataforseo: "#0b7285", other: "var(--viz-muted)" };
const bucketLabel = (b: string) => BUCKET_LABEL[b] ?? b;
const colorOf = (b: string, i: number) => BUCKET_COLORS[b] ?? ["#2f9e44", "#c2255c", "#5c940d"][i % 3];
const FORECAST_SERIES = [
  { key: "servers", label: "Servers and proxies", color: "#7a5af5" },
  { key: "domains_auto", label: "Domains, auto-renew", color: "var(--viz-accent)" },
  { key: "domains_manual", label: "Domains, auto-renew off", color: "var(--viz-warning)" },
  { key: "api", label: "API at the last 30 days' pace", color: "#e8590c" },
];
const BUDGET_EFFECT: Record<string, string> = {
  domains: "a purchase that would cross it is refused",
  servers: "a new server that would cross it is not ordered",
  claude: "generation runs pause until the next month or a higher cap",
  dataforseo: "SEO research stops before the next paid call",
};

function Tile({ icon: Icon, title, value, children }: { icon: typeof IconCoin; title: string; value: string; children: React.ReactNode }) {
  return (
    <Card withBorder padding="md">
      <Group justify="space-between" mb={6} wrap="nowrap">
        <Group gap={8} wrap="nowrap">
          <Icon size={20} />
          <Text fw={600}>{title}</Text>
        </Group>
        <Text fz={24} fw={600} lh={1}>
          {value}
        </Text>
      </Group>
      <Stack gap={4}>{children}</Stack>
    </Card>
  );
}

function CardTitle({ icon: Icon, title, children }: { icon: typeof IconCoin; title: string; children?: React.ReactNode }) {
  return (
    <Group justify="space-between" p="md" pb="xs" gap="xs">
      <Group gap={8}>
        <Icon size={18} />
        <Text fw={600}>{title}</Text>
      </Group>
      {children}
    </Group>
  );
}

function BudgetModal({ budget, onClose }: { budget: Budget; onClose: () => void }) {
  const qc = useQueryClient();
  const [value, setValue] = useState<number | string>(budget.limit ?? "");
  const save = useMutation({
    mutationFn: (limit: number | string | null) => put<Budget>(`/costs/budgets/${budget.bucket}/`, { limit }),
    onSuccess: (b) => {
      notifyOk(b.limit ? `${bucketLabel(b.bucket)}: at most ${usd(b.limit)} a month` : `${bucketLabel(b.bucket)}: no cap`);
      qc.invalidateQueries({ queryKey: ["costs"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={`Monthly budget: ${bucketLabel(budget.bucket)}`}>
      <Stack>
        <Text size="sm" c="dimmed">
          At the cap {BUDGET_EFFECT[budget.bucket] ?? "paid calls are refused"}. Spent this month: {usd(budget.spent)}. Empty = no cap.
        </Text>
        <NumberInput label="Cap, USD per month" min={0} decimalScale={2} prefix="$" value={value} onChange={setValue} placeholder="No cap" data-autofocus />
        <Group justify="space-between">
          <Button variant="subtle" color="red" onClick={() => save.mutate(null)} disabled={!budget.limit} loading={save.isPending && save.variables === null}>
            Remove cap
          </Button>
          <Group gap="xs">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={() => save.mutate(value === "" ? null : value)} loading={save.isPending && save.variables !== null}>
              Save
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Claude and DataForSEO: paid per call, so shown by what they were spent on and on which sites. */
function ApiCard({ api }: { api: Overview["api"] }) {
  const total = Object.values(api.by_bucket).reduce((a, v) => a + Number(v), 0);
  return (
    <Card withBorder padding={0}>
      <CardTitle icon={IconSparkles} title="API and generation">
        <Anchor component={Link} to="/costs?tab=usage" size="sm">
          By site, by month
        </Anchor>
      </CardTitle>
      <SimpleGrid cols={{ base: 1, md: 3 }} p="md" pt={0}>
        <Stack gap={6}>
          {(["claude", "dataforseo"] as const).map((b) => (
            <Group key={b} justify="space-between" wrap="nowrap">
              <Group gap={6} wrap="nowrap">
                <span style={{ width: 10, height: 10, borderRadius: 2, background: BUCKET_COLORS[b] }} />
                <Text size="sm" fw={500}>
                  {bucketLabel(b)}
                </Text>
              </Group>
              <Text size="sm">
                {usd(api.by_bucket[b])}{" "}
                <Text span size="xs" c="dimmed">
                  · {usd(api.this_month[b])} this month
                </Text>
              </Text>
            </Group>
          ))}
          <Text size="xs" c="dimmed">
            {usd(total)} in the last {api.days} days
            {api.estimated ? ". Claude is computed from tokens and the price table, not from an invoice" : ""}
          </Text>
        </Stack>
        <div>
          <Text size="xs" c="dimmed" mb={4}>
            Spent on (30 days)
          </Text>
          <Table verticalSpacing={2} fz="sm" withRowBorders={false}>
            <Table.Tbody>
              {api.kinds.slice(0, 6).map((k) => (
                <Table.Tr key={`${k.bucket}-${k.kind}`}>
                  <Table.Td>
                    {k.kind.replace(/_/g, " ")}{" "}
                    <Text span size="xs" c="dimmed">
                      {bucketLabel(k.bucket)} · {k.calls}×
                    </Text>
                  </Table.Td>
                  <Table.Td ta="right">{usd(k.amount)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          {api.kinds.length === 0 && (
            <Text size="sm" c="dimmed">
              No API calls in {api.days} days
            </Text>
          )}
        </div>
        <div>
          <Text size="xs" c="dimmed" mb={4}>
            Costliest sites (30 days)
          </Text>
          <Table verticalSpacing={2} fz="sm" withRowBorders={false}>
            <Table.Tbody>
              {api.top_sites.slice(0, 6).map((r) => (
                <Table.Tr key={r.site_id ?? "none"}>
                  <Table.Td>
                    {r.site_id ? (
                      <Anchor component={Link} to={`/sites/${r.site_id}`} size="sm">
                        {r.label}
                      </Anchor>
                    ) : (
                      <Text span size="sm" c="dimmed">
                        {r.label}
                      </Text>
                    )}{" "}
                    <Text span size="xs" c="dimmed">
                      {r.project ?? ""}
                    </Text>
                  </Table.Td>
                  <Table.Td ta="right">{usd(r.total)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </div>
      </SimpleGrid>
    </Card>
  );
}

function SyncCard({ sync }: { sync: Overview["sync"] }) {
  const rows = [...sync.registrars.map((r) => ({ ...r, kind: "registrar" })), ...sync.hosting.map((h) => ({ ...h, kind: "hosting" }))];
  return (
    <Card withBorder padding="md">
      <Group gap={8} mb="xs">
        <IconRefresh size={18} />
        <Text fw={600}>Read from the providers</Text>
      </Group>
      <Stack gap={6}>
        {rows.map((r) => (
          <Group key={`${r.kind}-${r.id}`} justify="space-between" wrap="nowrap" align="start">
            <div style={{ minWidth: 0 }}>
              <Text size="sm" fw={500}>
                {r.name}{" "}
                <Text span size="xs" c="dimmed">
                  {r.kind}
                </Text>
              </Text>
              {r.error ? (
                <Text size="xs" c={r.unsupported ? "dimmed" : "red"}>
                  {r.unsupported ? "its API cannot list this yet: kept by hand" : r.error}
                </Text>
              ) : r.synced_at ? (
                <Text size="xs" c="dimmed">
                  {r.kind === "registrar" ? `${plural(r.updated ?? 0, "domain")} updated` : `billed this month ${usd(r.month_to_date)} · credit ${usd(r.credit)}`}
                  {r.not_in_platform?.length ? (
                    <Tooltip label={r.not_in_platform.join(", ")} multiline w={320}>
                      <Text span size="xs" c="orange.7">
                        {" "}
                        · {plural(r.not_in_platform.length, "domain")} in the account, not on the platform
                      </Text>
                    </Tooltip>
                  ) : null}
                  {r.missing_at_registrar?.length ? (
                    <Text span size="xs" c="red">
                      {" "}
                      · not found at the registrar: {r.missing_at_registrar.join(", ")}
                    </Text>
                  ) : null}
                </Text>
              ) : (
                <Text size="xs" c="dimmed">
                  not read yet
                </Text>
              )}
            </div>
            <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
              {r.synced_at ? ago(r.synced_at) : ""}
            </Text>
          </Group>
        ))}
        {rows.length === 0 && (
          <Text size="sm" c="dimmed">
            No registrar or hosting account with an API
          </Text>
        )}
        <Text size="xs" c="dimmed">
          Read-only, daily and with Sync: expiry, auto-renew and renewal prices of domains; charges and plan prices of servers.
        </Text>
      </Stack>
    </Card>
  );
}

function QualityCard({ q }: { q: Overview["quality"] }) {
  const items = [
    q.unpriced_servers.length > 0 && (
      <>
        {plural(q.unpriced_servers.length, "server")} without a price ({q.unpriced_servers.slice(0, 5).join(", ")}
        {q.unpriced_servers.length > 5 ? "…" : ""}):{" "}
        <Anchor component={Link} to="/costs?tab=servers&unpriced=1" size="sm">
          set them
        </Anchor>
      </>
    ),
    q.unpriced_proxies.length > 0 && (
      <>
        {q.unpriced_proxies.length} active {q.unpriced_proxies.length === 1 ? "proxy" : "proxies"} without a monthly cost ({q.unpriced_proxies.slice(0, 5).join(", ")}):{" "}
        <Anchor component={Link} to="/providers?kind=proxy" size="sm">
          set it
        </Anchor>
      </>
    ),
    q.unpriced_domains > 0 && (
      <>
        {plural(q.unpriced_domains, "registered domain")} without any price:{" "}
        <Anchor component={Link} to="/costs?tab=domains&unpriced=1" size="sm">
          see them
        </Anchor>
      </>
    ),
    q.estimated_domains > 0 && <>{plural(q.estimated_domains, "domain")} priced by the purchase price (est.): the registrar's API gives no renewal price</>,
    q.never_synced_domains > 0 && <>{plural(q.never_synced_domains, "domain")} never read from the registrar: run Sync</>,
    q.at_risk_domains.length > 0 && (
      <>
        <Text span c="red.7" fw={600}>
          {plural(q.at_risk_domains.length, "domain")} at risk
        </Text>{" "}
        ({q.at_risk_domains.slice(0, 3).join(", ")}
        {q.at_risk_domains.length > 3 ? "…" : ""}):{" "}
        <Anchor component={Link} to="/costs?tab=domains&health=critical" size="sm">
          see why
        </Anchor>
      </>
    ),
    q.unchecked_domains > 0 && <>{plural(q.unchecked_domains, "domain")} not checked with the registry yet: Domains → Check health</>,
  ].filter(Boolean);
  return (
    <Card withBorder padding="md">
      <Group gap={8} mb="xs">
        <IconAlertTriangle size={18} />
        <Text fw={600}>Data quality</Text>
      </Group>
      {items.length ? (
        <List size="sm" spacing={4}>
          {items.map((it, i) => (
            <List.Item key={i}>{it}</List.Item>
          ))}
        </List>
      ) : (
        <Text size="sm" c="dimmed">
          Every server and domain has a price, every domain was read from its registrar.
        </Text>
      )}
    </Card>
  );
}

type ProjectRow = Overview["projects"][number];
const PROJECT_COLUMNS: Column<ProjectRow>[] = [
  {
    key: "project",
    label: "Project",
    value: (p) => p.project,
    render: (p) =>
      p.project_id ? (
        <Anchor component={Link} to={`/costs?tab=servers&project=${p.project_id}`} size="sm">
          {p.project}
        </Anchor>
      ) : (
        <Text size="sm" c="dimmed">
          {p.project}
        </Text>
      ),
  },
  { key: "sites", label: "Sites", value: (p) => p.sites, align: "right" },
  { key: "servers", label: "Servers $/mo", value: (p) => p.servers_monthly, render: (p) => <Text size="sm">{usd(p.servers_monthly)}</Text>, align: "right" },
  { key: "domains", label: "Domains $/mo", value: (p) => p.domains_monthly, render: (p) => <Text size="sm">{usd(p.domains_monthly)}</Text>, align: "right" },
  { key: "api", label: "API, 30 d", value: (p) => p.api_30d, render: (p) => <Text size="sm">{usd(p.api_30d)}</Text>, align: "right" },
  { key: "monthly", label: "Total $/mo", value: (p) => p.monthly, render: (p) => <Text size="sm" fw={600}>{usd(p.monthly)}</Text>, align: "right" },
  { key: "per_site", label: "$/site", value: (p) => p.per_site, render: (p) => <Text size="sm">{usd(p.per_site)}</Text>, align: "right" },
  { key: "share", label: "Share", value: (p) => p.share_pct, render: (p) => <Text size="sm">{p.share_pct == null ? "—" : `${p.share_pct}%`}</Text>, align: "right", csv: "Share %" },
];

type Purchase = Overview["recent"][number];
const PURCHASE_COLUMNS: Column<Purchase>[] = [
  {
    key: "at",
    label: "When",
    value: (a) => a.at,
    render: (a) => (
      <Tooltip label={fmtDate(a.at)}>
        <Text size="sm" c="dimmed">
          {ago(a.at)}
        </Text>
      </Tooltip>
    ),
  },
  { key: "bucket", label: "Budget", value: (a) => bucketLabel(a.bucket) },
  { key: "kind", label: "What", value: (a) => a.kind },
  { key: "label", label: "For", value: (a) => a.label },
  {
    key: "amount",
    label: "Amount",
    value: (a) => a.amount,
    render: (a) => <Text size="sm">{usd(a.amount)} {a.currency !== "USD" ? a.currency : ""}</Text>,
    align: "right",
    extraCsv: [{ label: "Currency", value: (a) => a.currency }],
  },
];

export default function OverviewTab({ data }: { data: Overview }) {
  const [editing, setEditing] = useState<Budget | null>(null);
  const s = data.summary;
  const series = data.buckets.map((b, i) => ({ key: b, label: bucketLabel(b), color: colorOf(b, i) }));
  const yearSpend = data.history.reduce((a, m) => a + Object.values(m.values).reduce((x, y) => x + y, 0), 0);
  const forecastDays = data.forecast.map((f) => ({
    date: f.month,
    values: { servers: Number(f.servers), domains_auto: Number(f.domains_auto), domains_manual: Number(f.domains_manual), api: Number(f.api) },
  }));
  const thisMonth = Number(s.billed_month_to_date ?? 0) + Number(s.spent_month);

  return (
    <Stack>
      {data.lapsing.length > 0 && (
        <Alert color="red" variant="light" icon={<IconAlertTriangle size={18} />} title={`${plural(data.lapsing.length, "domain")} will lapse`}>
          <Text size="sm" mb={6}>
            They expire within 90 days with auto-renew off.{" "}
            <Anchor component={Link} to="/costs?tab=domains&lapsing=1" size="sm">
              Renew them or switch auto-renew on in Domains
            </Anchor>
          </Text>
          <Table verticalSpacing={2} fz="sm" withRowBorders={false}>
            <Table.Tbody>
              {data.lapsing.slice(0, 10).map((d) => (
                <Table.Tr key={d.id}>
                  <Table.Td fw={500}>{d.name}</Table.Td>
                  <Table.Td>{d.registrar ?? "—"}</Table.Td>
                  <Table.Td>{d.project ?? "—"}</Table.Td>
                  <Table.Td>
                    <Badge size="sm" variant="light" color={(d.days_left ?? 99) <= 7 ? "red" : (d.days_left ?? 99) <= 30 ? "orange" : "gray"}>
                      {d.expires_at} · {d.days_left} d
                    </Badge>
                  </Table.Td>
                  <Table.Td ta="right">{usd(d.renewal_price ?? d.purchase_price)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          {data.lapsing.length > 10 && (
            <Anchor component={Link} to="/costs?tab=domains&lapsing=1" size="sm">
              All {data.lapsing.length}
            </Anchor>
          )}
        </Alert>
      )}

      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
        <Tile icon={IconServer} title="A month" value={usd(s.total_monthly, 0)}>
          <Text size="sm">
            servers {usd(s.servers_monthly, 0)} + domains {usd(s.domains_monthly, 0)}
            {s.proxies ? ` + proxies ${usd(s.proxies_monthly, 0)}` : ""} + API {usd(s.api_30d, 0)}
          </Text>
          <Text size="xs" c="dimmed">
            recurring {usd(s.run_rate_monthly, 0)}; the API at its last {data.api.days} days
          </Text>
          <Text size="xs" c={Number(s.idle_monthly) > 0 ? "orange.7" : "dimmed"}>
            {Number(s.idle_monthly) > 0 ? `${usd(s.idle_monthly)} on ${plural(s.idle_servers, "server")} without sites` : "every server carries sites"}
          </Text>
        </Tile>
        <Tile icon={IconCalendarDollar} title="A year" value={usd(s.annual, 0)}>
          <Text size="sm">at this month's pace</Text>
          <Text size="xs" c="dimmed">
            next 12 months as renewals fall: {usd(s.next_12_months, 0)}
          </Text>
          {Number(s.at_risk_12_months) > 0 && (
            <Text size="xs" c="orange.7">
              {usd(s.at_risk_12_months, 0)} of it on domains with auto-renew off
            </Text>
          )}
        </Tile>
        <Tile icon={IconCoin} title="Per live site" value={usd(s.per_live_site)}>
          <Text size="sm">a month, everything included</Text>
          <Text size="xs" c="dimmed">
            {plural(s.live_sites, "live site")} · {plural(s.servers, "server")} · {plural(s.domains, "domain")}
          </Text>
        </Tile>
        <Tile icon={IconTrendingUp} title="This month" value={usd(thisMonth, 0)}>
          <Text size="sm">
            {s.billed_month_to_date != null ? `${usd(s.billed_month_to_date)} billed by hosting APIs + ` : ""}
            {usd(s.spent_month)} charged
          </Text>
          <Text size="xs" c="dimmed">
            {Object.entries(s.spent_month_by_bucket)
              .filter(([, v]) => Number(v) > 0)
              .map(([b, v]) => `${bucketLabel(b)} ${usd(v)}`)
              .join(" · ") || "nothing charged yet"}
          </Text>
        </Tile>
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        <ChartCard
          title="Next 12 months"
          subtitle={`${usd(s.next_12_months, 0)}: servers and proxies every month, each domain in the month it renews, the API at its current pace`}
          legend={FORECAST_SERIES.map((x) => (
            <LegendKey key={x.key} color={x.color} label={x.label} />
          ))}
          table={{
            columns: ["Month", ...FORECAST_SERIES.map((x) => x.label), "Total"],
            rows: data.forecast.map((f) => [monthLabel(f.month), f.servers, f.domains_auto, f.domains_manual, f.api, f.total]),
          }}
        >
          <StackedColumns days={forecastDays} series={FORECAST_SERIES} height={220} dateLabel={monthLabel} />
        </ChartCard>
        <ChartCard
          title="Spend by month"
          subtitle={`${usd(yearSpend, 0)} charged in 12 months: purchases, new servers, Claude and DataForSEO (not the recurring bills)`}
          legend={series.map((x) => (
            <LegendKey key={x.key} color={x.color} label={x.label} />
          ))}
          table={{
            columns: ["Month", ...series.map((x) => x.label)],
            rows: data.history.map((m) => [monthLabel(m.month), ...series.map((x) => (m.values[x.key] ?? 0).toFixed(2))]),
          }}
        >
          {series.length ? (
            <StackedColumns days={data.history.map((m) => ({ date: m.month, values: m.values }))} series={series} height={220} dateLabel={monthLabel} />
          ) : (
            <Text size="sm" c="dimmed" py="xl" ta="center">
              Nothing charged yet: purchases and API calls appear here as they are paid for.
            </Text>
          )}
        </ChartCard>
      </SimpleGrid>

      <ApiCard api={data.api} />

      <Card withBorder padding={0}>
        <CardTitle icon={IconUsersGroup} title="By project">
          <Text size="xs" c="dimmed">
            a server is split evenly between its sites; idle servers and proxies are shared; the API is what the project's sites used in 30 days
          </Text>
        </CardTitle>
        <div style={{ padding: "0 var(--mantine-spacing-md) var(--mantine-spacing-md)" }}>
          <DataTable
            rows={data.projects}
            columns={PROJECT_COLUMNS}
            rowKey={(p) => p.project}
            exportName="costs-by-project"
            minWidth={640}
            pageSize={20}
            empty="No servers or domains yet"
            footer={(rows) => ({
              project: "Total",
              sites: rows.reduce((a, p) => a + p.sites, 0),
              monthly: usd(rows.reduce((a, p) => a + Number(p.monthly), 0)),
            })}
          />
        </div>
      </Card>

      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        <Card withBorder padding={0}>
          <CardTitle icon={IconServer} title="Servers by provider">
            <CsvButton
              name="costs-by-provider"
              rows={data.providers}
              columns={[
                { label: "Provider", value: (p) => p.provider },
                { label: "Servers", value: (p) => p.servers },
                { label: "Idle servers", value: (p) => p.idle_servers },
                { label: "Sites", value: (p) => p.sites },
                { label: "Per month", value: (p) => p.monthly },
                { label: "Idle per month", value: (p) => p.idle_monthly },
              ]}
            />
          </CardTitle>
          <Table verticalSpacing="xs" horizontalSpacing="md">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Provider</Table.Th>
                <Table.Th>Servers</Table.Th>
                <Table.Th>Sites</Table.Th>
                <Table.Th ta="right">Per month</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.providers.map((p) => (
                <Table.Tr key={p.provider}>
                  <Table.Td>
                    <Anchor component={Link} to={`/costs?tab=servers&provider=${p.provider_id}`} size="sm">
                      {p.provider}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">
                      {p.servers}
                      {p.idle_servers ? (
                        <Text span size="xs" c="orange.7">
                          {" "}
                          · {p.idle_servers} idle ({usd(p.idle_monthly)})
                        </Text>
                      ) : null}
                    </Text>
                  </Table.Td>
                  <Table.Td>{p.sites}</Table.Td>
                  <Table.Td ta="right">{usd(p.monthly)}</Table.Td>
                </Table.Tr>
              ))}
              {data.providers.length === 0 && (
                <Table.Tr>
                  <Table.Td colSpan={4}>
                    <Text size="sm" c="dimmed" ta="center" py="sm">
                      No servers yet
                    </Text>
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Card>

        <Card withBorder padding={0}>
          <CardTitle icon={IconServer} title="Most expensive servers">
            <Anchor component={Link} to="/costs?tab=servers" size="sm">
              All servers
            </Anchor>
          </CardTitle>
          <Table verticalSpacing="xs" horizontalSpacing="md">
            <Table.Tbody>
              {data.top_servers.map((r) => (
                <Table.Tr key={r.id}>
                  <Table.Td>
                    <Text size="sm" fw={500}>
                      {r.name}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {r.provider} · {r.sites}/{r.capacity} sites{r.idle ? " · idle" : ""}
                    </Text>
                  </Table.Td>
                  <Table.Td ta="right">
                    <Text size="sm">{usd(r.monthly_cost)}</Text>
                    <Text size="xs" c="dimmed">
                      {r.cost_per_site ? `${usd(r.cost_per_site)}/site` : "—"}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              ))}
              {data.top_servers.length === 0 && (
                <Table.Tr>
                  <Table.Td>
                    <Text size="sm" c="dimmed" ta="center" py="sm">
                      No servers yet
                    </Text>
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Card>
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, lg: 3 }}>
        <Card withBorder padding="md">
          <Group gap={8} mb="sm">
            <IconCoin size={18} />
            <Text fw={600}>Monthly budgets</Text>
          </Group>
          <Stack gap="md">
            {data.budgets.map((b) => (
              <div key={b.bucket}>
                <Group justify="space-between" mb={4} wrap="nowrap">
                  <Text size="sm" fw={500}>
                    {bucketLabel(b.bucket)}
                  </Text>
                  <Group gap={4} wrap="nowrap">
                    <Text size="sm" c="dimmed">
                      {usd(b.spent)} {b.limit ? `of ${usd(b.limit)}` : "· no cap"}
                    </Text>
                    <Tooltip label="Set the cap">
                      <ActionIcon size="sm" variant="subtle" onClick={() => setEditing(b)} aria-label={`Budget for ${b.bucket}`}>
                        <IconPencil size={14} />
                      </ActionIcon>
                    </Tooltip>
                  </Group>
                </Group>
                {b.limit ? <Meter value={Number(b.spent)} max={Math.max(Number(b.limit), 0.01)} /> : null}
              </div>
            ))}
            <Text size="xs" c="dimmed">
              Domains and servers: a purchase that would cross the cap is refused. Claude: runs pause. DataForSEO: research stops before the next call.
            </Text>
          </Stack>
        </Card>
        <QualityCard q={data.quality} />
        <SyncCard sync={data.sync} />
      </SimpleGrid>

      <Card withBorder padding={0}>
        <CardTitle icon={IconReceipt} title="Recent purchases">
          <Anchor component={Link} to="/costs?tab=usage" size="sm">
            Every charge by site
          </Anchor>
        </CardTitle>
        <div style={{ padding: "0 var(--mantine-spacing-md) var(--mantine-spacing-md)" }}>
          <DataTable rows={data.recent} columns={PURCHASE_COLUMNS} rowKey={(a) => a.id} exportName="purchases" minWidth={640} pageSize={10} empty="No purchases yet" />
        </div>
      </Card>
      {editing && <BudgetModal budget={editing} onClose={() => setEditing(null)} />}
    </Stack>
  );
}
