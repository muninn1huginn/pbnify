/** A site's Traffic tab: its days, what people read and where they came from, the bots, the 404s. */
import {
  Alert,
  Anchor,
  Badge,
  Group,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Text,
} from "@mantine/core";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, qs, type SiteTraffic as Data } from "../../api";
import { VIZ_CSS } from "../../components/charts";
import { Loading, ago } from "../../components/common";
import { Freshness, Tile, TopList, TrafficChart } from "./parts";

const PROBES = /^\/(wp-|xmlrpc\.php|\.env|\.git|phpmyadmin|admin|cgi-bin)/i; // bots knocking, not a broken link

export function SiteTraffic({
  siteId,
  domain,
  onRedirects,
}: {
  siteId: number;
  domain: string;
  onRedirects: () => void;
}) {
  const [days, setDays] = useState("30");
  const q = useQuery({
    queryKey: ["traffic", "site", siteId, days],
    queryFn: () => api<Data>(`/traffic/site/${siteId}/${qs({ days })}`),
    placeholderData: keepPreviousData,
  });
  if (!q.data) return <Loading />;
  const d = q.data;
  return (
    <Stack>
      <style>{VIZ_CSS}</style>
      <Group justify="space-between">
        <Freshness
          at={d.collected_at}
          empty="Not collected yet: servers are read once an hour"
        />
        <SegmentedControl
          value={days}
          onChange={setDays}
          data={[
            { value: "7", label: "7 days" },
            { value: "30", label: "30 days" },
            { value: "90", label: "90 days" },
          ]}
        />
      </Group>
      {d.error && (
        <Alert
          color="orange"
          variant="light"
          title="The last collection could not read this site's log"
        >
          {d.error}
          {/permission/i.test(d.error) &&
            " — press Prepare on its server: it gives the platform's user access to the logs."}
        </Alert>
      )}
      {d.incomplete_days.length > 0 && (
        <Alert color="yellow" variant="light">
          Part of the log was lost before it was read on{" "}
          {d.incomplete_days.join(", ")}: those days count too low.
        </Alert>
      )}
      <SimpleGrid cols={{ base: 2, sm: 3, lg: 5 }} spacing="sm">
        <Tile label="Page views" value={d.totals.pageviews} />
        <Tile
          label="Visitors a day"
          value={d.totals.visitors_per_day}
          hint="Distinct people each day, averaged (an estimate, ±3 %)"
        />
        <Tile label="Googlebot" value={d.bots.googlebot ?? 0}>
          <Text size="xs" c="dimmed">
            {d.googlebot_last
              ? `last ${ago(d.googlebot_last)}`
              : `not in ${d.days} days`}
          </Text>
        </Tile>
        <Tile label="Bot requests" value={d.totals.bot_requests} />
        <Tile label="404s" value={d.totals.not_found} />
      </SimpleGrid>
      <TrafficChart series={d.series} title={`${domain} by day`} />
      <SimpleGrid cols={{ base: 1, md: 2 }} spacing="sm">
        <TopList title="Top pages" items={d.pages} empty="No page views yet" />
        <TopList
          title="Where people came from"
          items={d.referrers}
          empty="No referrers: people came directly or from apps"
        />
        <TopList title="Bots" items={d.bots} empty="No bots yet" />
        <TopList
          title="404s"
          items={d.not_found_paths}
          empty="No 404s"
          render={(path) =>
            PROBES.test(path) ? (
              <Group gap={6} wrap="nowrap">
                <span>{path}</span>
                <Badge size="xs" variant="light" color="gray">
                  bots probing
                </Badge>
              </Group>
            ) : (
              <Group gap={6} wrap="nowrap">
                <span>{path}</span>
                <Anchor size="xs" onClick={onRedirects}>
                  redirect it
                </Anchor>
              </Group>
            )
          }
        />
      </SimpleGrid>
    </Stack>
  );
}
