import { Accordion, Alert, Anchor, Button, Card, Code, Group, ScrollArea, Stack, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { api, post, type JobDetail } from "../api";
import { Loading, StatusBadge, fmtDate } from "../components/common";
import { notifyOk } from "../components/notify";

const ACTIVE = ["pending", "running", "waiting"];

export default function JobDetailPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const { data: job, isLoading } = useQuery({
    queryKey: ["job", id],
    queryFn: () => api<JobDetail>(`/jobs/${id}/`),
    refetchInterval: (q) => (q.state.data && ACTIVE.includes(q.state.data.status) ? 2000 : false),
  });
  const retry = useMutation({
    mutationFn: (step?: string) => post<JobDetail>(`/jobs/${id}/retry/`, step ? { step } : {}),
    onSuccess: (j) => {
      qc.setQueryData(["job", id], j);
      notifyOk(`Job #${j.id}: ${j.status}`);
    },
  });
  if (isLoading || !job) return <Loading />;
  const canRetry = job.status === "failed" || job.status === "waiting";
  const failed = job.steps.find((s) => s.status === "failed");

  return (
    <Stack>
      <Group justify="space-between">
        <div>
          <Group gap="xs">
            <Title order={2}>
              Job #{job.id} · {job.job_type}
            </Title>
            <StatusBadge value={job.status} />
          </Group>
          <Text size="sm" c="dimmed">
            {job.target_model === "site" && job.object_id ? (
              <Anchor component={Link} to={`/sites/${job.object_id}`}>
                {job.object_repr}
              </Anchor>
            ) : (
              job.object_repr
            )}{" "}
            · started {fmtDate(job.created_at)} · finished {fmtDate(job.finished_at)}
          </Text>
        </div>
        {canRetry && (
          <Button onClick={() => retry.mutate(undefined)} loading={retry.isPending}>
            Retry {failed ? `“${failed.name}”` : "job"}
          </Button>
        )}
      </Group>
      {job.error && (
        <Alert color="red" variant="light" title="The job failed">
          <Text size="sm" style={{ whiteSpace: "pre-wrap" }}>
            {job.error}
          </Text>
        </Alert>
      )}
      <Accordion variant="separated" multiple defaultValue={failed ? [failed.name] : []}>
        {job.steps.map((s) => (
          <Accordion.Item key={s.name} value={s.name}>
            <Accordion.Control>
              <Group justify="space-between" pr="md">
                <Group gap="xs">
                  <Text fw={500}>
                    {s.order}. {s.name}
                  </Text>
                  <StatusBadge value={s.status} />
                  {s.attempts > 1 && (
                    <Text size="xs" c="dimmed">
                      {s.attempts} attempts
                    </Text>
                  )}
                </Group>
                <Text size="xs" c="dimmed">
                  {s.finished_at ? fmtDate(s.finished_at) : s.started_at ? `started ${fmtDate(s.started_at)}` : ""}
                </Text>
              </Group>
            </Accordion.Control>
            <Accordion.Panel>
              {s.error && (
                <Code block mb="sm" bg="var(--mantine-color-red-light)" c="var(--mantine-color-red-light-color)">
                  {s.error.slice(0, 4000)}
                </Code>
              )}
              {Object.keys(s.output).length > 0 && <Code block>{JSON.stringify(s.output, null, 2)}</Code>}
              {canRetry && s.status !== "pending" && (
                <Button size="xs" variant="subtle" mt="xs" onClick={() => retry.mutate(s.name)}>
                  Re-run from this step
                </Button>
              )}
            </Accordion.Panel>
          </Accordion.Item>
        ))}
      </Accordion>
      <Card withBorder>
        <Text fw={600} mb="xs">
          Log
        </Text>
        <ScrollArea.Autosize mah={400}>
          <Code block>{job.log || "—"}</Code>
        </ScrollArea.Autosize>
      </Card>
    </Stack>
  );
}
