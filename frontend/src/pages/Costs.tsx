import { ActionIcon, Alert, Anchor, Badge, Button, Card, Group, Modal, NumberInput, SimpleGrid, Stack, Table, Text, Title, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconCalendarDollar, IconCoin, IconPencil, IconReceipt, IconRefresh, IconServer, IconTrendingUp, IconWorldWww } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, put } from "../api";
import { ChartCard, LegendKey, Meter, StackedColumns, VIZ_CSS } from "../components/charts";
import { Loading, ago, fmtDate } from "../components/common";
import { notifyOk } from "../components/notify";

type Budget = { bucket: string; limit: string | null; spent: string };
type PriceSource = "registrar" | "purchase" | null;
type DomainRow = { name: string; expires_at: string | null; auto_renew: boolean; registrar: string; price_source: PriceSource; synced_at: string | null };
type SyncState = {
  id: number;
  name: string;
  api_type: string;
  synced_at?: string;
  ok?: boolean;
  error?: string;
  unsupported?: boolean;
  updated?: number;
  not_in_platform?: string[];
  missing_at_registrar?: string[];
};

/** Where a price comes from: the registrar's API, or the purchase price as an estimate. */
function SourceMark({ source }: { source: PriceSource }) {
  if (source !== "purchase") return null;
  return (
    <Tooltip label="Estimate: the purchase price. Sync reads the registrar's renewal price where its API has one.">
      <Text span size="xs" c="dimmed">
        {" "}
        est.
      </Text>
    </Tooltip>
  );
}

function SyncCard({ sync }: { sync: Costs["sync"] }) {
  const rows = [...sync.registrars.map((r) => ({ ...r, kind: "registrar" })), ...sync.hosting.map((h) => ({ ...h, kind: "hosting" }))];
  if (!rows.length) return null;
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
                  {r.kind === "registrar"
                    ? `${plural(r.updated ?? 0, "domain")} updated`
                    : `billed this month ${usd((r as { month_to_date?: string | null }).month_to_date)} · credit ${usd((r as { credit?: string | null }).credit)}`}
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
        <Text size="xs" c="dimmed">
          Read-only, daily and with Sync: expiry, auto-renew and renewal prices of domains; charges and plan prices of servers.
        </Text>
      </Stack>
    </Card>
  );
}
type Costs = {
  summary: {
    monthly: string;
    idle_monthly: string;
    per_site: string | null;
    live_sites: number;
    spent_month: string;
    forecast_month: string;
    domains_yearly: string;
    domains_registered: number;
    domains_unpriced: number;
    renewals_90d: string;
    renewals_90d_count: number;
    domains_manual_renewal: number;
    lapsing_90d: number;
    billed_month_to_date: string | null;
    purchases: number;
  };
  providers: { provider: string; provider_id: number; servers: number; sites: number; monthly: string; idle_servers: number; idle_monthly: string }[];
  history: { month: string; values: Record<string, number> }[];
  buckets: string[];
  budgets: Budget[];
  renewals: (DomainRow & { days_left: number; price: string | null; years: number | null })[];
  domains: (DomainRow & { yearly: string | null })[];
  sync: { registrars: SyncState[]; hosting: (SyncState & { month_to_date?: string | null; credit?: string | null })[] };
  recent: { id: number; at: string; kind: string; kind_label: string; object: string; amount: string; currency: string; bucket: string; actor: string }[];
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const usd = (v: string | number | null | undefined, digits = 2) =>
  v == null ? "—" : `$${Number(v).toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
const monthLabel = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: "short", year: "2-digit" });
// Fixed order and colours per bucket, so a bucket keeps its colour from month to month.
const BUCKET_COLORS: Record<string, string> = { domains: "var(--viz-accent)", servers: "#7a5af5", claude: "#e8590c", metrics: "#0b7285", other: "var(--viz-muted)" };
const colorOf = (b: string, i: number) => BUCKET_COLORS[b] ?? ["#2f9e44", "#c2255c", "#5c940d"][i % 3];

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

function BudgetModal({ budget, onClose }: { budget: Budget; onClose: () => void }) {
  const qc = useQueryClient();
  const [value, setValue] = useState<number | string>(budget.limit ?? "");
  const save = useMutation({
    mutationFn: (limit: number | string | null) => put<Budget>(`/costs/budgets/${budget.bucket}/`, { limit }),
    onSuccess: (b) => {
      notifyOk(b.limit ? `${b.bucket}: at most ${usd(b.limit)} a month` : `${b.bucket}: no cap`);
      qc.invalidateQueries({ queryKey: ["costs"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={`Monthly budget: ${budget.bucket}`}>
      <Stack>
        <Text size="sm" c="dimmed">
          A purchase that would take this month's {budget.bucket} spend over the cap is refused (spent so far: {usd(budget.spent)}). Empty = no cap.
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

export default function CostsPage() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["costs"], queryFn: () => api<Costs>("/costs/") });
  const [editing, setEditing] = useState<Budget | null>(null);
  const sync = useMutation({
    mutationFn: () => post<Costs>("/costs/sync/"),
    onSuccess: (c) => {
      qc.setQueryData(["costs"], c);
      const failed = [...c.sync.registrars, ...c.sync.hosting].filter((r) => r.error && !r.unsupported).length;
      notifyOk(failed ? `Synced, ${plural(failed, "provider")} with errors` : "Synced with the providers");
    },
  });
  if (isLoading || !data) return <Loading />;
  const s = data.summary;
  const series = data.buckets.map((b, i) => ({ key: b, label: b, color: colorOf(b, i) }));
  const yearSpend = data.history.reduce((a, m) => a + Object.values(m.values).reduce((x, y) => x + y, 0), 0);

  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={2}>Costs</Title>
          <Text size="sm" c="dimmed" mt={2}>
            What the network costs every month, what was bought, what renews soon, and the caps purchases cannot pass.
          </Text>
        </div>
        <Button variant="light" leftSection={<IconRefresh size={16} />} loading={sync.isPending} onClick={() => sync.mutate()}>
          Sync with providers
        </Button>
      </Group>

      {s.lapsing_90d > 0 && (
        <Alert color="red" variant="light" icon={<IconAlertTriangle size={18} />}>
          {plural(s.lapsing_90d, "domain")} expire within 90 days with auto-renew off at the registrar: renew them there, or they lapse.
        </Alert>
      )}

      <style>{VIZ_CSS}</style>
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
        <Tile icon={IconServer} title="Every month" value={usd(s.monthly, 0)}>
          <Text size="sm">servers, recurring</Text>
          <Text size="xs" c={Number(s.idle_monthly) > 0 ? "orange.7" : "dimmed"}>
            {Number(s.idle_monthly) > 0 ? `${usd(s.idle_monthly)} on servers without sites` : "every server carries sites"}
          </Text>
          {s.billed_month_to_date != null && (
            <Text size="xs" c="dimmed">
              {usd(s.billed_month_to_date)} billed so far this month (provider APIs)
            </Text>
          )}
        </Tile>
        <Tile icon={IconTrendingUp} title="This month" value={usd(s.forecast_month, 0)}>
          <Text size="sm">expected: servers + {usd(s.spent_month)} bought + renewals due</Text>
          <Text size="xs" c="dimmed">
            {plural(s.purchases, "purchase")} logged in all
          </Text>
        </Tile>
        <Tile icon={IconCalendarDollar} title="Renewals, 90 days" value={usd(s.renewals_90d, 0)}>
          <Text size="sm">
            {s.renewals_90d_count ? `${plural(s.renewals_90d_count, "domain")} renewing` : "no auto-renewals due"} · {usd(s.domains_yearly, 0)}/year for{" "}
            {plural(s.domains_registered, "domain")}
          </Text>
          {s.domains_unpriced > 0 && (
            <Text size="xs" c="dimmed">
              {plural(s.domains_unpriced, "owned domain")} without a recorded price
            </Text>
          )}
          {s.domains_manual_renewal > 0 && (
            <Text size="xs" c="orange.7">
              {plural(s.domains_manual_renewal, "domain")} with auto-renew off
            </Text>
          )}
        </Tile>
        <Tile icon={IconCoin} title="Per live site" value={usd(s.per_site)}>
          <Text size="sm">a month, servers only</Text>
          <Text size="xs" c="dimmed">
            {s.live_sites} live sites
          </Text>
        </Tile>
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        <ChartCard
          title="Spend by month"
          subtitle={`${usd(yearSpend, 0)} in 12 months: purchases, renewals and new servers (not the recurring server bills)`}
          legend={
            <Group gap="md">
              {series.map((x) => (
                <LegendKey key={x.key} color={x.color} label={x.label} />
              ))}
            </Group>
          }
          table={{
            columns: ["Month", ...series.map((x) => x.label)],
            rows: data.history.map((m) => [monthLabel(m.month), ...series.map((x) => (m.values[x.key] ?? 0).toFixed(2))]),
          }}
        >
          {series.length ? (
            <StackedColumns days={data.history.map((m) => ({ date: m.month, values: m.values }))} series={series} height={220} dateLabel={monthLabel} />
          ) : (
            <Text size="sm" c="dimmed" py="xl" ta="center">
              Nothing bought yet: purchases appear here once paid operations run.
            </Text>
          )}
        </ChartCard>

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
                    {b.bucket}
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
              Caps apply to real purchases (paid operations are off by default). A purchase that would cross a cap is refused.
            </Text>
          </Stack>
        </Card>
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        <Card withBorder padding={0}>
          <Group gap={8} p="md" pb="xs">
            <IconServer size={18} />
            <Text fw={600}>Servers by provider</Text>
          </Group>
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
                    <Anchor component={Link} to={`/servers?provider=${p.provider_id}`} size="sm">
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
          <Group gap={8} p="md" pb="xs">
            <IconWorldWww size={18} />
            <Text fw={600}>Domain renewals, next 90 days</Text>
          </Group>
          <Table verticalSpacing="xs" horizontalSpacing="md">
            <Table.Tbody>
              {data.renewals.map((r) => (
                <Table.Tr key={r.name}>
                  <Table.Td>
                    <Text size="sm" fw={500}>
                      {r.name}
                    </Text>
                    <Text size="xs" c={r.auto_renew ? "dimmed" : "red"}>
                      {r.registrar} · {r.expires_at}
                      {r.auto_renew ? " · auto-renew" : " · auto-renew off: will lapse"}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Badge variant="light" radius="sm" color={r.days_left <= 7 ? "red" : r.days_left <= 30 ? "orange" : "gray"}>
                      {r.days_left} d
                    </Badge>
                  </Table.Td>
                  <Table.Td ta="right">
                    {r.price ? (
                      <Text size="sm">
                        {usd(r.price)}
                        {r.years && r.years > 1 ? ` / ${r.years} yr` : ""}
                        <SourceMark source={r.price_source} />
                      </Text>
                    ) : (
                      <Text size="sm" c="dimmed">
                        no price
                      </Text>
                    )}
                  </Table.Td>
                </Table.Tr>
              ))}
              {data.renewals.length === 0 && (
                <Table.Tr>
                  <Table.Td>
                    <Text size="sm" c="dimmed" ta="center" py="sm">
                      Nothing renews in the next 90 days
                    </Text>
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Card>
      </SimpleGrid>

      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        <Card withBorder padding={0}>
          <Group gap={8} p="md" pb="xs">
            <IconWorldWww size={18} />
            <Text fw={600}>All domains</Text>
            <Text size="sm" c="dimmed">
              {usd(s.domains_yearly)}/year
            </Text>
          </Group>
          <Table.ScrollContainer minWidth={480} mah={360}>
            <Table verticalSpacing={6} horizontalSpacing="md" stickyHeader>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Domain</Table.Th>
                  <Table.Th>Expires</Table.Th>
                  <Table.Th>Auto-renew</Table.Th>
                  <Table.Th ta="right">Per year</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.domains.map((d) => (
                  <Table.Tr key={d.name}>
                    <Table.Td>
                      <Text size="sm">{d.name}</Text>
                      <Text size="xs" c="dimmed">
                        {d.registrar || "no registrar"}
                        {d.synced_at ? ` · read ${ago(d.synced_at)}` : ""}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{d.expires_at ?? "—"}</Text>
                    </Table.Td>
                    <Table.Td>
                      <Badge size="sm" variant="light" color={d.auto_renew ? "teal" : "red"}>
                        {d.auto_renew ? "on" : "off"}
                      </Badge>
                    </Table.Td>
                    <Table.Td ta="right">
                      <Text size="sm">
                        {usd(d.yearly)}
                        <SourceMark source={d.price_source} />
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
                {data.domains.length === 0 && (
                  <Table.Tr>
                    <Table.Td colSpan={4}>
                      <Text size="sm" c="dimmed" ta="center" py="sm">
                        No registered domains
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                )}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Card>
        <SyncCard sync={data.sync} />
      </SimpleGrid>

      <Card withBorder padding={0}>
        <Group gap={8} p="md" pb="xs">
          <IconReceipt size={18} />
          <Text fw={600}>Recent purchases</Text>
        </Group>
        <Table.ScrollContainer minWidth={640}>
          <Table highlightOnHover verticalSpacing="xs" horizontalSpacing="md">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>When</Table.Th>
                <Table.Th>What</Table.Th>
                <Table.Th>For</Table.Th>
                <Table.Th>Budget</Table.Th>
                <Table.Th>By</Table.Th>
                <Table.Th ta="right">Amount</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.recent.map((a) => (
                <Table.Tr key={a.id}>
                  <Table.Td>
                    <Tooltip label={fmtDate(a.at)}>
                      <Text size="sm" c="dimmed">
                        {ago(a.at)}
                      </Text>
                    </Tooltip>
                  </Table.Td>
                  <Table.Td>{a.kind_label}</Table.Td>
                  <Table.Td>{a.object || "—"}</Table.Td>
                  <Table.Td>{a.bucket || "—"}</Table.Td>
                  <Table.Td>{a.actor}</Table.Td>
                  <Table.Td ta="right">
                    {usd(a.amount)} {a.currency !== "USD" ? a.currency : ""}
                  </Table.Td>
                </Table.Tr>
              ))}
              {data.recent.length === 0 && (
                <Table.Tr>
                  <Table.Td colSpan={6}>
                    <Text size="sm" c="dimmed" ta="center" py="sm">
                      No purchases yet
                    </Text>
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      {editing && <BudgetModal budget={editing} onClose={() => setEditing(null)} />}
    </Stack>
  );
}
