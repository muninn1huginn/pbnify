/** What the site page's parts share: the site and its jobs as queries, a jobs table, label rows. */
import { Anchor, SimpleGrid, Table, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api, type Job, type SiteDetail } from "../../api";
import { StatusBadge, fmtDate, useMe } from "../../components/common";

export const ACTIVE = ["pending", "running", "waiting"];

export function useSite(id: string, live = false) {
  return useQuery({
    queryKey: ["site", id],
    queryFn: () => api<SiteDetail>(`/sites/${id}/`),
    refetchInterval: live ? 3000 : false,
  });
}

export function useSiteJobs(id: string) {
  return useQuery({
    queryKey: ["site-jobs", id],
    queryFn: () => api<Job[]>(`/sites/${id}/jobs/`),
    refetchInterval: (q) => (q.state.data?.some((j) => ACTIVE.includes(j.status)) ? 3000 : false),
  });
}

export function JobsTable({ jobs }: { jobs: Job[] }) {
  if (!jobs.length)
    return (
      <Text size="sm" c="dimmed">
        No jobs yet
      </Text>
    );
  return (
    <Table verticalSpacing={4}>
      <Table.Tbody>
        {jobs.map((j) => (
          <Table.Tr key={j.id}>
            <Table.Td>
              <Anchor component={Link} to={`/jobs/${j.id}`} size="sm">
                #{j.id} {j.job_type}
              </Anchor>
            </Table.Td>
            <Table.Td>
              <StatusBadge value={j.status} />
            </Table.Td>
            <Table.Td>
              <Text size="xs" c="dimmed">
                {fmtDate(j.created_at)}
              </Text>
            </Table.Td>
            <Table.Td>
              <Text size="xs" c="red" lineClamp={1}>
                {j.error}
              </Text>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
}

export function Rows({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <SimpleGrid cols={{ base: 1, xs: 2, sm: Math.min(rows.length, 4), lg: Math.min(rows.length, 7) }} spacing="md" verticalSpacing="sm">
      {rows.map(([k, v], i) => (
        <div key={k || i}>
          <Text size="xs" c="dimmed" fw={500}>
            {k || "\u00a0"}
          </Text>
          <Text component="div" size="sm" style={{ wordBreak: "break-word" }}>
            {v ?? "—"}
          </Text>
        </div>
      ))}
    </SimpleGrid>
  );
}

export function ProviderLink({ p }: { p: { name: string; api_type: string; is_active: boolean } | null }) {
  const isAdmin = useMe().data?.role === "admin";
  if (!p) return <Text span c="dimmed">not set</Text>;
  return (
    <>
      {isAdmin ? (
        <Anchor component={Link} to="/providers">
          {p.name}
        </Anchor>
      ) : (
        <Text span>{p.name}</Text>
      )}{" "}
      <Text span size="xs" c="dimmed">
        {p.api_type}
        {p.is_active ? "" : " · inactive"}
      </Text>
    </>
  );
}

export const yesNo = (v: boolean) => (v ? "yes" : "no");

export function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}
