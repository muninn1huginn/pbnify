import { ActionIcon, Anchor, Badge, Card, Group, SegmentedControl, Select, SimpleGrid, Stack, Table, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import {
  IconCheck,
  IconCircleDashed,
  IconClockPause,
  IconFileText,
  IconLoader2,
  IconPlayerStop,
  IconRefresh,
  IconSearch,
  IconX,
} from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { CsvLink } from "../components/Export";
import { api, post, qs, type Job, type Page } from "../api";
import { Loading, Pager, ago, fmtDate } from "../components/common";
import { notifyOk } from "../components/notify";
import { useCurrentProject } from "../components/project";

type Summary = { running: number; waiting: number; failed_24h: number; succeeded_24h: number; total: number; types: { value: string; count: number }[] };

const STATUS: Record<string, { label: string; color: string; icon: typeof IconCheck }> = {
  pending: { label: "Queued", color: "var(--mantine-color-blue-6)", icon: IconCircleDashed },
  running: { label: "Running", color: "var(--mantine-color-blue-6)", icon: IconLoader2 },
  waiting: { label: "Waiting to retry", color: "#fab219", icon: IconClockPause },
  failed: { label: "Failed", color: "#d03b3b", icon: IconX },
  succeeded: { label: "Done", color: "#0ca30c", icon: IconCheck },
  cancelled: { label: "Cancelled", color: "#898781", icon: IconPlayerStop },
};

// The status filter is in the address (?status=failed), so the dashboard and other pages can link to a view.
const GROUPS: { value: string; label: string; statuses: string[] }[] = [
  { value: "all", label: "All", statuses: [] },
  { value: "running", label: "Running", statuses: ["pending", "running"] },
  { value: "waiting", label: "Waiting", statuses: ["waiting"] },
  { value: "failed", label: "Failed", statuses: ["failed"] },
  { value: "succeeded", label: "Done", statuses: ["succeeded"] },
];

/** "launch_site" -> "Launch site" */
const typeLabel = (t: string) => t.charAt(0).toUpperCase() + t.slice(1).replace(/_/g, " ");

function duration(j: Job): string {
  const end = j.finished_at ? Date.parse(j.finished_at) : Date.now();
  const s = Math.max(0, Math.round((end - Date.parse(j.created_at)) / 1000));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60 ? `${s % 60} s` : ""}`.trim();
  return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
}

function JobStatus({ job }: { job: Job }) {
  const st = STATUS[job.status] ?? { label: job.status, color: "gray", icon: IconCircleDashed };
  const Icon = st.icon;
  return (
    <Group gap={6} wrap="nowrap">
      <Icon size={15} color={st.color} className={job.status === "running" ? "pb-rotate" : undefined} />
      <Text size="sm">{st.label}</Text>
    </Group>
  );
}

function Tile({ icon: Icon, color, title, value, hint, active, onClick }: {
  icon: typeof IconCheck; color: string; title: string; value: number; hint: string; active: boolean; onClick: () => void;
}) {
  return (
    <Card
      withBorder
      padding="md"
      onClick={onClick}
      className="pb-lift"
      style={{ cursor: "pointer", outline: active ? "2px solid var(--mantine-primary-color-filled)" : undefined }}
    >
      <Group justify="space-between" wrap="nowrap">
        <Group gap={8} wrap="nowrap">
          <Icon size={20} color={value ? color : "var(--mantine-color-dimmed)"} />
          <Text fw={600}>{title}</Text>
        </Group>
        <Text fz={26} fw={600} lh={1} c={value && color.startsWith("#d0") ? "red.7" : undefined}>
          {value}
        </Text>
      </Group>
      <Text size="xs" c="dimmed" mt={6}>
        {hint}
      </Text>
    </Card>
  );
}

export default function JobsPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const statuses = (params.get("status") ?? "").split(",").filter(Boolean);
  const group = GROUPS.find((g) => g.statuses.length === statuses.length && g.statuses.every((s) => statuses.includes(s)))?.value ?? "all";
  const jobType = params.get("type") ?? "";
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [page, setPage] = useState(1);
  const project = useCurrentProject().id;
  useEffect(() => setPage(1), [project]);

  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setPage(1);
  };
  const setGroup = (v: string) => setFilter("status", (GROUPS.find((g) => g.value === v)?.statuses ?? []).join(","));

  const { data, isLoading } = useQuery({
    queryKey: ["jobs", statuses.join(","), jobType, debouncedQ, project, page],
    queryFn: () => api<Page<Job>>(`/jobs/${qs({ status: statuses.join(","), job_type: jobType, q: debouncedQ, project, page })}`),
    placeholderData: keepPreviousData,
    refetchInterval: 5000,
  });
  const summary = useQuery({
    queryKey: ["jobs", "summary", project],
    queryFn: () => api<Summary>(`/jobs/summary/${qs({ project })}`),
    refetchInterval: 5000,
  });
  const retry = useMutation({
    mutationFn: (id: number) => post<Job>(`/jobs/${id}/retry/`),
    onSuccess: (j) => {
      notifyOk(`Job #${j.id} ${j.job_type.replace(/_/g, " ")}: ${STATUS[j.status]?.label.toLowerCase() ?? j.status}`);
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
  });
  const sum = summary.data;

  return (
    <Stack>
      <div>
        <Title order={2}>Jobs & Logs</Title>
        <Text size="sm" c="dimmed" mt={2}>
          Everything the platform does — launches, deploys, restores, server setup — step by step, each step with its log.
          Refreshes every 5 s.
        </Text>
      </div>

      <SimpleGrid cols={{ base: 2, lg: 4 }}>
        <Tile icon={IconLoader2} color="var(--mantine-color-blue-6)" title="Running" value={sum?.running ?? 0} hint="queued or in progress now" active={group === "running"} onClick={() => setGroup(group === "running" ? "all" : "running")} />
        <Tile icon={IconClockPause} color="#fab219" title="Waiting" value={sum?.waiting ?? 0} hint="retry on their own (server booting, rate limit…)" active={group === "waiting"} onClick={() => setGroup(group === "waiting" ? "all" : "waiting")} />
        <Tile icon={IconX} color="#d03b3b" title="Failed" value={sum?.failed_24h ?? 0} hint="in the last 24 h — open one for its log, then Retry" active={group === "failed"} onClick={() => setGroup(group === "failed" ? "all" : "failed")} />
        <Tile icon={IconCheck} color="#0ca30c" title="Done" value={sum?.succeeded_24h ?? 0} hint="in the last 24 h" active={group === "succeeded"} onClick={() => setGroup(group === "succeeded" ? "all" : "succeeded")} />
      </SimpleGrid>

      <Group gap="sm" align="center" wrap="wrap">
        <SegmentedControl value={group} onChange={setGroup} data={GROUPS.map((g) => ({ value: g.value, label: g.value === "all" && sum ? `All ${sum.total}` : g.label }))} />
        <Select
          w={220}
          placeholder="Any job type"
          clearable
          value={jobType || null}
          onChange={(v) => setFilter("type", v ?? "")}
          data={(sum?.types ?? []).map((t) => ({ value: t.value, label: `${typeLabel(t.value)} (${t.count})` }))}
        />
        <TextInput placeholder="Search site, domain, server" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={240} leftSection={<IconSearch size={14} />} />
        <div style={{ marginLeft: "auto" }}>
          <CsvLink href={`/api/jobs/export/${qs({ status: statuses.join(","), job_type: jobType, q: debouncedQ, project })}`} />
        </div>
      </Group>

      {isLoading ? (
        <Loading />
      ) : (
        <Card withBorder padding={0}>
          <Table.ScrollContainer minWidth={900}>
            <Table highlightOnHover verticalSpacing="sm" horizontalSpacing="md">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Job</Table.Th>
                  <Table.Th>Object</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Started</Table.Th>
                  <Table.Th>Took</Table.Th>
                  <Table.Th>Error</Table.Th>
                  <Table.Th w={90} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data?.results.map((j) => (
                  <Table.Tr key={j.id}>
                    <Table.Td>
                      <Anchor component={Link} to={`/jobs/${j.id}`} fw={600} size="sm">
                        {typeLabel(j.job_type)}
                      </Anchor>
                      <Text size="xs" c="dimmed">
                        #{j.id}
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      {j.target_model === "site" && j.object_id ? (
                        <Anchor component={Link} to={`/sites/${j.object_id}`} size="sm">
                          {j.object_repr}
                        </Anchor>
                      ) : (
                        <Text size="sm">{j.object_repr}</Text>
                      )}
                      <Badge size="xs" variant="light" color="gray" radius="sm" ml={6}>
                        {j.target_model}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      <JobStatus job={j} />
                    </Table.Td>
                    <Table.Td>
                      <Tooltip label={fmtDate(j.created_at)}>
                        <Text size="sm" c="dimmed">
                          {ago(j.created_at)}
                        </Text>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm" c="dimmed">
                        {j.status === "pending" ? "—" : duration(j)}
                      </Text>
                    </Table.Td>
                    <Table.Td maw={380}>
                      {j.error && (
                        <Tooltip label={j.error} multiline maw={480} withArrow>
                          <Text size="xs" c="red.7" lineClamp={2}>
                            {j.error}
                          </Text>
                        </Tooltip>
                      )}
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4} wrap="nowrap" justify="flex-end">
                        {["failed", "waiting"].includes(j.status) && (
                          <Tooltip label="Retry from the failed step">
                            <ActionIcon variant="subtle" onClick={() => retry.mutate(j.id)} loading={retry.isPending && retry.variables === j.id} aria-label={`Retry job ${j.id}`}>
                              <IconRefresh size={16} />
                            </ActionIcon>
                          </Tooltip>
                        )}
                        <Tooltip label="Steps and log">
                          <ActionIcon variant="subtle" component={Link} to={`/jobs/${j.id}`} aria-label={`Log of job ${j.id}`}>
                            <IconFileText size={16} />
                          </ActionIcon>
                        </Tooltip>
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                ))}
                {data?.results.length === 0 && (
                  <Table.Tr>
                    <Table.Td colSpan={7}>
                      <Text size="sm" c="dimmed" ta="center" py="md">
                        {sum?.total ? "No jobs match these filters" : "No jobs yet: launching a site or adding a server starts one"}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                )}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </Card>
      )}
      {data && data.count > 50 && <Pager count={data.count} page={page} onChange={setPage} />}
    </Stack>
  );
}
