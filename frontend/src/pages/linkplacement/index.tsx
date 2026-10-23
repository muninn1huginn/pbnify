/** Link Placement: acceptors, anchor plans, placements, their jobs and the module's settings. The open tab and
 * placement live in the URL (?tab=…&placement=…), so a link to a placement can be shared. */
import { Stack, Tabs, Text, Title } from "@mantine/core";
import { useSearchParams } from "react-router-dom";

import { useMe } from "../../components/common";
import AcceptorsTab from "./Acceptors";
import JobsTab from "./Jobs";
import PlacementDrawer from "./PlacementDrawer";
import { PlacementsTable } from "./Placements";
import PlansTab from "./Plans";
import SettingsTab from "./Settings";

export default function LinkPlacementPage() {
  const me = useMe();
  const isAdmin = me.data?.role === "admin";
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "placements";
  const placement = params.get("placement") ? Number(params.get("placement")) : null;
  const update = (changes: Record<string, string | null>) =>
    setParams((p) => {
      for (const [k, v] of Object.entries(changes)) {
        if (v === null) p.delete(k);
        else p.set(k, v);
      }
      return p;
    });
  const open = (id: number) => update({ placement: String(id) });
  return (
    <Stack>
      <div>
        <Title order={2}>Link Placement</Title>
        <Text size="sm" c="dimmed" maw={820}>
          Disclosed sponsored links on the platform's sites: Claude writes a short passage or a new page in the site's own design, you review the preview and the changes,
          an approver approves the exact revision and an admin deploys it; the live page is then checked.
        </Text>
      </div>
      <Tabs value={tab} onChange={(v) => update({ tab: v })} keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="placements">Placements</Tabs.Tab>
          <Tabs.Tab value="plans">Anchor plans</Tabs.Tab>
          <Tabs.Tab value="acceptors">Acceptors</Tabs.Tab>
          <Tabs.Tab value="jobs">Jobs</Tabs.Tab>
          {isAdmin && <Tabs.Tab value="settings">Settings</Tabs.Tab>}
        </Tabs.List>
        <Tabs.Panel value="placements" pt="md">
          <PlacementsTable onOpen={open} />
        </Tabs.Panel>
        <Tabs.Panel value="plans" pt="md">
          <PlansTab onOpen={open} />
        </Tabs.Panel>
        <Tabs.Panel value="acceptors" pt="md">
          <AcceptorsTab isAdmin={isAdmin} />
        </Tabs.Panel>
        <Tabs.Panel value="jobs" pt="md">
          <JobsTab onOpen={open} />
        </Tabs.Panel>
        {isAdmin && (
          <Tabs.Panel value="settings" pt="md">
            <SettingsTab />
          </Tabs.Panel>
        )}
      </Tabs>
      <PlacementDrawer id={placement} onClose={() => update({ placement: null })} />
    </Stack>
  );
}
