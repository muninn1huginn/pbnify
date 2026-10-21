import { Anchor, Card, Group, Progress, SimpleGrid, Stack, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { api, type Dashboard } from "../api";
import { Loading, StatusBadge, labelOf, useMeta } from "../components/common";

function Stat({ label, value, hint, to }: { label: string; value: string | number; hint?: string; to?: string }) {
  const body = (
    <Card withBorder padding="md">
      <Text size="xs" c="dimmed" tt="uppercase" fw={600}>
        {label}
      </Text>
      <Text fz={28} fw={700} lh={1.2}>
        {value}
      </Text>
      {hint && (
        <Text size="xs" c="dimmed">
          {hint}
        </Text>
      )}
    </Card>
  );
  return to ? (
    <Anchor component={Link} to={to} underline="never" c="inherit">
      {body}
    </Anchor>
  ) : (
    body
  );
}

function Breakdown({ title, data, choices }: { title: string; data: Record<string, number>; choices?: { value: string; label: string }[] }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  return (
    <Card withBorder>
      <Text fw={600} mb="sm">
        {title}
      </Text>
      {entries.length === 0 ? (
        <Text size="sm" c="dimmed">
          Nothing yet
        </Text>
      ) : (
        <Stack gap={6}>
          {entries.map(([k, v]) => (
            <Group key={k} justify="space-between">
              <StatusBadge value={k} label={labelOf(choices, k)} />
              <Text size="sm" fw={600}>
                {v}
              </Text>
            </Group>
          ))}
        </Stack>
      )}
    </Card>
  );
}

export default function DashboardPage() {
  const meta = useMeta();
  const { data, isLoading } = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api<Dashboard>("/dashboard/"),
    refetchInterval: 30_000,
  });
  if (isLoading || !data) return <Loading />;
  const sitesTotal = Object.values(data.sites_by_status).reduce((a, b) => a + b, 0);
  const usedPct = data.servers.capacity ? Math.round((100 * data.servers.used) / data.servers.capacity) : 0;
  const spend = Object.entries(data.spend_this_month);

  return (
    <Stack>
      <Title order={2}>Dashboard</Title>
      <SimpleGrid cols={{ base: 2, md: 4 }}>
        <Stat label="Sites live" value={data.sites_by_status.live ?? 0} hint={`${sitesTotal} sites total`} to="/sites?status=live" />
        <Stat label="Jobs running" value={data.jobs.running} hint={`${data.jobs.waiting} waiting`} to="/jobs?status=running,pending,waiting" />
        <Stat label="Failed jobs (24h)" value={data.jobs.failed_24h} to="/jobs?status=failed" />
        <Stat label="Wayback review" value={data.wayback_review} hint="restores waiting for a human" to="/sites?kind=wayback" />
        <Stat label="Servers" value={data.servers.total} hint={`${data.servers.empty} without sites`} to="/servers" />
        <Stat label="Server cost / month" value={`$${data.servers.monthly_cost}`} />
        <Stat label="Domains expiring ≤30d" value={data.domains_expiring_30d} to="/sites?expiring_days=30" />
        <Card withBorder padding="md">
          <Text size="xs" c="dimmed" tt="uppercase" fw={600}>
            Capacity used
          </Text>
          <Text fz={28} fw={700} lh={1.2}>
            {usedPct}%
          </Text>
          <Progress value={usedPct} mt={6} color={usedPct > 85 ? "orange" : undefined} />
          <Text size="xs" c="dimmed" mt={4}>
            {data.servers.used} of {data.servers.capacity} slots
          </Text>
        </Card>
      </SimpleGrid>
      <SimpleGrid cols={{ base: 1, md: 3 }}>
        <Breakdown title="Sites by status" data={data.sites_by_status} choices={meta.data?.site_statuses} />
        <Breakdown title="Domains by status" data={data.domains_by_status} choices={meta.data?.domain_statuses} />
        <Card withBorder>
          <Text fw={600} mb="sm">
            Spend this month
          </Text>
          {spend.length === 0 ? (
            <Text size="sm" c="dimmed">
              No paid operations this month
            </Text>
          ) : (
            spend.map(([k, v]) => (
              <Group key={k} justify="space-between">
                <Text size="sm">{k.replace(/_/g, " ")}</Text>
                <Text size="sm" fw={600}>
                  ${v}
                </Text>
              </Group>
            ))
          )}
        </Card>
      </SimpleGrid>
    </Stack>
  );
}
