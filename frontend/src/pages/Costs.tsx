import { ActionIcon, Anchor, Badge, Button, Card, Group, Modal, NumberInput, SimpleGrid, Stack, Table, Text, Title, Tooltip } from "@mantine/core";
import { IconCalendarDollar, IconCoin, IconPencil, IconReceipt, IconServer, IconTrendingUp, IconWorldWww } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, put } from "../api";
import { ChartCard, LegendKey, Meter, StackedColumns, VIZ_CSS } from "../components/charts";
import { Loading, ago, fmtDate } from "../components/common";
import { notifyOk } from "../components/notify";

type Budget = { bucket: string; limit: string | null; spent: string };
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
    purchases: number;
  };
  providers: { provider: string; provider_id: number; servers: number; sites: number; monthly: string; idle_servers: number; idle_monthly: string }[];
  history: { month: string; values: Record<string, number> }[];
  buckets: string[];
  budgets: Budget[];
  renewals: { name: string; expires_at: string; days_left: number; auto_renew: boolean; price: string | null; registrar: string }[];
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
  const { data, isLoading } = useQuery({ queryKey: ["costs"], queryFn: () => api<Costs>("/costs/") });
  const [editing, setEditing] = useState<Budget | null>(null);
  if (isLoading || !data) return <Loading />;
  const s = data.summary;
  const series = data.buckets.map((b, i) => ({ key: b, label: b, color: colorOf(b, i) }));
  const yearSpend = data.history.reduce((a, m) => a + Object.values(m.values).reduce((x, y) => x + y, 0), 0);

  return (
    <Stack>
      <div>
        <Title order={2}>Costs</Title>
        <Text size="sm" c="dimmed" mt={2}>
          What the network costs every month, what was bought, what renews soon, and the caps purchases cannot pass.
        </Text>
      </div>

      <style>{VIZ_CSS}</style>
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
        <Tile icon={IconServer} title="Every month" value={usd(s.monthly, 0)}>
          <Text size="sm">servers, recurring</Text>
          <Text size="xs" c={Number(s.idle_monthly) > 0 ? "orange.7" : "dimmed"}>
            {Number(s.idle_monthly) > 0 ? `${usd(s.idle_monthly)} on servers without sites` : "every server carries sites"}
          </Text>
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
                    <Text size="xs" c="dimmed">
                      {r.registrar} · {r.expires_at}
                      {r.auto_renew ? " · auto-renew" : " · will lapse"}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Badge variant="light" radius="sm" color={r.days_left <= 7 ? "red" : r.days_left <= 30 ? "orange" : "gray"}>
                      {r.days_left} d
                    </Badge>
                  </Table.Td>
                  <Table.Td ta="right">
                    {r.price ? (
                      usd(r.price)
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
