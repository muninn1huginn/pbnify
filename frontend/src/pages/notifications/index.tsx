/** Notification Center: your notifications, your preferences, the channels (admin) and the delivery logs. The tab
 * lives in the URL (?tab=…), so a link can open one. */
import { Badge, Tabs, Text, Title } from "@mantine/core";
import { IconAdjustments, IconBell, IconListDetails, IconPlugConnected } from "@tabler/icons-react";
import { useSearchParams } from "react-router-dom";

import { useMe } from "../../components/common";
import Channels from "./Channels";
import Deliveries from "./Deliveries";
import Inbox from "./Inbox";
import Preferences from "./Preferences";
import { useUnread } from "./shared";

export default function NotificationsPage() {
  const [params, setParams] = useSearchParams();
  const admin = useMe().data?.role === "admin";
  const unread = useUnread().data?.unread ?? 0;
  const tab = params.get("tab") ?? "inbox";
  return (
    <div>
      <Title order={2}>Notifications</Title>
      <Text size="sm" c="dimmed" mt={2} mb="md" maw={820}>
        What happened across the platform that concerns you: monitoring, domains, deployments, AI runs, Wayback, link placements, jobs and billing. Each comes to the bell and, by
        your rules, to Telegram and email.
      </Text>
      <Tabs value={tab} onChange={(v) => setParams(v && v !== "inbox" ? { tab: v } : {}, { replace: true })} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab
            value="inbox"
            leftSection={<IconBell size={16} />}
            rightSection={
              unread ? (
                <Badge size="xs" circle>
                  {unread > 99 ? "99+" : unread}
                </Badge>
              ) : null
            }
          >
            Notifications
          </Tabs.Tab>
          <Tabs.Tab value="preferences" leftSection={<IconAdjustments size={16} />}>
            Preferences
          </Tabs.Tab>
          {admin && (
            <Tabs.Tab value="channels" leftSection={<IconPlugConnected size={16} />}>
              Channels
            </Tabs.Tab>
          )}
          <Tabs.Tab value="deliveries" leftSection={<IconListDetails size={16} />}>
            Delivery Logs
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="inbox">
          <Inbox />
        </Tabs.Panel>
        <Tabs.Panel value="preferences">
          <Preferences />
        </Tabs.Panel>
        {admin && (
          <Tabs.Panel value="channels">
            <Channels />
          </Tabs.Panel>
        )}
        <Tabs.Panel value="deliveries">
          <Deliveries admin={admin} />
        </Tabs.Panel>
      </Tabs>
    </div>
  );
}
