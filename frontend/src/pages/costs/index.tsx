import { Button, Group, Stack, Tabs, Text, Title } from "@mantine/core";
import { IconChartPie, IconReceipt, IconRefresh, IconServer, IconWorldWww } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";

import { api, post } from "../../api";
import { VIZ_CSS } from "../../components/charts";
import { Loading } from "../../components/common";
import { notifyOk } from "../../components/notify";
import DomainsTab from "./Domains";
import OverviewTab from "./Overview";
import ServersTab from "./Servers";
import UsageTab from "./Usage";
import { plural, type Overview } from "./shared";

const TABS = ["overview", "usage", "servers", "domains"] as const;
type Tab = (typeof TABS)[number];

/** Costs (admins): ?tab=overview|usage|servers|domains; each tab keeps its filters in the URL too. */
export default function CostsPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const tab: Tab = TABS.includes(params.get("tab") as Tab) ? (params.get("tab") as Tab) : "overview";
  const overview = useQuery({ queryKey: ["costs", "overview"], queryFn: () => api<Overview>("/costs/"), enabled: tab === "overview" });
  const sync = useMutation({
    mutationFn: () => post<Overview>("/costs/sync/"),
    onSuccess: (c) => {
      qc.setQueryData(["costs", "overview"], c);
      qc.invalidateQueries({ queryKey: ["costs", "servers"] });
      qc.invalidateQueries({ queryKey: ["costs", "domains"] });
      qc.invalidateQueries({ queryKey: ["costs", "usage"] });
      const failed = [...c.sync.registrars, ...c.sync.hosting].filter((r) => r.error && !r.unsupported).length;
      notifyOk(failed ? `Synced, ${plural(failed, "provider")} with errors` : "Synced with the providers");
    },
  });

  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={2}>Costs</Title>
          <Text size="sm" c="dimmed" mt={2}>
            What the network costs and will cost: servers, domains, proxies, Claude and DataForSEO, split by project and site.
          </Text>
        </div>
        <Button variant="light" leftSection={<IconRefresh size={16} />} loading={sync.isPending} onClick={() => sync.mutate()}>
          Sync with providers
        </Button>
      </Group>
      <style>{VIZ_CSS}</style>
      <Tabs value={tab} onChange={(v) => setParams(v && v !== "overview" ? { tab: v } : {})} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="overview" leftSection={<IconChartPie size={16} />}>
            Overview
          </Tabs.Tab>
          <Tabs.Tab value="usage" leftSection={<IconReceipt size={16} />}>
            Usage
          </Tabs.Tab>
          <Tabs.Tab value="servers" leftSection={<IconServer size={16} />}>
            Servers
          </Tabs.Tab>
          <Tabs.Tab value="domains" leftSection={<IconWorldWww size={16} />}>
            Domains
          </Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="overview">{overview.data ? <OverviewTab data={overview.data} /> : <Loading />}</Tabs.Panel>
        <Tabs.Panel value="usage">
          <UsageTab />
        </Tabs.Panel>
        <Tabs.Panel value="servers">
          <ServersTab />
        </Tabs.Panel>
        <Tabs.Panel value="domains">
          <DomainsTab />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
