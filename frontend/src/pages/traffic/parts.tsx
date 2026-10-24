/** Pieces both Traffic pages use: the days chart and its legend, the tiles, the "how fresh" line. */
import { Card, Group, Text, Tooltip } from "@mantine/core";
import type { ReactNode } from "react";

import type { TrafficDayPoint } from "../../api";
import {
  ChartCard,
  compact,
  LegendKey,
  StackedColumns,
} from "../../components/charts";
import { ago } from "../../components/common";

const SERIES = [
  { key: "people", label: "People (page views)", color: "var(--viz-accent)" },
  {
    key: "googlebot",
    label: "Googlebot",
    color: "var(--mantine-color-teal-6)",
  },
  { key: "bots", label: "Other bots", color: "var(--viz-axis)" },
];

export function TrafficChart({
  series,
  title = "Visitors and bots by day",
}: {
  series: TrafficDayPoint[];
  title?: string;
}) {
  const days = series.map((d) => ({
    date: d.date,
    values: {
      people: d.pageviews,
      googlebot: d.googlebot,
      bots: Math.max(d.bot_requests - d.googlebot, 0),
    },
  }));
  return (
    <ChartCard
      title={title}
      subtitle="Counted on each server from its web server's log, once an hour"
      legend={SERIES.map((s) => (
        <LegendKey key={s.key} color={s.color} label={s.label} />
      ))}
      table={{
        columns: [
          "Day",
          "Page views",
          "Visitors",
          "Googlebot",
          "All bot requests",
          "404s",
        ],
        rows: series.map((d) => [
          d.date,
          d.pageviews,
          d.visitors,
          d.googlebot,
          d.bot_requests,
          d.not_found,
        ]),
      }}
    >
      <StackedColumns days={days} series={SERIES} />
    </ChartCard>
  );
}

export function Tile({
  label,
  value,
  hint,
  children,
}: {
  label: string;
  value: number | string;
  hint?: string;
  children?: ReactNode;
}) {
  const body = (
    <Card withBorder padding="md" h="100%">
      <Text size="sm" c="dimmed">
        {label}
      </Text>
      <Text
        fz={26}
        fw={600}
        lh={1.25}
        style={{ fontVariantNumeric: "tabular-nums" }}
      >
        {typeof value === "number" ? compact(value) : value}
      </Text>
      {children}
    </Card>
  );
  return hint ? (
    <Tooltip label={hint} multiline maw={280} withArrow>
      {body}
    </Tooltip>
  ) : (
    body
  );
}

/** "Updated 12 min ago", or why there is nothing yet. */
export function Freshness({ at, empty }: { at: string | null; empty: string }) {
  return (
    <Group gap={4}>
      <Text size="xs" c="dimmed">
        {at ? `Updated ${ago(at)}` : empty}
      </Text>
    </Group>
  );
}

/** A top list (path or host → count) as a two-column table. */
export function TopList({
  title,
  items,
  empty,
  render,
}: {
  title: string;
  items: Record<string, number>;
  empty: string;
  render?: (key: string) => ReactNode;
}) {
  const rows = Object.entries(items);
  return (
    <Card withBorder padding="md">
      <Text fw={600} mb={6}>
        {title}
      </Text>
      {rows.length === 0 ? (
        <Text size="sm" c="dimmed">
          {empty}
        </Text>
      ) : (
        rows.map(([key, n]) => (
          <Group
            key={key}
            justify="space-between"
            wrap="nowrap"
            gap="xs"
            py={2}
          >
            <Text
              size="sm"
              style={{ wordBreak: "break-all", minWidth: 0 }}
              lineClamp={1}
            >
              {render ? render(key) : key}
            </Text>
            <Text size="sm" style={{ fontVariantNumeric: "tabular-nums" }}>
              {n.toLocaleString()}
            </Text>
          </Group>
        ))
      )}
    </Card>
  );
}
