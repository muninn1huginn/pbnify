/** A site's runs: what each did, cancelling one that is going and rolling back one that put links in. */
import { Anchor, Badge, Button, Card, Code, Modal, Stack, Table, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, qs } from "../../api";
import { ago } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { KIND_LABEL, key, useRun, type Run } from "./shared";

export default function HistoryPanel({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: key(siteId, "runs"), queryFn: () => api<{ count: number; results: Run[] }>(`/interlinking/runs/${qs({ site: siteId })}`), refetchInterval: 5_000 });
  const run = useRun(siteId);
  const cancel = useMutation({
    mutationFn: (id: number) => post(`/interlinking/runs/${id}/cancel/`),
    onSuccess: () => (notifyOk("Cancelled"), qc.invalidateQueries({ queryKey: ["interlinking", siteId] })),
    onError: notifyError,
  });
  const [open, setOpen] = useState<number | null>(null);
  const detail = useQuery({ queryKey: key(siteId, "run", open), queryFn: () => api<Run>(`/interlinking/runs/${open}/`), enabled: open !== null });
  return (
    <Stack>
      <Table striped verticalSpacing={4}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Run</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th>What it did</Table.Th>
            <Table.Th>By</Table.Th>
            <Table.Th>When</Table.Th>
            <Table.Th />
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {(data?.results ?? []).map((r) => (
            <Table.Tr key={r.id}>
              <Table.Td>
                <Anchor size="sm" onClick={() => setOpen(r.id)}>
                  #{r.id} {KIND_LABEL[r.kind]}
                </Anchor>{" "}
                {r.dry_run && <Badge size="xs">dry run</Badge>}
                {r.rolled_back && <Text size="xs" c="dimmed">undoes #{r.rolled_back}</Text>}
              </Table.Td>
              <Table.Td>
                <Badge color={r.status === "done" ? "teal" : r.status === "failed" ? "red" : r.status === "cancelled" ? "gray" : "blue"} variant="light">
                  {r.status}
                </Badge>
                {r.job && (
                  <Anchor component={Link} to={`/jobs/${r.job}`} size="xs" ml={6}>
                    job
                  </Anchor>
                )}
              </Table.Td>
              <Table.Td maw={420}>
                <Text size="xs">
                  {Object.entries(r.summary)
                    .filter(([, v]) => typeof v === "number" || typeof v === "boolean")
                    .map(([k, v]) => `${k}: ${v}`)
                    .join(", ")}
                  {r.stats.pages !== undefined && ` · ${r.stats.pages} pages, ${r.stats.links} links, ${r.stats.errors} errors, ${r.stats.warnings} warnings`}
                </Text>
                {r.error && (
                  <Text size="xs" c="red">
                    {r.error}
                  </Text>
                )}
              </Table.Td>
              <Table.Td>{r.by || "system"}</Table.Td>
              <Table.Td>{ago(r.created_at)}</Table.Td>
              <Table.Td>
                {r.status === "running" && (
                  <Button size="compact-xs" variant="subtle" color="red" onClick={() => cancel.mutate(r.id)}>
                    Cancel
                  </Button>
                )}
                {r.status === "done" && !r.dry_run && (r.kind === "apply" || r.kind === "auto") && Number(r.summary.applied ?? 0) > 0 && (
                  <Button size="compact-xs" variant="subtle" color="orange" loading={run.isPending} onClick={() => window.confirm(`Take the links of run #${r.id} out of their pages?`) && run.mutate({ kind: "rollback", undo: r.id })}>
                    Roll back
                  </Button>
                )}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      <Modal opened={open !== null} onClose={() => setOpen(null)} title={`Run #${open}`} size="xl">
        {detail.data && (
          <Stack gap="xs">
            {(detail.data.result?.pages ?? []).map((p) => (
              <Card key={p.path} withBorder padding="xs">
                <Text size="sm" fw={600}>
                  {p.path} {p.revision ? <Text span size="xs" c="dimmed">revision {p.revision}</Text> : null}
                </Text>
                {p.error && (
                  <Text size="xs" c="red">
                    {p.error}
                  </Text>
                )}
                {(p.links ?? []).map((l, i) => (
                  <Text key={i} size="xs" c={l.error ? "red" : undefined}>
                    → {l.target} {l.anchor && `“${l.anchor}”`} {l.error}
                  </Text>
                ))}
              </Card>
            ))}
            {!detail.data.result?.pages?.length && <Code block>{JSON.stringify(detail.data.summary, null, 1)}</Code>}
          </Stack>
        )}
      </Modal>
    </Stack>
  );
}
