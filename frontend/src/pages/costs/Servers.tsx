import { ActionIcon, Badge, Checkbox, Group, Select, Text, TextInput, Tooltip } from "@mantine/core";
import { IconPencil, IconSearch } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api } from "../../api";
import { Meter } from "../../components/charts";
import { Loading, StatusBadge, ago, fmtDate } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";
import ServerCostModal from "../../components/ServerCostModal";
import { usd, type ServerRow } from "./shared";

type Ledger = { rows: ServerRow[]; totals: { servers: number; sites: number; monthly_cost: string } };

const pct = (v: number | null) => (v == null ? "—" : `${v.toFixed(0)}%`);

export default function ServersTab() {
  const [params, setParams] = useSearchParams();
  const { data, isLoading } = useQuery({ queryKey: ["costs", "servers"], queryFn: () => api<Ledger>("/costs/servers/") });
  const [pricing, setPricing] = useState<ServerRow | null>(null);
  const q = params.get("q") ?? "";
  const provider = params.get("provider") ?? "";
  const project = params.get("project") ?? "";
  const status = params.get("status") ?? "";
  const idle = params.get("idle") === "1";
  const unpriced = params.get("unpriced") === "1";
  const set = (key: string, value: string | null | boolean) =>
    setParams(
      (p) => {
        const v = value === true ? "1" : value || "";
        if (v) p.set(key, v);
        else p.delete(key);
        return p;
      },
      { replace: true },
    );

  const rows = data?.rows ?? [];
  const options = useMemo(() => {
    const providers = new Map<number, string>();
    const projects = new Map<string, string>();
    const statuses = new Set<string>();
    for (const r of rows) {
      providers.set(r.provider_id, r.provider);
      statuses.add(r.status);
      for (const p of r.projects) if (p.id != null) projects.set(String(p.id), p.name);
    }
    return {
      providers: [...providers].map(([id, name]) => ({ value: String(id), label: name })),
      projects: [...projects].map(([id, name]) => ({ value: id, label: name })).sort((a, b) => a.label.localeCompare(b.label)),
      statuses: [...statuses].sort(),
    };
  }, [rows]);

  const filtered = rows.filter(
    (r) =>
      (!provider || String(r.provider_id) === provider) &&
      (!project || r.projects.some((p) => String(p.id) === project)) &&
      (!status || r.status === status) &&
      (!idle || r.idle) &&
      (!unpriced || r.unpriced) &&
      (!q || `${r.name} ${r.ipv4 ?? ""} ${r.ssh_host} ${r.region} ${r.provider}`.toLowerCase().includes(q.toLowerCase())),
  );

  const columns: Column<ServerRow>[] = [
    {
      key: "name",
      label: "Server",
      value: (r) => r.name,
      render: (r) => (
        <div>
          <Text span size="sm" fw={600}>
            {r.name}
          </Text>
          {r.idle && (
            <Badge ml={6} size="xs" variant="light" color="orange">
              idle
            </Badge>
          )}
        </div>
      ),
    },
    { key: "provider", label: "Provider", value: (r) => r.provider },
    { key: "status", label: "Status", value: (r) => r.status, render: (r) => <StatusBadge value={r.status} /> },
    { key: "region", label: "Region", value: (r) => r.region },
    { key: "ipv4", label: "IP", value: (r) => r.ipv4 ?? (r.ingress === "cloudflare_tunnel" ? "tunnel" : "") },
    {
      key: "load",
      label: "Sites",
      value: (r) => r.utilization_pct,
      width: 130,
      render: (r) => (
        <div>
          <Meter value={r.sites} max={Math.max(1, r.capacity)} />
          <Text size="xs" c="dimmed" mt={2}>
            {r.sites} / {r.capacity} · {r.live_sites} live
          </Text>
        </div>
      ),
      csv: "Load %",
      extraCsv: [
        { label: "Sites", value: (r) => r.sites },
        { label: "Live sites", value: (r) => r.live_sites },
        { label: "Capacity", value: (r) => r.capacity },
      ],
    },
    {
      key: "projects",
      label: "Projects",
      value: (r) => r.projects.map((p) => `${p.name} (${p.sites})`).join("; "),
      sortable: false,
      render: (r) =>
        r.projects.length ? (
          <Text size="xs">
            {r.projects.map((p) => `${p.name} (${p.sites})`).join(", ")}
          </Text>
        ) : (
          <Text size="xs" c="dimmed">
            —
          </Text>
        ),
    },
    {
      key: "monthly_cost",
      label: "$/month",
      value: (r) => r.monthly_cost,
      align: "right",
      render: (r) => (
        <Group gap={4} wrap="nowrap" justify="flex-end">
          <Text size="sm" c={r.unpriced ? "orange.7" : undefined}>
            {r.unpriced ? "no price" : usd(r.monthly_cost)}
          </Text>
          <Tooltip label="Set the monthly cost">
            <ActionIcon size="xs" variant="subtle" onClick={() => setPricing(r)} aria-label={`Monthly cost of ${r.name}`}>
              <IconPencil size={12} />
            </ActionIcon>
          </Tooltip>
        </Group>
      ),
    },
    { key: "cost_source", label: "Price from", value: (r) => r.cost_source, render: (r) => <Text size="xs" c="dimmed">{r.cost_source}</Text> },
    { key: "cost_per_site", label: "$/site", value: (r) => r.cost_per_site, align: "right", render: (r) => <Text size="sm">{usd(r.cost_per_site)}</Text> },
    {
      key: "disk",
      label: "Disk",
      value: (r) => r.disk_pct,
      align: "right",
      csv: "Disk %",
      render: (r) => (
        <Tooltip label={r.resources_at ? `Collected ${fmtDate(r.resources_at)}` : "Not collected yet"}>
          <Text size="sm" c={(r.disk_pct ?? 0) >= 85 ? "red" : undefined}>
            {pct(r.disk_pct)}
          </Text>
        </Tooltip>
      ),
    },
    { key: "ram", label: "RAM", value: (r) => r.ram_pct, align: "right", csv: "RAM %", render: (r) => <Text size="sm">{pct(r.ram_pct)}</Text> },
    {
      key: "paid_until",
      label: "Paid until",
      value: (r) => r.paid_until,
      extraCsv: [
        { label: "Stats collected", value: (r) => r.resources_at },
        { label: "Created", value: (r) => r.created_at },
      ],
    },
  ];

  if (isLoading || !data) return <Loading />;
  return (
    <>
      <DataTable
        rows={filtered}
        columns={columns}
        rowKey={(r) => r.id}
        initialSort={{ key: "monthly_cost", desc: true }}
        exportName="servers-costs"
        minWidth={1300}
        empty={rows.length ? "Nothing matches these filters" : "No servers yet"}
        toolbar={
          <>
            <TextInput placeholder="Search name, IP, region" value={q} onChange={(e) => set("q", e.currentTarget.value)} w={210} leftSection={<IconSearch size={14} />} />
            <Select w={170} placeholder="All providers" clearable data={options.providers} value={provider || null} onChange={(v) => set("provider", v)} />
            <Select w={170} placeholder="All projects" clearable searchable data={options.projects} value={project || null} onChange={(v) => set("project", v)} />
            <Select w={140} placeholder="Any status" clearable data={options.statuses} value={status || null} onChange={(v) => set("status", v)} />
            <Checkbox label="Idle" checked={idle} onChange={(e) => set("idle", e.currentTarget.checked)} mb={8} />
            <Checkbox label="Without a price" checked={unpriced} onChange={(e) => set("unpriced", e.currentTarget.checked)} mb={8} />
          </>
        }
        footer={(rs) => ({
          name: `${rs.length} servers`,
          load: `${rs.reduce((a, r) => a + r.sites, 0)} / ${rs.reduce((a, r) => a + r.capacity, 0)} sites`,
          monthly_cost: usd(rs.reduce((a, r) => a + Number(r.monthly_cost), 0)),
        })}
      />
      <Text size="xs" c="dimmed" mt="xs">
        Disk and RAM are the last snapshot from Collect stats on Servers ({ago(rows.map((r) => r.resources_at ?? "").sort().at(-1) || null)}).
      </Text>
      {pricing && <ServerCostModal server={pricing} onClose={() => setPricing(null)} />}
    </>
  );
}
