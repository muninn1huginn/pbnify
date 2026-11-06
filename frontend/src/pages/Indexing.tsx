/**
 * Indexing: is each live site in Google's index. The pages the live release has against the ones Google returns
 * for site:<domain> (DataForSEO), each site's history and pages, and the admins' schedule of the runs.
 */
import { Alert, Anchor, Badge, Button, Card, Checkbox, Chip, Drawer, Group, NumberInput, Progress, SegmentedControl, Select, Stack, Switch, Table, Tabs, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconRefresh, IconSearch } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, put, qs } from "../api";
import BulkBar from "../components/BulkBar";
import { Loading, Pager, ago, fmtDate } from "../components/common";
import { notifyBulk, notifyError, notifyOk } from "../components/notify";
import { useCurrentProject } from "../components/project";

type State = "indexed" | "partial" | "not_indexed" | "failed";
type Check = {
  id: number;
  checked_at: string;
  state: State;
  google_estimate: number | null;
  pages_total: number | null;
  pages_indexed: number;
  found: number;
  depth: number;
  truncated: boolean;
  not_on_site: number;
  other_hosts: number;
  cost_usd: string;
  error: string;
};
type When = { enabled: boolean; weekdays: number[]; hour: number; interval_days: number; max_per_run: number };
type LastRun = { trigger?: "schedule" | "manual"; queued?: number; skipped?: string };
type Schedule = When & { time_zone: string; next_run_at: string | null; last_run_at: string | null; last_run: LastRun };
/** The form: a number field may be empty while it is typed in. */
type Form = Omit<When, "interval_days" | "max_per_run"> & { interval_days: number | ""; max_per_run: number | "" };
type Row = { site: number; domain: string; kind: string; went_live_at: string | null; check: Check | null };
type List = { configured: boolean; schedule: Schedule; can_edit_schedule: boolean; counts: Record<string, number>; count: number; results: Row[] };
type PageRow = { path: string; on_site: boolean; indexed: boolean; first_indexed_at: string | null; last_indexed_at: string | null };
type Detail = { site: number; domain: string; history: Check[]; pages: PageRow[]; not_on_site: string[]; other_hosts: string[] };

const STATES: Record<State, { label: string; color: string }> = {
  indexed: { label: "Indexed", color: "teal" },
  partial: { label: "Partly indexed", color: "yellow" },
  not_indexed: { label: "Not indexed", color: "red" },
  failed: { label: "Check failed", color: "gray" },
};
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function StateBadge({ check }: { check: Check | null }) {
  if (!check) return <Badge variant="light" color="gray">not checked</Badge>;
  const badge = (
    <Badge variant="light" color={STATES[check.state].color}>
      {STATES[check.state].label}
    </Badge>
  );
  return check.error ? <Tooltip label={check.error} multiline maw={380}>{badge}</Tooltip> : badge;
}

const ESTIMATE_HINT = "Google's own rough \"About N results\" for site:, not a count of pages: the pages it returned are under In the index";

/** Google's estimate for site:, marked as one: with no page returned it is noise ("≈1" while nothing is in the
 * index), and results on the domain's subdomains are told apart, as they are not this site. */
function GoogleCount({ check }: { check: Check | null }) {
  if (!check || check.state === "failed" || check.google_estimate === null) return <Text c="dimmed">—</Text>;
  const noise = check.found === 0 && check.google_estimate > 0;
  return (
    <Group gap={4} wrap="nowrap">
      <Tooltip
        label={noise ? `Google returned none of the site's pages: nothing is in the index. ${ESTIMATE_HINT}` : ESTIMATE_HINT}
        multiline
        maw={360}
      >
        <Text size="sm" c={noise ? "dimmed" : undefined} style={{ cursor: "help" }}>
          ≈{check.google_estimate}
        </Text>
      </Tooltip>
      {check.other_hosts > 0 && (
        <Tooltip label="Results on the domain's subdomains: site: returns them too, they are not this site's pages (the site's Not on the site tab lists them)" multiline maw={360}>
          <Text span c="orange" size="xs" style={{ cursor: "help" }}>
            {` · ${check.other_hosts} on subdomains`}
          </Text>
        </Tooltip>
      )}
    </Group>
  );
}

/** Of the site's pages, the ones in the index, with a bar; "—" when Google was not asked (a failed check). */
function Coverage({ check }: { check: Check | null }) {
  if (!check || check.state === "failed") return <Text c="dimmed">—</Text>;
  const total = check.pages_total;
  const pct = total ? Math.round((100 * check.pages_indexed) / total) : null;
  return (
    <Stack gap={2} miw={140}>
      <Text size="sm">
        {check.pages_indexed}
        {pct !== null && <Text span c="dimmed" size="xs">{` · ${pct}%`}</Text>}
        {check.truncated && (
          <Tooltip label={`Google has more than the ${check.depth} results read`}>
            <Text span c="orange" size="xs">{" · cut short"}</Text>
          </Tooltip>
        )}
      </Text>
      {pct !== null && <Progress value={pct} size="xs" color={pct === 100 ? "teal" : pct >= 50 ? "yellow" : "red"} />}
    </Stack>
  );
}

function useCheckNow(site: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<Check>(`/indexing/sites/${site}/check/`),
    onSuccess: (c) => {
      notifyOk(`${c.pages_indexed} pages in Google's index`);
      qc.invalidateQueries({ queryKey: ["indexing"] });
    },
    onError: (e) => {
      notifyError(e);
      qc.invalidateQueries({ queryKey: ["indexing"] });
    },
  });
}

type Many = { queued: number[]; skipped: { id: number; reason: string }[]; estimate_usd: string };
type Chosen = { ids: number[] } | { matching: Record<string, string | number | null> };

/** Checks of the chosen sites now (all of them, or every one the filters show): what it would cost first, then the
 * checks queued; the list fills in as they finish. */
function useCheckMany(onDone: () => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (chosen: Chosen) => {
      const plan = await post<Many>("/indexing/check/", { ...chosen, dry_run: true });
      if (!plan.queued.length) return { ...plan, asked: false };
      const over = plan.skipped.length ? `\n${plan.skipped.length} more are over the DataForSEO budget and are left out.` : "";
      if (!confirm(`Check ${plan.queued.length} site(s) in Google now? Up to $${plan.estimate_usd} of DataForSEO.${over}`)) return null;
      return { ...(await post<Many>("/indexing/check/", chosen)), asked: true };
    },
    onSuccess: (r) => {
      if (!r) return;
      notifyBulk(r.asked ? "Checks queued: the list fills in as they finish" : "Checks queued", r.queued.length, r.skipped);
      if (r.asked) onDone();
      for (const delay of [3000, 10000, 30000]) setTimeout(() => qc.invalidateQueries({ queryKey: ["indexing"] }), delay);
    },
    onError: notifyError,
  });
}

function CheckNow({ site }: { site: number }) {
  const check = useCheckNow(site);
  return (
    <Button size="compact-xs" variant="light" leftSection={<IconRefresh size={13} />} loading={check.isPending} onClick={(e) => (e.stopPropagation(), check.mutate())}>
      Check now
    </Button>
  );
}

function SiteDrawer({ site, onClose }: { site: number; onClose: () => void }) {
  const { data } = useQuery({ queryKey: ["indexing", "site", site], queryFn: () => api<Detail>(`/indexing/sites/${site}/`) });
  const [onlyMissing, setOnlyMissing] = useState(true);
  const pages = (data?.pages ?? []).filter((p) => !onlyMissing || !p.indexed);
  return (
    <Drawer opened onClose={onClose} position="right" size="xl" title={data ? <Title order={4}>{data.domain}</Title> : "…"}>
      {!data ? (
        <Loading />
      ) : (
        <Tabs defaultValue="pages">
          <Tabs.List mb="sm">
            <Tabs.Tab value="pages">Pages ({data.pages.length})</Tabs.Tab>
            <Tabs.Tab value="extra">Not on the site ({data.not_on_site.length + data.other_hosts.length})</Tabs.Tab>
            <Tabs.Tab value="history">History ({data.history.length})</Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value="pages">
            <Group justify="space-between" mb="xs">
              <Text size="sm" c="dimmed">
                {data.pages.length} pages on the site, {data.pages.filter((p) => p.indexed).length} of them in Google's index.
              </Text>
              <Switch size="xs" label="Only the ones not in the index" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.currentTarget.checked)} />
            </Group>
            <Table fz="sm" striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Page</Table.Th>
                  <Table.Th>In the index</Table.Th>
                  <Table.Th>First seen</Table.Th>
                  <Table.Th>Last seen</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {pages.map((p) => (
                  <Table.Tr key={p.path}>
                    <Table.Td>
                      <Anchor href={`https://${data.domain}${p.path}`} target="_blank" rel="noreferrer" size="sm">
                        {p.path}
                      </Anchor>
                    </Table.Td>
                    <Table.Td>{p.indexed ? <Badge color="teal" variant="light">yes</Badge> : <Badge color="red" variant="light">no</Badge>}</Table.Td>
                    <Table.Td>{p.first_indexed_at ? fmtDate(p.first_indexed_at) : "—"}</Table.Td>
                    <Table.Td>{p.last_indexed_at ? ago(p.last_indexed_at) : "never"}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
            {pages.length === 0 && <Text size="sm" c="dimmed" p="sm">{onlyMissing ? "Every page is in the index." : "No pages read yet."}</Text>}
          </Tabs.Panel>
          <Tabs.Panel value="extra">
            <Text size="sm" c="dimmed" mb="xs">
              Addresses Google has that the site does not. On a restored site these are usually the old owner's pages: they answer 404 now and drop out with time.
            </Text>
            <Stack gap={2}>
              {data.not_on_site.map((path) => (
                <Text key={path} size="sm" ff="monospace">
                  {path}
                </Text>
              ))}
            </Stack>
            {data.other_hosts.length > 0 && (
              <>
                <Text size="sm" c="dimmed" mt="md" mb="xs">
                  On the domain's subdomains: site:{data.domain} returns them too. They are not this site's pages (an old owner's subdomain, or one
                  served elsewhere).
                </Text>
                <Stack gap={2}>
                  {data.other_hosts.map((url) => (
                    <Anchor key={url} href={url} target="_blank" rel="noreferrer" size="sm" ff="monospace">
                      {url}
                    </Anchor>
                  ))}
                </Stack>
              </>
            )}
          </Tabs.Panel>
          <Tabs.Panel value="history">
            <Table fz="sm" striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Checked</Table.Th>
                  <Table.Th>State</Table.Th>
                  <Table.Th>On the site</Table.Th>
                  <Table.Th>In the index</Table.Th>
                  <Table.Th>
                  <Tooltip label={ESTIMATE_HINT} multiline maw={320}>
                    <span style={{ cursor: "help" }}>Google's estimate</span>
                  </Tooltip>
                </Table.Th>
                  <Table.Th>Not on the site</Table.Th>
                  <Table.Th>Cost</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.history.map((c) => (
                  <Table.Tr key={c.id}>
                    <Table.Td>{fmtDate(c.checked_at)}</Table.Td>
                    <Table.Td>
                      <StateBadge check={c} />
                    </Table.Td>
                    <Table.Td>{c.pages_total ?? "—"}</Table.Td>
                    <Table.Td>
                      <Coverage check={c} />
                    </Table.Td>
                    <Table.Td>
                      <GoogleCount check={c} />
                    </Table.Td>
                    <Table.Td>{c.not_on_site}</Table.Td>
                    <Table.Td>${Number(c.cost_usd).toFixed(4)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Tabs.Panel>
        </Tabs>
      )}
    </Drawer>
  );
}

const when = ({ enabled, weekdays, hour, interval_days, max_per_run }: When): When => ({ enabled, weekdays, hour, interval_days, max_per_run });

/** A time in the platform's zone, the one the schedule's hour is in: "Mon 26 Oct, 03:00". */
function atPlatform(iso: string, timeZone: string): string {
  return new Date(iso).toLocaleString("en-GB", { timeZone, weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function lastRun(s: Schedule): string {
  if (!s.last_run_at) return "";
  const r = s.last_run;
  const what = r.skipped ?? `${r.queued ?? 0} sites queued`;
  return ` Last run ${ago(s.last_run_at)}${r.trigger === "manual" ? " (by hand)" : ""}: ${what}.`;
}

/** The schedule's own text: what is saved, not what the form has. */
function summary(s: Schedule): string {
  if (!s.enabled) return "Off: sites are checked only on demand.";
  const days = s.weekdays.length === 7 ? "every day" : `on ${s.weekdays.map((d) => DAYS[d]).join(", ")}`;
  const next = s.next_run_at ? ` Next run ${atPlatform(s.next_run_at, s.time_zone)}.` : "";
  return `Runs ${days} at ${String(s.hour).padStart(2, "0")}:00 (${s.time_zone}); each site is checked every ${s.interval_days} days.${next}`;
}

/** Keyed by the saved fields only: a run (new last_run_at) keeps unsaved edits, a save starts from what was saved. */
function ScheduleCard({ schedule, editable, configured }: { schedule: Schedule; editable: boolean; configured: boolean }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<Form>(() => when(schedule));
  const changed = JSON.stringify(form) !== JSON.stringify(when(schedule));
  const valid = form.interval_days !== "" && form.max_per_run !== "" && (!form.enabled || form.weekdays.length > 0);
  const save = useMutation({
    mutationFn: () => put<Schedule>("/indexing/schedule/", form),
    onSuccess: () => (notifyOk("Schedule saved"), qc.invalidateQueries({ queryKey: ["indexing"] })),
    onError: notifyError,
  });
  const run = useMutation({
    mutationFn: () => post<LastRun>("/indexing/run/"),
    onSuccess: (r) => (notifyOk(r.skipped ?? `${r.queued} sites queued`), qc.invalidateQueries({ queryKey: ["indexing"] })),
    onError: notifyError,
  });
  const number = (v: number | string) => (v === "" ? "" : Number(v));
  return (
    <Card withBorder padding="md">
      <Group justify="space-between" mb="xs">
        <Stack gap={0}>
          <Title order={5}>Schedule</Title>
          <Text size="xs" c="dimmed">
            {summary(schedule)}
            {lastRun(schedule)}
          </Text>
        </Stack>
        {editable && (
          <Tooltip label="Checks every due site now; the scheduled run still follows" disabled={!configured}>
            <Button size="xs" variant="light" onClick={() => run.mutate()} loading={run.isPending} disabled={!configured}>
              Run now
            </Button>
          </Tooltip>
        )}
      </Group>
      {editable && (
        <Stack gap="sm">
          <Switch label="Run on a schedule" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.currentTarget.checked })} />
          <Chip.Group multiple value={form.weekdays.map(String)} onChange={(v) => setForm({ ...form, weekdays: v.map(Number).sort((a, b) => a - b) })}>
            <Group gap={6}>
              {DAYS.map((d, i) => (
                <Chip key={d} value={String(i)} size="xs" disabled={!form.enabled}>
                  {d}
                </Chip>
              ))}
            </Group>
          </Chip.Group>
          {form.enabled && form.weekdays.length === 0 && (
            <Text size="xs" c="red">
              Pick a day at least, or switch the schedule off.
            </Text>
          )}
          <Group align="flex-end">
            <Select label="At" description={schedule.time_zone} w={130} disabled={!form.enabled} data={Array.from({ length: 24 }, (_, h) => ({ value: String(h), label: `${String(h).padStart(2, "0")}:00` }))} value={String(form.hour)} onChange={(v) => v && setForm({ ...form, hour: Number(v) })} allowDeselect={false} />
            <NumberInput label="Check each site every" suffix=" days" w={190} min={1} max={365} allowDecimal={false} allowNegative={false} value={form.interval_days} onChange={(v) => setForm({ ...form, interval_days: number(v) })} />
            <NumberInput label="Sites a run, at most" description="0 = all due" w={170} min={0} max={10000} allowDecimal={false} allowNegative={false} value={form.max_per_run} onChange={(v) => setForm({ ...form, max_per_run: number(v) })} />
            <Button onClick={() => save.mutate()} disabled={!changed || !valid} loading={save.isPending}>
              Save
            </Button>
          </Group>
        </Stack>
      )}
    </Card>
  );
}

export default function IndexingPage() {
  const project = useCurrentProject().id;
  const [state, setState] = useState("all");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [allMatching, setAllMatching] = useState(false); // every site the filters show, on every page
  const [debouncedQ] = useDebouncedValue(q, 300);
  const clear = () => (setSelected([]), setAllMatching(false));
  const checkMany = useCheckMany(clear);
  const filters = { project, q: debouncedQ, state: state === "all" ? "" : state };
  const { data } = useQuery({
    queryKey: ["indexing", "list", filters, page],
    queryFn: () => api<List>(`/indexing/${qs({ ...filters, page })}`),
    placeholderData: keepPreviousData,
  });
  if (!data) return <Loading />;
  const c = data.counts;
  const ids = data.results.map((r) => r.site);
  const pageChosen = allMatching || (ids.length > 0 && ids.every((id) => selected.includes(id)));
  const someChosen = !pageChosen && ids.some((id) => selected.includes(id));
  const chosenCount = allMatching ? data.count : selected.length;
  const toggle = (id: number) =>
    allMatching
      ? (setAllMatching(false), setSelected(ids.filter((x) => x !== id))) // out of "all matching": this page, less it
      : setSelected((sel) => (sel.includes(id) ? sel.filter((x) => x !== id) : [...sel, id]));
  const togglePage = () => (pageChosen ? clear() : setSelected((sel) => [...new Set([...sel, ...ids])]));
  const refilter = () => (setPage(1), clear()); // a new filter: what was chosen under the old one is let go
  return (
    <Stack>
      <div>
        <Title order={2}>Indexing</Title>
        <Text c="dimmed" size="sm">
          Which pages of each live site Google has: the pages of the live release against Google's results for site:&lt;domain&gt; (DataForSEO).
        </Text>
      </div>
      {!data.configured && (
        <Alert color="yellow" variant="light">
          DataForSEO is not set up: an admin adds it in <Anchor component={Link} to="/settings">Settings</Anchor>. Until then nothing is checked.
        </Alert>
      )}
      <ScheduleCard key={JSON.stringify(when(data.schedule))} schedule={data.schedule} editable={data.can_edit_schedule} configured={data.configured} />
      <Group justify="space-between">
        <SegmentedControl
          value={state}
          onChange={(v) => (setState(v), refilter())}
          data={[
            { value: "all", label: `All ${c.total}` },
            { value: "indexed", label: `Indexed ${c.indexed}` },
            { value: "partial", label: `Partly ${c.partial}` },
            { value: "not_indexed", label: `Not indexed ${c.not_indexed}` },
            { value: "failed", label: `Failed ${c.failed}` },
            { value: "unchecked", label: `Not checked ${c.unchecked}` },
          ]}
        />
        <TextInput placeholder="Domain" leftSection={<IconSearch size={14} />} value={q} onChange={(e) => (setQ(e.currentTarget.value), refilter())} w={220} />
      </Group>
      <BulkBar count={chosenCount} onClear={clear} note={data.configured ? "Each check is one DataForSEO call: you see the cost before anything is checked; over the budget, the rest are left out." : "DataForSEO is not set up: nothing can be checked."}>
        {pageChosen && !allMatching && data.count > selected.length && (
          <Button size="xs" variant="subtle" onClick={() => setAllMatching(true)}>
            Select all {data.count} matching
          </Button>
        )}
        <Button size="xs" leftSection={<IconRefresh size={14} />} disabled={!data.configured} loading={checkMany.isPending} onClick={() => checkMany.mutate(allMatching ? { matching: filters } : { ids: selected })}>
          Check now ({chosenCount})
        </Button>
      </BulkBar>
      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={760}>
          <Table highlightOnHover verticalSpacing="sm">
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={36}>
                  <Checkbox aria-label="Select all on this page" checked={pageChosen} indeterminate={someChosen} onChange={togglePage} />
                </Table.Th>
                <Table.Th>Site</Table.Th>
                <Table.Th>State</Table.Th>
                <Table.Th>Pages on the site</Table.Th>
                <Table.Th>In Google's index</Table.Th>
                <Table.Th>
                  <Tooltip label={ESTIMATE_HINT} multiline maw={320}>
                    <span style={{ cursor: "help" }}>Google's estimate</span>
                  </Tooltip>
                </Table.Th>
                <Table.Th>Not on the site</Table.Th>
                <Table.Th>Checked</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.results.map((r) => (
                <Table.Tr key={r.site} onClick={() => r.check && setOpen(r.site)} style={{ cursor: r.check ? "pointer" : undefined }} bg={allMatching || selected.includes(r.site) ? "var(--mantine-primary-color-light)" : undefined}>
                  <Table.Td onClick={(e) => e.stopPropagation()}>
                    <Checkbox aria-label={`Select ${r.domain}`} checked={allMatching || selected.includes(r.site)} onChange={() => toggle(r.site)} />
                  </Table.Td>
                  <Table.Td>
                    <Anchor component={Link} to={`/sites/${r.site}`} onClick={(e) => e.stopPropagation()}>
                      {r.domain}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>
                    <StateBadge check={r.check} />
                  </Table.Td>
                  <Table.Td>{r.check?.pages_total ?? "—"}</Table.Td>
                  <Table.Td>
                    <Coverage check={r.check} />
                  </Table.Td>
                  <Table.Td>
                    <GoogleCount check={r.check} />
                  </Table.Td>
                  <Table.Td>{r.check ? r.check.not_on_site : "—"}</Table.Td>
                  <Table.Td>{r.check ? ago(r.check.checked_at) : "never"}</Table.Td>
                  <Table.Td>{data.configured && <CheckNow site={r.site} />}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
        {data.results.length === 0 && (
          <Text c="dimmed" size="sm" p="md">
            No live sites match.
          </Text>
        )}
      </Card>
      <Pager count={data.count} page={page} onChange={setPage} />
      {open !== null && <SiteDrawer site={open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}
