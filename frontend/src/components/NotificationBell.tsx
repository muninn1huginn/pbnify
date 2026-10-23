/** The bell in the header: unread count (red while a critical one waits for acknowledgement), the latest ones. */
import { ActionIcon, Anchor, Button, Divider, Group, Indicator, Popover, ScrollArea, Stack, Text, Tooltip, UnstyledButton } from "@mantine/core";
import { IconBell, IconChecks } from "@tabler/icons-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";

import type { NotificationItem } from "../api";
import { SeverityIcon, internalPath, useNotificationActions, useUnread } from "../pages/notifications/shared";
import { ago } from "./common";

function Row({ n, onOpen }: { n: NotificationItem; onOpen: (n: NotificationItem) => void }) {
  return (
    <UnstyledButton
      onClick={() => onOpen(n)}
      px="sm"
      py={8}
      style={{
        borderRadius: 6,
        background: n.read_at ? undefined : "var(--mantine-color-default-hover)",
      }}
    >
      <Group gap="sm" wrap="nowrap" align="flex-start">
        <SeverityIcon value={n.severity} size={26} />
        <div style={{ minWidth: 0, flex: 1 }}>
          <Text size="sm" fw={n.read_at ? 400 : 600} lineClamp={2}>
            {n.title}
          </Text>
          <Text size="xs" c="dimmed">
            {ago(n.last_seen_at)}
            {n.occurrences > 1 ? ` · ${n.occurrences}×` : ""}
            {n.needs_ack ? " · needs acknowledgement" : ""}
          </Text>
        </div>
      </Group>
    </UnstyledButton>
  );
}

export function NotificationBell() {
  const [opened, setOpened] = useState(false);
  const navigate = useNavigate();
  const unread = useUnread();
  const { read } = useNotificationActions();
  const count = unread.data?.unread ?? 0;
  const critical = unread.data?.critical ?? 0;
  const open = (n: NotificationItem) => {
    if (!n.read_at) read.mutate([n.id]);
    setOpened(false);
    const path = internalPath(n.target_url);
    if (path) navigate(path);
  };
  return (
    <Popover opened={opened} onChange={setOpened} width={360} position="bottom-end" shadow="md" withinPortal>
      <Popover.Target>
        <Tooltip label={critical ? `${critical} critical waiting for acknowledgement` : "Notifications"} openDelay={400}>
          <Indicator label={count > 99 ? "99+" : count} size={16} color={critical ? "red" : "orange"} disabled={!count} offset={4}>
            <ActionIcon variant="subtle" color="gray" size="lg" aria-label={`Notifications: ${count} unread`} onClick={() => setOpened((o) => !o)}>
              <IconBell size={20} />
            </ActionIcon>
          </Indicator>
        </Tooltip>
      </Popover.Target>
      <Popover.Dropdown p={0}>
        <Group justify="space-between" px="sm" py="xs">
          <Text fw={600} size="sm">
            Notifications
          </Text>
          <Button size="compact-xs" variant="subtle" leftSection={<IconChecks size={14} />} disabled={!count} loading={read.isPending} onClick={() => read.mutate("all")}>
            Mark all as read
          </Button>
        </Group>
        <Divider />
        <ScrollArea.Autosize mah={420} p={4}>
          {unread.data?.latest.length ? (
            <Stack gap={2}>
              {unread.data.latest.map((n) => (
                <Row key={n.id} n={n} onOpen={open} />
              ))}
            </Stack>
          ) : (
            <Text size="sm" c="dimmed" ta="center" py="lg">
              Nothing yet
            </Text>
          )}
        </ScrollArea.Autosize>
        <Divider />
        <Group justify="center" py={6}>
          <Anchor component={Link} to="/notifications" size="sm" onClick={() => setOpened(false)}>
            All notifications
          </Anchor>
        </Group>
      </Popover.Dropdown>
    </Popover>
  );
}
