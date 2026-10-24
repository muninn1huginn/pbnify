/**
 * Small SVG charts for the dashboard. Marks follow one spec: thin bars (≤24px) with a 4px rounded end and a
 * 2px surface gap, 2px lines with a ≥8px end dot ringed in the surface colour, hairline grid, labels in text
 * colours (never the series colour), a hover tooltip on every chart, and a table view and CSV next to it.
 * Colours are roles (CSS variables) with their own dark-mode steps; blue/red were checked for colour-blind
 * separation in both modes.
 */
import { Box, Group, SegmentedControl, Stack, Table, Text } from "@mantine/core";
import { useElementSize } from "@mantine/hooks";
import { IconArrowDownRight, IconArrowUpRight } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";

import { CsvButton } from "./Export";

export const VIZ_CSS = `
.viz { --viz-surface:#fcfcfb; --viz-grid:#e1e0d9; --viz-axis:#c3c2b7; --viz-muted:#898781; --viz-ink:#0b0b0b;
  --viz-ink-2:#52514e; --viz-accent:#2a78d6; --viz-accent-wash:rgba(42,120,214,.10); --viz-critical:#d03b3b;
  --viz-track:#cde2fb; --viz-warning:#fab219; }
[data-mantine-color-scheme="dark"] .viz { --viz-surface:#1a1a19; --viz-grid:#2c2c2a; --viz-axis:#383835;
  --viz-muted:#898781; --viz-ink:#f0efec; --viz-ink-2:#c3c2b7; --viz-accent:#3987e5;
  --viz-accent-wash:rgba(57,135,229,.12); --viz-critical:#d03b3b; --viz-track:#184f95; --viz-warning:#fab219; }
.viz-tip { position:absolute; pointer-events:none; z-index:5; background:var(--mantine-color-body);
  border:1px solid var(--mantine-color-default-border); border-radius:6px; padding:6px 8px; font-size:12px;
  box-shadow:0 4px 12px rgba(0,0,0,.12); white-space:nowrap; }
`;

export const compact = (n: number) =>
  Math.abs(n) >= 1e6 ? `${+(n / 1e6).toFixed(1)}M` : Math.abs(n) >= 1e3 ? `${+(n / 1e3).toFixed(1)}K` : `${n}`;

function niceMax(v: number): number {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return ([1, 2, 2.5, 5, 10].find((m) => m * p >= v) ?? 10) * p;
}

const shortDate = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** Card frame with an optional chart/table switch: every value is reachable without hovering. */
export function ChartCard({
  title,
  subtitle,
  legend,
  table,
  children,
  h,
}: {
  /** "100%": as tall as its row (cards side by side end level) */
  h?: string;
  title: string;
  subtitle?: string;
  legend?: ReactNode;
  table?: { columns: string[]; rows: (string | number)[][] };
  children: ReactNode;
}) {
  const [view, setView] = useState("chart");
  return (
    <Box className="viz" p="md" h={h} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 8, background: "var(--mantine-color-body)" }}>
      <Group justify="space-between" align="flex-start" mb={6} gap="xs">
        <div>
          <Text fw={600}>{title}</Text>
          {subtitle && (
            <Text size="xs" c="dimmed">
              {subtitle}
            </Text>
          )}
        </div>
        {table && (
          <Group gap={6} wrap="nowrap">
            <SegmentedControl
              size="xs"
              value={view}
              onChange={setView}
              data={[
                { value: "chart", label: "Chart" },
                { value: "table", label: "Table" },
              ]}
            />
            <CsvButton
              name={title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "")}
              columns={table.columns.map((label, i) => ({ label, value: (r: (string | number)[]) => r[i] }))}
              rows={table.rows}
            />
          </Group>
        )}
      </Group>
      {legend && view === "chart" && (
        <Group gap="md" mb={4}>
          {legend}
        </Group>
      )}
      {view === "chart" || !table ? (
        children
      ) : (
        <Table.ScrollContainer minWidth={240} mah={260}>
          <Table fz="xs" verticalSpacing={2} striped stickyHeader>
            <Table.Thead>
              <Table.Tr>
                {table.columns.map((c) => (
                  <Table.Th key={c}>{c}</Table.Th>
                ))}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {table.rows.map((r, i) => (
                <Table.Tr key={i}>
                  {r.map((v, j) => (
                    <Table.Td key={j} style={{ fontVariantNumeric: "tabular-nums" }}>
                      {v}
                    </Table.Td>
                  ))}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </Box>
  );
}

export function LegendKey({ color, label, line = false }: { color: string; label: string; line?: boolean }) {
  return (
    <Group gap={6} wrap="nowrap">
      <svg width={line ? 14 : 10} height={10} aria-hidden>
        {line ? <line x1={0} x2={14} y1={5} y2={5} stroke={color} strokeWidth={2} strokeLinecap="round" /> : <rect width={10} height={10} rx={2} fill={color} />}
      </svg>
      <Text size="xs" c="dimmed">
        {label}
      </Text>
    </Group>
  );
}

const PAD = { top: 8, right: 8, bottom: 22, left: 34 };

function XLabels({ labels, x, height, fmt = shortDate }: { labels: string[]; x: (i: number) => number; height: number; fmt?: (iso: string) => string }) {
  const idx = labels.length <= 1 ? [0] : [0, Math.floor((labels.length - 1) / 2), labels.length - 1];
  return (
    <>
      {[...new Set(idx)].map((i) => (
        <text key={i} x={x(i)} y={height - 6} textAnchor={i === 0 ? "start" : i === labels.length - 1 ? "end" : "middle"} fontSize={11} fill="var(--viz-muted)">
          {fmt(labels[i])}
        </text>
      ))}
    </>
  );
}

function YGrid({ max, y, width, format }: { max: number; y: (v: number) => number; width: number; format: (v: number) => string }) {
  return (
    <>
      {[0, max / 2, max].map((v) => (
        <g key={v}>
          <line x1={PAD.left} x2={width - PAD.right} y1={y(v)} y2={y(v)} stroke={v === 0 ? "var(--viz-axis)" : "var(--viz-grid)"} strokeWidth={1} />
          <text x={PAD.left - 6} y={y(v) + 4} textAnchor="end" fontSize={11} fill="var(--viz-muted)" style={{ fontVariantNumeric: "tabular-nums" }}>
            {format(v)}
          </text>
        </g>
      ))}
    </>
  );
}

/** Stacked columns per day. series[0] sits on the baseline; the top segment gets the rounded end. */
export function StackedColumns({
  days,
  series,
  height = 200,
  dateLabel = shortDate,
}: {
  days: { date: string; values: Record<string, number> }[];
  series: { key: string; label: string; color: string }[];
  height?: number;
  /** How a column's date reads on the axis and in the tooltip (default "21 Oct"; monthly charts pass "Oct 2026"). */
  dateLabel?: (iso: string) => string;
}) {
  const { ref, width } = useElementSize();
  const [hover, setHover] = useState<number | null>(null);
  const totals = days.map((d) => series.reduce((s, x) => s + (d.values[x.key] ?? 0), 0));
  const max = niceMax(Math.max(...totals, 1));
  const plotW = Math.max(width - PAD.left - PAD.right, 10);
  const band = plotW / Math.max(days.length, 1);
  const barW = Math.max(Math.min(24, band * 0.7), 2);
  const x = (i: number) => PAD.left + band * i + band / 2;
  const y = (v: number) => PAD.top + (height - PAD.top - PAD.bottom) * (1 - v / max);
  return (
    <Box ref={ref} pos="relative" onPointerLeave={() => setHover(null)}>
      {width > 0 && (
        <svg width={width} height={height} role="img" aria-label="Stacked columns per day">
          <YGrid max={max} y={y} width={width} format={(v) => compact(v)} />
          {days.map((d, i) => {
            let base = 0;
            const visible = series.filter((s) => (d.values[s.key] ?? 0) > 0);
            return (
              <g key={d.date} opacity={hover === null || hover === i ? 1 : 0.55}>
                {visible.map((s, k) => {
                  const v = d.values[s.key] ?? 0;
                  const y0 = y(base);
                  const y1 = y(base + v);
                  base += v;
                  const top = k === visible.length - 1;
                  const h = Math.max(y0 - y1 - (k > 0 ? 2 : 0), 1); // 2px surface gap between segments
                  const r = top ? Math.min(4, h, barW / 2) : 0;
                  const left = x(i) - barW / 2;
                  const yTop = y1;
                  return (
                    <path
                      key={s.key}
                      d={`M${left},${yTop + h} V${yTop + r} Q${left},${yTop} ${left + r},${yTop} H${left + barW - r} Q${left + barW},${yTop} ${left + barW},${yTop + r} V${yTop + h} Z`}
                      fill={s.color}
                    />
                  );
                })}
                <rect x={x(i) - band / 2} y={PAD.top} width={band} height={height - PAD.top - PAD.bottom} fill="transparent" onPointerMove={() => setHover(i)} tabIndex={0} onFocus={() => setHover(i)} aria-label={`${d.date}: ${series.map((s) => `${s.label} ${d.values[s.key] ?? 0}`).join(", ")}`} />
              </g>
            );
          })}
          <XLabels labels={days.map((d) => d.date)} x={x} height={height} fmt={dateLabel} />
        </svg>
      )}
      {hover !== null && days[hover] && (
        <div className="viz-tip" style={{ left: Math.min(x(hover) + 10, width - 150), top: 4 }}>
          <Text size="xs" c="dimmed">
            {dateLabel(days[hover].date)}
          </Text>
          {[...series].reverse().map((s) => (
            <Group key={s.key} gap={6} wrap="nowrap">
              <svg width={12} height={8} aria-hidden>
                <line x1={0} x2={12} y1={4} y2={4} stroke={s.color} strokeWidth={2} />
              </svg>
              <Text size="xs" fw={700}>
                {days[hover].values[s.key] ?? 0}
              </Text>
              <Text size="xs" c="dimmed">
                {s.label}
              </Text>
            </Group>
          ))}
        </div>
      )}
    </Box>
  );
}

/** One series over days, with a crosshair that snaps to the nearest day. Gaps (null) break the line. */
export function LineChart({
  points,
  format,
  domain,
  height = 150,
  label,
}: {
  points: { date: string; value: number | null }[];
  format: (v: number) => string;
  domain?: [number, number];
  height?: number;
  label: string;
}) {
  const { ref, width } = useElementSize();
  const [hover, setHover] = useState<number | null>(null);
  const vals = points.map((p) => p.value).filter((v): v is number => v !== null);
  const lo = domain?.[0] ?? 0;
  const hi = domain?.[1] ?? niceMax(Math.max(...vals, 1));
  const plotW = Math.max(width - PAD.left - PAD.right, 10);
  const x = (i: number) => PAD.left + (points.length <= 1 ? plotW / 2 : (plotW * i) / (points.length - 1));
  const y = (v: number) => PAD.top + (height - PAD.top - PAD.bottom) * (1 - (Math.min(Math.max(v, lo), hi) - lo) / (hi - lo || 1));
  const segments: string[] = [];
  let cur = "";
  points.forEach((p, i) => {
    if (p.value === null) {
      if (cur) segments.push(cur);
      cur = "";
    } else cur += `${cur ? "L" : "M"}${x(i)},${y(p.value)} `;
  });
  if (cur) segments.push(cur);
  const lastIdx = points.map((p) => p.value !== null).lastIndexOf(true);
  const pick = (clientX: number, rectLeft: number) => {
    const i = Math.round(((clientX - rectLeft - PAD.left) / plotW) * (points.length - 1));
    setHover(Math.max(0, Math.min(points.length - 1, i)));
  };
  return (
    <Box ref={ref} pos="relative" onPointerLeave={() => setHover(null)}>
      {width > 0 && (
        <svg
          width={width}
          height={height}
          role="img"
          aria-label={label}
          onPointerMove={(e) => pick(e.clientX, e.currentTarget.getBoundingClientRect().left)}
        >
          <g>
            {[lo, (lo + hi) / 2, hi].map((v) => (
              <g key={v}>
                <line x1={PAD.left} x2={width - PAD.right} y1={y(v)} y2={y(v)} stroke={v === lo ? "var(--viz-axis)" : "var(--viz-grid)"} strokeWidth={1} />
                <text x={PAD.left - 6} y={y(v) + 4} textAnchor="end" fontSize={11} fill="var(--viz-muted)" style={{ fontVariantNumeric: "tabular-nums" }}>
                  {format(v)}
                </text>
              </g>
            ))}
          </g>
          {segments.map((d, k) => (
            <g key={k}>
              <path d={`${d} V${y(lo)} H${d.split(" ")[0].slice(1).split(",")[0]} Z`} fill="var(--viz-accent-wash)" />
              <path d={d} fill="none" stroke="var(--viz-accent)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            </g>
          ))}
          {lastIdx >= 0 && <circle cx={x(lastIdx)} cy={y(points[lastIdx].value!)} r={4} fill="var(--viz-accent)" stroke="var(--viz-surface)" strokeWidth={2} />}
          {hover !== null && (
            <>
              <line x1={x(hover)} x2={x(hover)} y1={PAD.top} y2={height - PAD.bottom} stroke="var(--viz-axis)" strokeWidth={1} />
              {points[hover].value !== null && <circle cx={x(hover)} cy={y(points[hover].value!)} r={4} fill="var(--viz-accent)" stroke="var(--viz-surface)" strokeWidth={2} />}
            </>
          )}
          <XLabels labels={points.map((p) => p.date)} x={x} height={height} />
        </svg>
      )}
      {vals.length === 0 && (
        <Text size="xs" c="dimmed" pos="absolute" top={height / 2 - 10} left={PAD.left + 8}>
          No data in this period
        </Text>
      )}
      {hover !== null && points[hover] && (
        <div className="viz-tip" style={{ left: Math.min(x(hover) + 10, width - 130), top: 4 }}>
          <Text size="xs" fw={700}>
            {points[hover].value === null ? "no data" : format(points[hover].value!)}
          </Text>
          <Text size="xs" c="dimmed">
            {shortDate(points[hover].date)}
          </Text>
        </div>
      )}
    </Box>
  );
}

/** Tiny trend line for a stat tile: history in the muted ink, the current point in the accent. */
export function Sparkline({ values, width = 120, height = 32 }: { values: number[]; width?: number; height?: number }) {
  if (values.length < 2) return null;
  const max = Math.max(...values, 1);
  const min = Math.min(...values, 0);
  const x = (i: number) => 2 + ((width - 4) * i) / (values.length - 1);
  const y = (v: number) => 2 + (height - 4) * (1 - (v - min) / (max - min || 1));
  const d = values.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join(" ");
  const last = values.length - 1;
  return (
    <svg width={width} height={height} aria-hidden className="viz">
      <path d={d} fill="none" stroke="var(--viz-muted)" strokeWidth={1.5} strokeLinejoin="round" />
      <circle cx={x(last)} cy={y(values[last])} r={3.5} fill="var(--viz-accent)" stroke="var(--viz-surface)" strokeWidth={2} />
    </svg>
  );
}

/** Horizontal bars, one hue, value at the tip; a bar is the hover target. */
export function HBars({ items, onPick }: { items: { key: string; label: ReactNode; value: number }[]; onPick?: (key: string) => void }) {
  const { ref, width } = useElementSize();
  const max = Math.max(...items.map((i) => i.value), 1);
  if (!items.length)
    return (
      <Text size="sm" c="dimmed">
        Nothing yet
      </Text>
    );
  return (
    <Box ref={ref} className="viz">
      {items.map((it) => (
        <Group
          key={it.key}
          gap={8}
          wrap="nowrap"
          mb={6}
          style={{ cursor: onPick ? "pointer" : undefined }}
          onClick={() => onPick?.(it.key)}
          title={`${it.value}`}
        >
          <Box w={120} style={{ flexShrink: 0 }}>
            {it.label}
          </Box>
          <svg width={Math.max(width - 128 - 40, 20)} height={14} aria-hidden>
            <rect x={0} y={1} height={12} rx={4} width={Math.max((Math.max(width - 168, 20) * it.value) / max, 3)} fill="var(--viz-accent)" />
          </svg>
          <Text size="sm" fw={600} style={{ fontVariantNumeric: "tabular-nums" }}>
            {it.value}
          </Text>
        </Group>
      ))}
    </Box>
  );
}

/** Ratio against a limit: the fill carries severity, the track is a lighter step of the same ramp. */
export function Meter({ value, max, warnAt = 0.75, critAt = 0.9 }: { value: number; max: number; warnAt?: number; critAt?: number }) {
  const ratio = max > 0 ? Math.min(value / max, 1) : 0;
  const color = ratio >= critAt ? "var(--viz-critical)" : ratio >= warnAt ? "var(--viz-warning)" : "var(--viz-accent)";
  return (
    <svg width="100%" height={8} className="viz" preserveAspectRatio="none" viewBox="0 0 100 8" aria-hidden>
      <rect x={0} y={0} width={100} height={8} rx={4} fill="var(--viz-track)" />
      <rect x={0} y={0} width={Math.max(ratio * 100, ratio > 0 ? 3 : 0)} height={8} rx={4} fill={color} />
    </svg>
  );
}

/** Shares of a whole as one thin stacked bar (2px gaps), always with the counts in words beside it. */
export function StateBar({ parts, empty = "none yet" }: { parts: { key: string; label: string; color: string; n: number }[]; empty?: string }) {
  const shown = parts.filter((p) => p.n > 0);
  const total = shown.reduce((a, p) => a + p.n, 0) || 1;
  let x = 0;
  return (
    <Stack gap={4}>
      <svg width="100%" height={8} viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden>
        {shown.map((p) => {
          const w = (100 * p.n) / total;
          const rect = <rect key={p.key} x={x} y={0} width={Math.max(w - 0.8, 0.6)} height={8} rx={1.5} fill={p.color} />;
          x += w;
          return rect;
        })}
      </svg>
      <Text size="xs" c="dimmed">
        {shown.map((p) => `${p.n} ${p.label.toLowerCase()}`).join(" · ") || empty}
      </Text>
    </Stack>
  );
}

/** Signed change vs the previous period; colour = direction × whether up is good, always with an arrow and text. */
export function Delta({ now, before, unit = "", upIsGood = true, digits = 0 }: { now: number | null; before: number | null; unit?: string; upIsGood?: boolean; digits?: number }) {
  if (now === null || before === null) return <Text size="xs" c="dimmed">no previous period to compare</Text>;
  const d = +(now - before).toFixed(digits);
  if (d === 0) return <Text size="xs" c="dimmed">same as previous period</Text>;
  const good = d > 0 === upIsGood;
  const Icon = d > 0 ? IconArrowUpRight : IconArrowDownRight;
  return (
    <Group gap={2} wrap="nowrap">
      <Icon size={14} color={good ? "var(--mantine-color-teal-7)" : "var(--mantine-color-red-7)"} />
      <Text size="xs" c={good ? "teal.7" : "red.7"} fw={600}>
        {d > 0 ? "+" : ""}
        {d}
        {unit}
      </Text>
      <Text size="xs" c="dimmed">
        vs previous period
      </Text>
    </Group>
  );
}
