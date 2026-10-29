/** A site's Traffic tab: its days, what people read and where they came from, the bots and when they came, the
 * pages Google found, the deploys against the traffic around them, the 404s (each one a redirect away). */
import { Alert, Anchor, Badge, Card, Group, SegmentedControl, SimpleGrid, Stack, Table, Text, Tooltip } from "@mantine/core";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, qs, type SiteTraffic as Data } from "../../api";
import { VIZ_CSS } from "../../components/charts";
import { Loading, ago, fmtDate } from "../../components/common";
import { RuleModal } from "../redirects/shared";
import { Freshness, QualityBadge, Tile, TopList, TrafficChart } from "./parts";

const PROBES = /^\/(wp-|xmlrpc\.php|\.env|\.git|phpmyadmin|admin|cgi-bin)/i; // bots knocking, not a broken link

function change(before: number, after: number) {
  if (!before && !after)
    return (
      <Text span c="dimmed">
        —
      </Text>
    );
  const pct = before ? Math.round(((after - before) / before) * 100) : null;
  const color = pct === null ? "teal" : pct <= -30 ? "red" : pct >= 30 ? "teal" : "dimmed";
  return (
    <Text span c={color} fw={500} style={{ fontVariantNumeric: "tabular-nums" }}>
      {before} → {after}
      {pct !== null && ` (${pct > 0 ? "+" : ""}${pct}%)`}
    </Text>
  );
}

export function SiteTraffic({ siteId, domain }: { siteId: number; domain: string }) {
  const [days, setDays] = useState("30");
  const [redirect, setRedirect] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["traffic", "site", siteId, days], queryFn: () => api<Data>(`/traffic/site/${siteId}/${qs({ days })}`), placeholderData: keepPreviousData });
  if (!q.data) return <Loading />;
  const d = q.data;
  const claimedOnly = (d.bots.googlebot ?? 0) - (d.verified.googlebot ?? 0);
  return (
    <Stack>
      <style>{VIZ_CSS}</style>
      {redirect !== null && <RuleModal rule={null} site={siteId} source={redirect} onClose={() => setRedirect(null)} />}
      <Group justify="space-between">
        <Group gap="xs">
          <QualityBadge q={d.quality} />
          <Freshness at={d.collected_at} empty="Not collected yet: servers are read once an hour" />
        </Group>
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
        <Alert color="orange" variant="light" title="The last collection could not read this site's log">
          {d.error}
          {/permission/i.test(d.error) && " — press Prepare on its server: it gives the platform's user access to the logs."}
        </Alert>
      )}
      {d.incomplete_days.length > 0 && (
        <Alert color="yellow" variant="light">
          Part of the log was lost before it was read on {d.incomplete_days.join(", ")}: those days count too low.
        </Alert>
      )}
      <SimpleGrid cols={{ base: 2, sm: 3, lg: 7 }} spacing="sm">
        <Tile label="Page views" value={d.totals.pageviews} hint="Pages opened by estimated people: a browser's User-Agent, not a known bot" />
        <Tile label="Visitors a day" value={d.totals.visitors_per_day} hint="Distinct estimated people each day, averaged (±3 %)" />
        <Tile label="Googlebot ✓" value={d.verified.googlebot ?? 0} hint="Requests from Google's published addresses">
          <Text size="xs" c="dimmed">
            {d.googlebot_last ? `last ${ago(d.googlebot_last)}` : `not in ${d.days} days`}
          </Text>
          {claimedOnly > 0 && (
            <Text size="xs" c="orange">
              +{claimedOnly} only said so
            </Text>
          )}
        </Tile>
        <Tile
          label="First Googlebot"
          value={d.first_googlebot_at ? fmtDate(d.first_googlebot_at) : "not yet"}
          hint="The first verified Googlebot request since the platform counts"
        />
        <Tile label="Unknown clients" value={d.totals.unknown_requests} hint="Neither a browser nor a known bot: not counted as people" />
        <Tile label="404s" value={d.totals.not_found} />
        <Tile
          label="Turned away"
          value={Object.values(d.refused).reduce((a, b) => a + b, 0)}
          hint="Answered 403/410/429/503 by a gate or a Crawler Access rule (a static site never answers these itself)"
        >
          <Text size="xs" c="dimmed">
            {(["human", "bot", "unknown"] as const)
              .filter((k) => d.refused[k])
              .map((k) => `${k === "human" ? "people" : k === "bot" ? "bots" : "unknown"} ${d.refused[k]}`)
              .join(" · ") || "nobody"}
          </Text>
          {Object.keys(d.verified_refused).length > 0 && (
            <Text size="xs" c="red">
              verified: {Object.entries(d.verified_refused)
                .map(([bot, n]) => `${bot} ${n}`)
                .join(", ")}
            </Text>
          )}
        </Tile>
      </SimpleGrid>
      {!d.googlebot_verified && (
        <Text size="xs" c="orange">
          Google's address ranges are not loaded yet: no Googlebot request is verified, and no alert stands on Googlebot.
        </Text>
      )}
      <TrafficChart series={d.series} title={`${domain} by day`} />
      <SimpleGrid cols={{ base: 1, md: 2 }} spacing="sm">
        <TopList title="Top pages" items={d.pages} empty="No page views yet" />
        <TopList title="Where people came from" items={d.referrers} empty="No referrers: people came directly or from apps" />
        <Card withBorder padding="md">
          <Text fw={600} mb={6}>
            Bots, last visit
          </Text>
          {d.timeline.length === 0 ? (
            <Text size="sm" c="dimmed">
              No bots yet
            </Text>
          ) : (
            <Table fz="sm" verticalSpacing={2}>
              <Table.Tbody>
                {d.timeline.map((b) => (
                  <Table.Tr key={b.bot}>
                    <Table.Td>{b.bot}</Table.Td>
                    <Table.Td>{ago(b.last)}</Table.Td>
                    <Table.Td>
                      {b.verified_last ? (
                        <Tooltip label={`Verified ${ago(b.verified_last)}`} withArrow>
                          <Badge size="xs" color="teal" variant="light">
                            verified
                          </Badge>
                        </Tooltip>
                      ) : (
                        ["googlebot", "bingbot"].includes(b.bot) && (
                          <Tooltip label="Said it was this bot from an address outside the bot's published ranges" withArrow multiline maw={260}>
                            <Badge size="xs" color="orange" variant="light">
                              not verified
                            </Badge>
                          </Tooltip>
                        )
                      )}
                    </Table.Td>
                    <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
                      {(d.bots[b.bot] ?? 0).toLocaleString()}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
        </Card>
        <Card withBorder padding="md">
          <Text fw={600} mb={6}>
            Pages Google found
          </Text>
          {d.new_pages.length === 0 ? (
            <Text size="sm" c="dimmed">
              Verified Googlebot has not fetched a page yet
            </Text>
          ) : (
            <Table fz="sm" verticalSpacing={2}>
              <Table.Tbody>
                {d.new_pages.map((p) => (
                  <Table.Tr key={p.path}>
                    <Table.Td style={{ wordBreak: "break-all" }}>{p.path}</Table.Td>
                    <Table.Td style={{ whiteSpace: "nowrap" }}>
                      <Tooltip label={`Last fetched ${ago(p.last)} · ${p.hits} fetches`} withArrow>
                        <span>first {ago(p.first)}</span>
                      </Tooltip>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
        </Card>
        <TopList
          title="404s"
          items={d.not_found_paths}
          empty="No 404s"
          render={(path) => (
            <Group gap={6} wrap="nowrap">
              <span>{path}</span>
              {PROBES.test(path) ? (
                <Badge size="xs" variant="light" color="gray">
                  bots probing
                </Badge>
              ) : (
                <Anchor size="xs" onClick={() => setRedirect(path)}>
                  redirect it
                </Anchor>
              )}
            </Group>
          )}
        />
        <Card withBorder padding="md">
          <Text fw={600} mb={6}>
            Deploys: 7 days before → after
          </Text>
          {d.deploys.length === 0 ? (
            <Text size="sm" c="dimmed">
              No deploys yet
            </Text>
          ) : (
            <Table fz="sm" verticalSpacing={2}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Deploy</Table.Th>
                  <Table.Th>Page views</Table.Th>
                  <Table.Th>Googlebot ✓</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {d.deploys.map((x) => (
                  <Table.Tr key={x.job_id}>
                    <Table.Td style={{ whiteSpace: "nowrap" }}>
                      <Anchor component={Link} to={`/jobs/${x.job_id}`} size="sm">
                        {fmtDate(x.at)}
                      </Anchor>
                      {x.days_after < 7 && (
                        <Text span size="xs" c="dimmed">
                          {` · ${x.days_after} days after`}
                        </Text>
                      )}
                    </Table.Td>
                    <Table.Td>{change(x.before.pageviews, x.after.pageviews)}</Table.Td>
                    <Table.Td>{change(x.before.googlebot, x.after.googlebot)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
        </Card>
      </SimpleGrid>
    </Stack>
  );
}
