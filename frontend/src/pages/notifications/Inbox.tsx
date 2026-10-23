/** Your notifications: filters, read / acknowledge, the link to the object, pages of 25. */
import { Badge, Button, Card, Group, MultiSelect, SegmentedControl, Select, Stack, Text, TextInput, Tooltip } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconArrowRight, IconCheck, IconChecks, IconSearch, IconShieldCheck } from "@tabler/icons-react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, qs, type NotificationItem, type Page } from "../../api";
import { Loading, Pager, ago, fmtDate } from "../../components/common";
import { SeverityBadge, SeverityIcon, internalPath, useNotificationActions, useNotificationsMeta } from "./shared";

const STATES = [
  { value: "", label: "All" },
  { value: "unread", label: "Unread" },
  { value: "unacknowledged", label: "To acknowledge" },
  { value: "read", label: "Read" },
];
const PAGE = 25;

function Item({ n }: { n: NotificationItem }) {
  const navigate = useNavigate();
  const { read, acknowledge } = useNotificationActions();
  const path = internalPath(n.target_url);
  return (
    <Card
      withBorder
      padding="sm"
      style={{
        borderLeft: n.read_at ? undefined : `3px solid var(--mantine-color-${n.severity === "critical" ? "red" : "orange"}-6)`,
      }}
    >
      <Group wrap="nowrap" align="flex-start" gap="sm">
        <SeverityIcon value={n.severity} />
        <Stack gap={4} style={{ flex: 1, minWidth: 0 }}>
          <Group gap={6} wrap="wrap">
            <Text fw={n.read_at ? 500 : 700} size="sm">
              {n.title}
            </Text>
            <SeverityBadge value={n.severity} />
            {n.occurrences > 1 && (
              <Tooltip label={`Last at ${fmtDate(n.last_seen_at)}`}>
                <Badge variant="outline" color="gray" radius="sm">
                  {n.occurrences}×
                </Badge>
              </Tooltip>
            )}
            {n.is_incident &&
              (n.resolved_at ? (
                <Badge variant="light" color="teal" radius="sm">
                  resolved {ago(n.resolved_at)}
                </Badge>
              ) : (
                <Badge variant="dot" color="red" radius="sm">
                  open
                </Badge>
              ))}
            {n.acknowledged_at && (
              <Badge variant="light" color="gray" radius="sm" leftSection={<IconShieldCheck size={12} />}>
                acknowledged
              </Badge>
            )}
          </Group>
          {n.message && (
            <Text size="sm" c="dimmed" style={{ whiteSpace: "pre-line", wordBreak: "break-word" }} lineClamp={4}>
              {n.message}
            </Text>
          )}
          <Text size="xs" c="dimmed">
            {n.event_label} · {fmtDate(n.created_at)}
          </Text>
        </Stack>
        <Group gap={6} wrap="nowrap">
          {n.needs_ack && (
            <Button size="xs" color="red" variant="light" leftSection={<IconShieldCheck size={14} />} loading={acknowledge.isPending} onClick={() => acknowledge.mutate(n.id)}>
              Acknowledge
            </Button>
          )}
          {!n.read_at && (
            <Tooltip label="Mark as read">
              <Button size="xs" variant="default" px={8} onClick={() => read.mutate([n.id])} aria-label="Mark as read">
                <IconCheck size={14} />
              </Button>
            </Tooltip>
          )}
          {path && (
            <Button
              size="xs"
              variant="light"
              rightSection={<IconArrowRight size={14} />}
              onClick={() => {
                if (!n.read_at) read.mutate([n.id]);
                navigate(path);
              }}
            >
              Open
            </Button>
          )}
        </Group>
      </Group>
    </Card>
  );
}

export default function Inbox() {
  const meta = useNotificationsMeta();
  const { read } = useNotificationActions();
  const [state, setState] = useState("");
  const [severity, setSeverity] = useState<string[]>([]);
  const [module, setModule] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [page, setPage] = useState(1);
  const filter = (fn: () => void) => (fn(), setPage(1));
  const list = useQuery({
    queryKey: ["notifications", "list", state, severity.join(","), module, debouncedQ, page],
    queryFn: () => api<Page<NotificationItem>>(`/notifications/${qs({ status: state, severity: severity.join(","), module, q: debouncedQ, page, page_size: PAGE })}`),
    placeholderData: keepPreviousData,
    refetchInterval: 30_000,
  });
  return (
    <Stack>
      <Group gap="sm" wrap="wrap">
        <SegmentedControl value={state} onChange={(v) => filter(() => setState(v))} data={STATES} />
        <MultiSelect w={260} placeholder="Any severity" data={meta.data?.severities ?? []} value={severity} onChange={(v) => filter(() => setSeverity(v))} clearable />
        <Select
          w={220}
          placeholder="Any module"
          data={(meta.data?.modules ?? []).map((m) => ({
            value: m.module,
            label: m.label,
          }))}
          value={module}
          onChange={(v) => filter(() => setModule(v))}
          clearable
        />
        <TextInput w={220} placeholder="Search" leftSection={<IconSearch size={14} />} value={q} onChange={(e) => filter(() => setQ(e.currentTarget.value))} />
        <Button ml="auto" variant="default" leftSection={<IconChecks size={16} />} loading={read.isPending} onClick={() => read.mutate("all")}>
          Mark all as read
        </Button>
      </Group>
      {list.isLoading ? (
        <Loading />
      ) : list.data?.results.length ? (
        <Stack gap="xs">
          {list.data.results.map((n) => (
            <Item key={n.id} n={n} />
          ))}
        </Stack>
      ) : (
        <Text c="dimmed" ta="center" py="xl">
          No notifications here
        </Text>
      )}
      <Pager count={list.data?.count ?? 0} page={page} onChange={setPage} size={PAGE} />
    </Stack>
  );
}
