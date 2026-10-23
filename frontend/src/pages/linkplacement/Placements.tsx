/** Every placement the user may see (or one plan's), with filters; a row opens the placement. */
import { ActionIcon, Badge, Group, Select, Stack, TextInput, Tooltip } from "@mantine/core";
import { IconPencil, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { api, qs, type Placement } from "../../api";
import { QueryState, ago } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";
import { notifyOk } from "../../components/notify";
import { LpStatusBadge, TYPE_LABELS, WORKING, useInvalidate, useLpMeta } from "./shared";

export function usePlacements(plan?: number) {
  return useQuery({
    queryKey: ["lp-placements", plan ?? "all"],
    queryFn: () => api<{ results: Placement[] }>(`/link-placement/placements/${qs({ plan, page_size: 500 })}`).then((r) => r.results),
    refetchInterval: (q) => ((q.state.data ?? []).some((p) => WORKING.includes(p.status)) ? 3000 : false),
  });
}

export function PlacementsTable({
  plan,
  onOpen,
  onEdit,
  exportName = "placements",
}: {
  plan?: number;
  onOpen: (id: number) => void;
  onEdit?: (p: Placement) => void;
  exportName?: string;
}) {
  const placements = usePlacements(plan);
  const meta = useLpMeta();
  const invalidate = useInvalidate();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [type, setType] = useState<string | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => api(`/link-placement/placements/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Placement deleted"), invalidate()),
  });
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (placements.data ?? []).filter(
      (p) =>
        (!status || p.status === status) &&
        (!type || p.placement_type === type) &&
        (!needle || [p.anchor_text, p.donor_domain, p.acceptor_name, p.plan_name].some((v) => v.toLowerCase().includes(needle))),
    );
  }, [placements.data, q, status, type]);
  if (!placements.data) return <QueryState query={placements} what="the placements" />;
  const editable = (p: Placement) => ["draft", "failed", "rolled_back"].includes(p.status) && !p.in_site;
  const columns: Column<Placement>[] = [
    { key: "id", label: "#", value: (p) => p.id, sortable: true, width: 60 },
    { key: "donor", label: "Donor", value: (p) => p.donor_domain, sortable: true },
    { key: "acceptor", label: "Acceptor", value: (p) => p.acceptor_name, sortable: true },
    { key: "anchor", label: "Anchor", value: (p) => p.anchor_text, sortable: true },
    {
      key: "type",
      label: "Where",
      value: (p) => TYPE_LABELS[p.placement_type],
      sortable: true,
      render: (p) => (p.placement_type === "existing_page" ? `${TYPE_LABELS[p.placement_type]}: ${p.source_page_url}` : p.placement_type === "new_page" ? `New page: ${p.new_page_topic}` : "Homepage"),
    },
    {
      key: "status",
      label: "Status",
      value: (p) => p.status,
      sortable: true,
      render: (p) => (
        <Group gap={4} wrap="nowrap">
          <LpStatusBadge status={p.status} label={meta.data?.statuses.find((s) => s.value === p.status)?.label} />
          {p.in_site && (
            <Badge variant="dot" color="teal" radius="sm">
              live
            </Badge>
          )}
          {p.submitted_at && p.status === "ready_for_review" && (
            <Badge variant="outline" color="orange" radius="sm">
              sent
            </Badge>
          )}
        </Group>
      ),
    },
    {
      key: "kind",
      label: "Link",
      value: (p) => p.link.kind,
      sortable: true,
      render: (p) => (
        <Badge variant="outline" color={p.link.paid ? "grape" : "gray"} radius="sm">
          {p.link.kind}
        </Badge>
      ),
      extraCsv: [
        { label: "Target URL", value: (p) => p.link.target_url },
        { label: "Page", value: (p) => p.link.page },
        { label: "rel", value: (p) => p.link.rel },
        { label: "Label", value: (p) => p.link.label },
      ],
    },
    { key: "revision", label: "Rev.", value: (p) => p.revision ?? "", align: "right" },
    { key: "verified", label: "Checked", value: (p) => p.last_verified_at ?? "", render: (p) => ago(p.last_verified_at), sortable: true },
    ...(plan ? [] : [{ key: "plan", label: "Plan", value: (p: Placement) => p.plan_name, sortable: true }]),
    {
      key: "actions",
      label: "",
      csv: false,
      value: () => "",
      render: (p) => (
        <Group gap={4} wrap="nowrap" justify="end" onClick={(e) => e.stopPropagation()}>
          {onEdit && editable(p) && (
            <ActionIcon variant="subtle" onClick={() => onEdit(p)} aria-label="Edit">
              <IconPencil size={16} />
            </ActionIcon>
          )}
          {editable(p) && (
            <Tooltip label="Delete">
              <ActionIcon variant="subtle" color="red" onClick={() => confirm(`Delete placement #${p.id}?`) && remove.mutate(p.id)} aria-label="Delete">
                <IconTrash size={16} />
              </ActionIcon>
            </Tooltip>
          )}
          <ActionIcon variant="light" size="sm" onClick={() => onOpen(p.id)} aria-label="Open">
            →
          </ActionIcon>
        </Group>
      ),
    },
  ];
  return (
    <Stack>
      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(p) => p.id}
        exportName={exportName}
        initialSort={{ key: "id", desc: true }}
        empty={plan ? "No placements in this plan yet: add one" : "No placements yet: make an anchor plan"}
        toolbar={
          <Group>
            <TextInput size="xs" placeholder="Search anchor, donor, acceptor" value={q} onChange={(e) => setQ(e.currentTarget.value)} w={240} />
            <Select size="xs" placeholder="Any status" data={meta.data?.statuses ?? []} value={status} onChange={setStatus} clearable w={170} />
            <Select size="xs" placeholder="Any type" data={meta.data?.types ?? []} value={type} onChange={setType} clearable w={150} />
          </Group>
        }
      />
    </Stack>
  );
}
