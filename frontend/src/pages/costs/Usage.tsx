import { Alert, Anchor, Button, Card, Group, MultiSelect, SimpleGrid, Table, Text, TextInput } from "@mantine/core";
import { IconSearch } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../../api";
import { Loading } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";
import { BUCKET_LABEL, BUCKETS, monthLabel, plural, usd, type Usage, type UsageRow } from "./shared";

/** What a card counts, where it is not plain: servers and domains are charged when ordered, bought or renewed. */
const CARD_NOTE: Partial<Record<string, string>> = { servers: "servers ordered", domains: "bought or renewed" };

/** One month of charges, or several together (apps/costs/usage.py): every site with what it cost per budget, and what the money went on. */
export default function UsageTab() {
  const [params, setParams] = useSearchParams();
  const month = params.get("month") ?? ""; // one month or several, comma separated (2026-09,2026-10)
  const q = params.get("q") ?? "";
  const set = (key: string, value: string | null) =>
    setParams(
      (p) => {
        if (value) p.set(key, value);
        else p.delete(key);
        return p;
      },
      { replace: true },
    );
  const { data, isLoading } = useQuery({
    queryKey: ["costs", "usage", month],
    queryFn: () => api<Usage>(`/costs/usage/${month ? `?month=${month}` : ""}`),
  });
  if (isLoading || !data) return <Loading />;

  const rows = data.rows.filter((r) => !q || `${r.site} ${r.project ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  const columns: Column<UsageRow>[] = [
    {
      key: "site",
      label: "Site",
      value: (r) => r.site,
      render: (r) =>
        r.site_id ? (
          <Anchor component={Link} to={`/sites/${r.site_id}`} size="sm" fw={500}>
            {r.site}
          </Anchor>
        ) : (
          <Text size="sm" c="dimmed">
            {r.site}
          </Text>
        ),
    },
    { key: "project", label: "Project", value: (r) => r.project ?? "" },
    ...BUCKETS.map(
      (b): Column<UsageRow> => ({
        key: b,
        label: BUCKET_LABEL[b],
        value: (r) => r[b],
        align: "right",
        render: (r) => (
          <Text size="sm" c={Number(r[b]) ? undefined : "dimmed"}>
            {Number(r[b]) ? usd(r[b]) : "—"}
          </Text>
        ),
      }),
    ),
    { key: "calls", label: "Charges", value: (r) => r.calls, align: "right" },
    { key: "total", label: "Total", value: (r) => r.total, align: "right", render: (r) => <Text size="sm" fw={600}>{usd(r.total)}</Text> },
  ];

  // an empty choice (the new month, as a rule): say so, and where the last charges are
  const lastBusy = data.months.find((m) => !data.selected.includes(m) && Number(data.month_totals[m] ?? 0) > 0);
  const chosenLabel = data.selected.length === 1 ? monthLabel(data.selected[0]) : `${data.selected.length} months`;
  return (
    <>
      {data.totals.calls === 0 && (
        <Alert variant="light" mb="md">
          <Group justify="space-between">
            <Text size="sm">
              Nothing charged in {chosenLabel}
              {data.selected.length === 1 && data.month === data.months[0] ? " yet" : ""}: no paid call (Claude, DataForSEO), no server ordered and no domain bought or renewed.
            </Text>
            {lastBusy && (
              <Button size="xs" variant="light" onClick={() => set("month", lastBusy.slice(0, 7))}>
                Show {monthLabel(lastBusy)} ({usd(data.month_totals[lastBusy])})
              </Button>
            )}
          </Group>
        </Alert>
      )}
      <SimpleGrid cols={{ base: 2, md: 5 }} mb={4}>
        {[...BUCKETS, "total" as const].map((b) => (
          <Card key={b} withBorder padding="sm">
            <Text size="xs" c="dimmed">
              {b === "total" ? "Total" : BUCKET_LABEL[b]}
            </Text>
            <Text fz={20} fw={600}>
              {usd(data.totals[b])}
            </Text>
            {CARD_NOTE[b] && (
              <Text size="xs" c="dimmed">
                {CARD_NOTE[b]}
              </Text>
            )}
          </Card>
        ))}
      </SimpleGrid>
      <Text size="xs" c="dimmed" mb="md">
        Charges as they happen. What servers and domains cost to keep, a month, is on{" "}
        <Anchor size="xs" onClick={() => setParams({ tab: "overview" })}>
          Overview
        </Anchor>{" "}
        and{" "}
        <Anchor size="xs" onClick={() => setParams({ tab: "servers" })}>
          Servers
        </Anchor>
        .
      </Text>
      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(r) => r.site_id ?? "none"}
        initialSort={{ key: "total", desc: true }}
        exportName={`usage-${data.selected.map((m) => m.slice(0, 7)).join("_")}`}
        minWidth={900}
        empty={data.rows.length ? "Nothing matches" : `Nothing was charged in ${chosenLabel}`}
        toolbar={
          <>
            <MultiSelect
              w={340}
              placeholder="Months"
              data={data.months.map((m) => ({ value: m.slice(0, 7), label: `${monthLabel(m)} · ${usd(data.month_totals[m] ?? 0)}` }))}
              value={data.selected.map((m) => m.slice(0, 7))}
              onChange={(v) => set("month", v.length ? [...v].sort().reverse().join(",") : null)}
              clearable
            />
            {data.months.length > 1 && data.selected.length < data.months.length && (
              <Button size="xs" variant="subtle" onClick={() => set("month", data.months.map((m) => m.slice(0, 7)).join(","))}>
                All months
              </Button>
            )}
            <TextInput placeholder="Search site or project" value={q} onChange={(e) => set("q", e.currentTarget.value)} w={220} leftSection={<IconSearch size={14} />} />
          </>
        }
        footer={(rs) => ({
          site: plural(rs.length, "row"),
          ...Object.fromEntries(BUCKETS.map((b) => [b, usd(rs.reduce((a, r) => a + Number(r[b]), 0))])),
          calls: rs.reduce((a, r) => a + r.calls, 0),
          total: usd(rs.reduce((a, r) => a + Number(r.total), 0)),
        })}
      />
      <Card withBorder padding="md" mt="md">
        <Group justify="space-between" mb="xs">
          <Text fw={600}>Spent on</Text>
          <Text size="xs" c="dimmed">
            {data.estimated ? "Claude is computed from tokens and the price table, not from an invoice" : ""}
          </Text>
        </Group>
        <Table verticalSpacing={4} fz="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Budget</Table.Th>
              <Table.Th>What</Table.Th>
              <Table.Th ta="right">Charges</Table.Th>
              <Table.Th ta="right">Amount</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {data.kinds.map((k) => (
              <Table.Tr key={`${k.bucket}-${k.kind}`}>
                <Table.Td>{BUCKET_LABEL[k.bucket] ?? k.bucket}</Table.Td>
                <Table.Td>{k.kind.replace(/_/g, " ")}</Table.Td>
                <Table.Td ta="right">{k.calls}</Table.Td>
                <Table.Td ta="right">{usd(k.amount)}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Card>
    </>
  );
}
