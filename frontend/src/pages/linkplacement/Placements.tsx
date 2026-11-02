/** Every placement the user may see (or one plan's), with filters; a row opens the placement. */
import { ActionIcon, Anchor, Badge, Button, Group, Select, Stack, Text, TextInput, Tooltip } from "@mantine/core";
import { IconExternalLink, IconEye, IconPencil, IconTrash } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { api, qs, type Placement } from "../../api";
import BulkBar from "../../components/BulkBar";
import { QueryState, ago, useMe } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";
import { LpStatusBadge, TYPE_LABELS, WORKING, deleteQuestion, useLpMeta, usePlacementBulk, type BulkAction } from "./shared";

export function usePlacements(plan?: number) {
  return useQuery({
    queryKey: ["lp-placements", plan ?? "all"],
    queryFn: () => api<{ results: Placement[] }>(`/link-placement/placements/${qs({ plan, page_size: 500 })}`).then((r) => r.results),
    refetchInterval: (q) => ((q.state.data ?? []).some((p) => WORKING.includes(p.status)) ? 3000 : false),
  });
}

/** The page the link is on: its address (live) or where it goes, with the live page and the preview a click away. */
function Where({ p }: { p: Placement }) {
  const shown = p.page_url.replace(/^https?:\/\//, "");
  return (
    <Stack gap={0} maw={340}>
      <Text size="xs" c="dimmed">
        {TYPE_LABELS[p.placement_type]}
        {p.placement_type === "new_page" && p.new_page_topic ? `: ${p.new_page_topic}` : ""}
      </Text>
      <Group gap={4} wrap="nowrap">
        {p.page_url ? (
          <Anchor href={p.page_url} target="_blank" rel="noreferrer noopener" size="sm" truncate="end" title={p.page_url} c={p.in_site ? undefined : "dimmed"}>
            {shown}
          </Anchor>
        ) : (
          <Text size="sm" c="dimmed">
            address after preparing
          </Text>
        )}
        {p.in_site && p.page_url && (
          <Tooltip label="Open the live page">
            <ActionIcon component="a" href={p.page_url} target="_blank" rel="noreferrer noopener" size="sm" variant="subtle" aria-label="Open the live page">
              <IconExternalLink size={14} />
            </ActionIcon>
          </Tooltip>
        )}
        {p.preview_url && (
          <Tooltip label={p.in_site ? "Preview of the current revision" : "Preview of the page with the link"}>
            <ActionIcon component="a" href={p.preview_url} target="_blank" rel="noreferrer noopener" size="sm" variant="subtle" color="gray" aria-label="Preview">
              <IconEye size={14} />
            </ActionIcon>
          </Tooltip>
        )}
      </Group>
    </Stack>
  );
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
  const isAdmin = useMe().data?.role === "admin";
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [type, setType] = useState<string | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  // what was done leaves the selection; what was skipped stays chosen, to see why or try again
  const bulk = usePlacementBulk((r) => setSelected((s) => s.filter((id) => !r.done.includes(id))));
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
  const byId = new Map(placements.data.map((p) => [p.id, p]));
  const chosen = selected.flatMap((id) => byId.get(id) ?? []); // a placement gone from the list is no longer chosen
  const editable = (p: Placement) => ["draft", "failed", "rolled_back"].includes(p.status) && !p.in_site;
  const deletable = (p: Placement) => !WORKING.includes(p.status) && (!p.in_site || isAdmin);
  const remove = (list: Placement[]) => confirm(deleteQuestion(list)) && bulk.mutate({ action: "delete", ids: list.map((p) => p.id) });
  const act = (action: BulkAction, label: string, count: number, color?: string) => (
    <Button size="xs" variant="light" color={color} disabled={!count} loading={bulk.isPending && bulk.variables?.action === action} onClick={() => bulk.mutate({ action, ids: chosen.map((p) => p.id) })}>
      {label} {count ? `(${count})` : ""}
    </Button>
  );
  const count = (test: (p: Placement) => boolean) => chosen.filter(test).length;
  const columns: Column<Placement>[] = [
    { key: "id", label: "#", value: (p) => p.id, sortable: true, width: 60 },
    { key: "donor", label: "Donor", value: (p) => p.donor_domain, sortable: true },
    { key: "acceptor", label: "Acceptor", value: (p) => p.acceptor_name, sortable: true },
    { key: "anchor", label: "Anchor", value: (p) => p.anchor_text, sortable: true },
    {
      key: "type",
      label: "Where",
      value: (p) => p.page_url || TYPE_LABELS[p.placement_type],
      sortable: true,
      render: (p) => <Where p={p} />,
      csv: "Page URL",
      extraCsv: [
        { label: "Type", value: (p) => TYPE_LABELS[p.placement_type] },
        { label: "Target URL", value: (p) => p.link.target_url },
      ],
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
          {deletable(p) && (
            <Tooltip label={p.in_site ? "Delete: taken out of the site first" : "Delete"}>
              <ActionIcon variant="subtle" color="red" onClick={() => remove([p])} aria-label="Delete">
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
      <BulkBar count={chosen.length} onClear={() => setSelected([])} note="Each placement is done on its own; those that cannot be (being worked on, not allowed) are skipped with the reason.">
        {act("prepare", "Prepare", count((p) => !WORKING.includes(p.status) && !p.in_site))}
        {act("submit", "Send for approval", count((p) => p.status === "ready_for_review" && !p.submitted_at))}
        {isAdmin && act("deploy", "Deploy", count((p) => p.status === "approved"), "violet")}
        {act("verify", "Check live", count((p) => p.in_site))}
        {isAdmin && act("unpublish", "Take out of the site", count((p) => p.in_site && !WORKING.includes(p.status)), "orange")}
        <Button size="xs" variant="light" color="red" leftSection={<IconTrash size={14} />} disabled={!count(deletable)} loading={bulk.isPending && bulk.variables?.action === "delete"} onClick={() => remove(chosen.filter(deletable))}>
          Delete ({count(deletable)})
        </Button>
      </BulkBar>
      <DataTable
        selection={{ selected, onChange: (keys) => setSelected(keys as number[]) }}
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
