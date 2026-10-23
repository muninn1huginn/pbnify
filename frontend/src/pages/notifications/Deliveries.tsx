/** Delivery Logs: every Telegram message and email, its attempts and error. Admins see everyone's and resend. */
import { Badge, Button, Card, Checkbox, Group, MultiSelect, Select, Stack, Table, Text, TextInput, Tooltip } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconRefresh, IconSearch } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, post, qs, type NotifyDelivery, type Page } from "../../api";
import { Loading, Pager, ago, fmtDate, labelOf } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { DELIVERY_COLORS, SeverityBadge, useNotificationsMeta } from "./shared";

const PAGE = 50;
const RESENDABLE = ["dead", "skipped", "retrying", "scheduled", "digest"];

export default function Deliveries({ admin }: { admin: boolean }) {
  const qc = useQueryClient();
  const meta = useNotificationsMeta();
  const [statuses, setStatuses] = useState<string[]>([]);
  const [channel, setChannel] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [page, setPage] = useState(1);
  const [picked, setPicked] = useState<number[]>([]);
  const filter = (fn: () => void) => (fn(), setPage(1), setPicked([]));
  const list = useQuery({
    queryKey: ["notifications", "deliveries", statuses.join(","), channel, debouncedQ, page],
    queryFn: () => api<Page<NotifyDelivery>>(`/notifications/deliveries/${qs({ status: statuses.join(","), channel, q: debouncedQ, page, page_size: PAGE })}`),
    placeholderData: keepPreviousData,
    refetchInterval: 15_000,
  });
  const resend = useMutation({
    mutationFn: (ids: number[]) => post<{ queued: number[] }>("/notifications/deliveries/resend/", { ids }),
    onSuccess: (r) => (notifyOk(`${r.queued.length} sent again`), setPicked([]), qc.invalidateQueries({ queryKey: ["notifications", "deliveries"] })),
    onError: notifyError,
  });
  const rows = list.data?.results ?? [];
  const toggle = (id: number) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <Stack>
      <Group gap="sm" wrap="wrap">
        <MultiSelect w={300} placeholder="Any status" data={meta.data?.delivery_statuses ?? []} value={statuses} onChange={(v) => filter(() => setStatuses(v))} clearable />
        <Select
          w={160}
          placeholder="Any channel"
          data={[
            { value: "telegram", label: "Telegram" },
            { value: "email", label: "Email" },
          ]}
          value={channel}
          onChange={(v) => filter(() => setChannel(v))}
          clearable
        />
        <TextInput
          w={240}
          placeholder={admin ? "Title or recipient" : "Title"}
          leftSection={<IconSearch size={14} />}
          value={q}
          onChange={(e) => filter(() => setQ(e.currentTarget.value))}
        />
        {admin && (
          <Button ml="auto" leftSection={<IconRefresh size={16} />} disabled={!picked.length} loading={resend.isPending} onClick={() => resend.mutate(picked)}>
            Send again ({picked.length})
          </Button>
        )}
      </Group>
      {list.isLoading ? (
        <Loading />
      ) : (
        <Card withBorder padding={0}>
          <Table.ScrollContainer minWidth={960}>
            <Table verticalSpacing="sm" highlightOnHover>
              <Table.Thead>
                <Table.Tr>
                  {admin && <Table.Th w={36} />}
                  <Table.Th>Notification</Table.Th>
                  {admin && <Table.Th>To</Table.Th>}
                  <Table.Th>Channel</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th>Attempts</Table.Th>
                  <Table.Th>When</Table.Th>
                  <Table.Th>Error</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rows.map((d) => (
                  <Table.Tr key={d.id}>
                    {admin && (
                      <Table.Td>
                        <Checkbox checked={picked.includes(d.id)} disabled={!RESENDABLE.includes(d.status)} onChange={() => toggle(d.id)} aria-label="Pick" />
                      </Table.Td>
                    )}
                    <Table.Td>
                      <Group gap={6} wrap="nowrap">
                        <SeverityBadge value={d.severity} />
                        <Text size="sm" lineClamp={1}>
                          {d.title}
                        </Text>
                      </Group>
                      {d.purpose === "escalation" && (
                        <Badge size="xs" color="red" variant="outline" mt={4}>
                          escalation
                        </Badge>
                      )}
                    </Table.Td>
                    {admin && <Table.Td>{d.recipient}</Table.Td>}
                    <Table.Td>{d.channel === "telegram" ? "Telegram" : "Email"}</Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={DELIVERY_COLORS[d.status] ?? "gray"} radius="sm">
                        {labelOf(meta.data?.delivery_statuses, d.status)}
                      </Badge>
                      {d.next_attempt_at && ["retrying", "scheduled"].includes(d.status) && (
                        <Text size="xs" c="dimmed">
                          next {fmtDate(d.next_attempt_at)}
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>{d.attempts}</Table.Td>
                    <Table.Td>
                      <Tooltip label={`Created ${fmtDate(d.created_at)}`}>
                        <Text size="sm">{d.delivered_at ? `sent ${ago(d.delivered_at)}` : ago(d.updated_at)}</Text>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td maw={320}>
                      <Text size="xs" c={d.status === "dead" ? "red" : "dimmed"} lineClamp={2}>
                        {d.last_error || "—"}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
          {!rows.length && (
            <Text c="dimmed" ta="center" py="lg">
              No deliveries yet
            </Text>
          )}
        </Card>
      )}
      <Pager count={list.data?.count ?? 0} page={page} onChange={setPage} size={PAGE} />
    </Stack>
  );
}
