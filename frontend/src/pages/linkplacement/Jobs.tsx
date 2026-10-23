/** The background work on placements: preparing (Claude, preview), publishing (build, deploy, live check) and
 * the live checks. Each job opens in Jobs & Logs with its steps and log. */
import { Anchor, Progress, Select, Stack, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, qs, type LpJob } from "../../api";
import { QueryState, StatusBadge, ago } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";

const KINDS: Record<string, string> = {
  link_placement_prepare: "Prepare",
  link_placement_publish: "Publish",
  link_placement_verify: "Live check",
};

export default function JobsTab({ onOpen }: { onOpen: (id: number) => void }) {
  const [status, setStatus] = useState<string | null>(null);
  const jobs = useQuery({
    queryKey: ["lp-jobs", status],
    queryFn: () => api<LpJob[]>(`/link-placement/jobs/${qs({ status })}`),
    refetchInterval: (q) => ((q.state.data ?? []).some((j) => ["pending", "running", "waiting"].includes(j.status)) ? 3000 : false),
  });
  if (!jobs.data) return <QueryState query={jobs} what="the jobs" />;
  const columns: Column<LpJob>[] = [
    { key: "id", label: "Job", value: (j) => j.id, sortable: true, render: (j) => <Anchor component={Link} to={`/jobs/${j.id}`} size="sm">#{j.id}</Anchor> },
    { key: "kind", label: "Kind", value: (j) => KINDS[j.job_type] ?? j.job_type, sortable: true },
    {
      key: "placement",
      label: "Placement",
      value: (j) => j.placement_name,
      render: (j) => (
        <Anchor component="button" size="sm" onClick={() => onOpen(j.placement)}>
          #{j.placement} {j.placement_name}
        </Anchor>
      ),
    },
    { key: "status", label: "Status", value: (j) => j.status, sortable: true, render: (j) => <StatusBadge value={j.status} /> },
    {
      key: "progress",
      label: "Progress",
      value: (j) => `${j.progress[0]}/${j.progress[1]}`,
      render: (j) => (
        <Stack gap={2}>
          <Progress value={(100 * j.progress[0]) / Math.max(1, j.progress[1])} size="sm" color={j.status === "failed" ? "red" : "teal"} />
          <Text size="xs" c="dimmed">
            {j.step ? j.step.replace(/_/g, " ") : "done"}
          </Text>
        </Stack>
      ),
      width: 180,
    },
    { key: "error", label: "Error", value: (j) => j.error, render: (j) => <Text size="xs" c="red" lineClamp={2}>{j.error}</Text> },
    { key: "created", label: "Started", value: (j) => j.created_at, sortable: true, render: (j) => ago(j.created_at) },
  ];
  return (
    <DataTable
      rows={jobs.data}
      columns={columns}
      rowKey={(j) => j.id}
      exportName="placement-jobs"
      initialSort={{ key: "id", desc: true }}
      empty="No jobs yet"
      toolbar={
        <Select
          size="xs"
          placeholder="Any status"
          data={["pending", "running", "waiting", "succeeded", "failed", "cancelled"]}
          value={status}
          onChange={setStatus}
          clearable
          w={150}
        />
      }
    />
  );
}
