/**
 * Internal Linking: links between a site's own pages. A run reads the live release (nothing is fetched), reports
 * what is wrong with its links and proposes new ones from words the pages already have; an approved proposal is
 * put into the page as a Content revision (a draft, unless the site's settings publish), and a run can be rolled
 * back. No AI is called. The same tabs, for one site, on its page.
 */
import { Alert, Anchor, Badge, Button, Card, Checkbox, Code, Group, Modal, MultiSelect, NumberInput, Select, SegmentedControl, SimpleGrid, Stack, Switch, Table, Tabs, Text, TextInput, Textarea, Title, Tooltip } from "@mantine/core";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api, patch, post, qs } from "../../api";
import { Pager, ago, fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { SiteSearchSelect } from "../redirects/shared";

type Issue = { code: string; severity: "error" | "warning" | "info"; message: string; count: number; pages: string[]; target?: string };
type Run = {
  id: number;
  kind: "analyze" | "suggest" | "auto" | "apply" | "rollback";
  dry_run: boolean;
  status: "running" | "done" | "failed" | "cancelled";
  job: number | null;
  job_status: string | null;
  release: string;
  stats: Record<string, number>;
  error: string;
  by: string;
  rolled_back: number | null;
  created_at: string;
  finished_at: string | null;
  summary: Record<string, unknown>;
  issues?: Issue[];
  result?: { pages?: { path: string; error: string; revision?: number | null; links?: { target: string; anchor?: string; error?: string }[] }[] } & Record<string, unknown>;
};
type Status = "proposed" | "approved" | "rejected" | "applied" | "failed" | "rolled_back";
type Suggestion = {
  id: number;
  source: string;
  target: string;
  anchor: string;
  anchor_type: string;
  context: string;
  score: number;
  signals: Record<string, number>;
  reasons: string[];
  warnings: string[];
  status: Status;
  error: string;
  decided_by: string;
  live: boolean;
};
type Settings = {
  enabled: boolean;
  mode: "analyze" | "suggest" | "auto";
  max_links_per_run: number;
  max_links_per_source: number;
  max_links_per_target: number;
  max_content_links: number;
  min_score: number;
  auto_min_score: number;
  weights: Record<string, number>;
  anchor_types: string[];
  anchor_repeat_share: number;
  include_paths: string[];
  exclude_paths: string[];
  page_types: string[];
  strip_query: string[];
  min_inbound: number;
  max_outbound: number;
  max_depth: number;
  link_noindex: boolean;
  rescan_hours: number;
  schedule_hours: number;
  publish: "draft" | "publish";
  ai_enabled: boolean;
  ai_max_calls_per_run: number;
  ai_max_cost_per_run: string;
  ai_max_tokens_per_call: number;
  ai_batch_size: number;
  ai_cache_enabled: boolean;
  ai_fallback_only: boolean;
  can_edit_ai: boolean;
  anchor_choices: string[];
  signals: string[];
};
type Overview = {
  domain: string;
  pages: number;
  links: number;
  orphans: number;
  broken: number;
  suggestions: Record<Status, number>;
  last_run: Run | null;
  last_scan: Run | null;
  ai: { enabled: boolean; calls: number; cost_usd: string };
  settings: Settings;
};
type PageRow = { path: string; title: string; h1: string; page_type: string; inbound: number; content_inbound: number; outbound: number; content_outbound: number; depth: number | null; words: number; noindex: boolean; canonical: string; in_sitemap: boolean; editable: boolean };
type GraphNode = { id: string; title: string; inbound: number; depth: number | null; orphan: boolean };
type Graph = { nodes: GraphNode[]; edges: { source: string; target: string; content: boolean }[]; total: number };
type Edge = { page: string; anchor: string; in_content: boolean; status: number | null; hops: number; final: string; rel: string; count: number };

const SEVERITY = { error: "red", warning: "orange", info: "blue" } as const;
const STATUS_COLOR: Record<Status, string> = { proposed: "blue", approved: "indigo", rejected: "gray", applied: "teal", failed: "red", rolled_back: "gray" };
const KIND_LABEL: Record<Run["kind"], string> = { analyze: "Analyze", suggest: "Suggest", auto: "Auto", apply: "Apply", rollback: "Rollback" };
const ISSUE_FILTERS = [
  { value: "", label: "All pages" },
  { value: "orphan", label: "No inbound links" },
  { value: "menu_only", label: "Only menus link to it" },
  { value: "low_inbound", label: "Few inbound links" },
  { value: "many_outbound", label: "Too many links on it" },
  { value: "deep", label: "Deep or unreachable" },
  { value: "noindex", label: "noindex" },
];

const key = (siteId: number, ...rest: unknown[]) => ["interlinking", siteId, ...rest];

function useRun(siteId: number) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { kind: Run["kind"]; dry_run?: boolean; full?: boolean; ids?: number[]; undo?: number }) => post<Run>("/interlinking/runs/", { site: siteId, ...body }),
    onSuccess: (r) => (notifyOk(`${KIND_LABEL[r.kind]} run #${r.id}: ${r.status}`), qc.invalidateQueries({ queryKey: ["interlinking", siteId] })),
    onError: notifyError,
  });
}

/** The words of the sentence with the anchor marked: text only, never the page's markup. */
function InContext({ context, anchor }: { context: string; anchor: string }) {
  const at = context.toLowerCase().indexOf(anchor.toLowerCase());
  if (at < 0) return <Text size="xs">{context}</Text>;
  return (
    <Text size="xs">
      {context.slice(0, at)}
      <Text span fw={700} td="underline" c="blue">
        {context.slice(at, at + anchor.length)}
      </Text>
      {context.slice(at + anchor.length)}
    </Text>
  );
}

function RunBar({ siteId, settings }: { siteId: number; settings: Settings }) {
  const run = useRun(siteId);
  const [full, setFull] = useState(false);
  const [dry, setDry] = useState(true);
  const allowed = { analyze: true, suggest: settings.mode !== "analyze", auto: settings.mode === "auto" };
  return (
    <Group gap="xs" align="center">
      <Button variant="light" disabled={!settings.enabled} loading={run.isPending} onClick={() => run.mutate({ kind: "analyze", full })}>
        Analyze
      </Button>
      <Button disabled={!settings.enabled || !allowed.suggest} loading={run.isPending} onClick={() => run.mutate({ kind: "suggest", full })}>
        Suggest links
      </Button>
      {allowed.auto && (
        <Button color="grape" disabled={!settings.enabled} loading={run.isPending} onClick={() => run.mutate({ kind: "auto", full, dry_run: dry })}>
          Auto {dry ? "(dry run)" : ""}
        </Button>
      )}
      <Switch size="xs" label="Read every page again" checked={full} onChange={(e) => setFull(e.currentTarget.checked)} />
      {allowed.auto && <Switch size="xs" label="Dry run" checked={dry} onChange={(e) => setDry(e.currentTarget.checked)} />}
    </Group>
  );
}

function OverviewPanel({ data }: { data: Overview }) {
  const issues = data.last_scan?.issues ?? [];
  const tile = (label: string, value: number | string, color?: string) => (
    <Card withBorder padding="sm">
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text fw={700} size="xl" c={color}>
        {value}
      </Text>
    </Card>
  );
  const s = data.suggestions;
  return (
    <Stack>
      <SimpleGrid cols={{ base: 2, sm: 4 }}>
        {tile("Pages scanned", data.pages)}
        {tile("Internal links", data.links)}
        {tile("Pages without inbound links", data.orphans, data.orphans ? "orange" : undefined)}
        {tile("Broken links", data.broken, data.broken ? "red" : undefined)}
        {tile("Proposed", s.proposed)}
        {tile("Approved / applied", `${s.approved} / ${s.applied}`)}
        {tile("Rejected", s.rejected)}
        {tile("AI calls", data.ai.enabled ? `${data.ai.calls} ($${data.ai.cost_usd})` : "off")}
      </SimpleGrid>
      {data.last_run && (
        <Text size="sm" c="dimmed">
          Last run: {KIND_LABEL[data.last_run.kind]} #{data.last_run.id}, {data.last_run.status} {ago(data.last_run.created_at)}
          {data.last_run.error && ` — ${data.last_run.error}`}
        </Text>
      )}
      {!data.last_scan ? (
        <Alert variant="light">Not scanned yet: Analyze reads the site's live release (no request goes to the site).</Alert>
      ) : (
        <Card withBorder padding="sm">
          <Text fw={600} mb="xs">
            Problems in release {data.last_scan.release} ({fmtDate(data.last_scan.created_at)})
          </Text>
          {issues.length === 0 && <Text size="sm">Nothing found.</Text>}
          <Stack gap={6}>
            {issues.map((i, n) => (
              <Group key={n} gap="xs" wrap="nowrap" align="flex-start">
                <Badge color={SEVERITY[i.severity]} variant="light" miw={70}>
                  {i.severity}
                </Badge>
                <div>
                  <Text size="sm">
                    {i.message} {i.count > 1 && <Text span c="dimmed">({i.count})</Text>}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {i.pages.join(", ")}
                    {i.count > i.pages.length && " …"}
                  </Text>
                </div>
              </Group>
            ))}
          </Stack>
        </Card>
      )}
    </Stack>
  );
}

function EditModal({ s, onClose }: { s: Suggestion; onClose: () => void }) {
  const qc = useQueryClient();
  const [anchor, setAnchor] = useState(s.anchor);
  const [target, setTarget] = useState(s.target);
  const save = useMutation({
    mutationFn: () => patch<Suggestion>(`/interlinking/suggestions/${s.id}/`, { ...(anchor !== s.anchor ? { anchor } : {}), ...(target !== s.target ? { target } : {}) }),
    onSuccess: () => (notifyOk("Proposal changed"), qc.invalidateQueries({ queryKey: ["interlinking"] }), onClose()),
    onError: notifyError,
  });
  return (
    <Modal opened onClose={onClose} title="Edit the proposal" size="lg">
      <Stack>
        <TextInput label="Target page" description="Another page of the last scan: its score and anchor are found again" value={target} onChange={(e) => setTarget(e.currentTarget.value)} />
        <TextInput label="Anchor" description={`Words ${s.source} already has, in a place that may take a link`} value={anchor} onChange={(e) => setAnchor(e.currentTarget.value)} />
        <Group justify="flex-end">
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={anchor === s.anchor && target === s.target}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function PreviewModal({ s, onClose }: { s: Suggestion; onClose: () => void }) {
  const { data, error, isLoading } = useQuery({ queryKey: ["interlinking", "preview", s.id], queryFn: () => api<{ before?: string; after?: string; already?: boolean }>(`/interlinking/suggestions/${s.id}/preview/`) });
  // the whole page is a build for an AI site: made only when asked for
  const page = useMutation({
    mutationFn: () => api<{ url: string | null }>(`/interlinking/suggestions/${s.id}/page-preview/`),
    onSuccess: (r) => (r.url ? window.open(r.url, "_blank", "noopener") : notifyError(new Error("The site has no preview yet"))),
    onError: notifyError,
  });
  return (
    <Modal opened onClose={onClose} title={`${s.source} → ${s.target}`} size="xl">
      {isLoading && <Text size="sm">Reading the page…</Text>}
      {error && <Alert color="red">{(error as Error).message}</Alert>}
      {data?.already && <Alert>The page links to the target already.</Alert>}
      {data?.before !== undefined && (
        <Stack>
          <Text size="sm" fw={600}>
            Before
          </Text>
          <Code block>{data.before}</Code>
          <Text size="sm" fw={600}>
            After (only the link is added)
          </Text>
          <Code block>{data.after}</Code>
          <Group>
            <Button variant="light" loading={page.isPending} onClick={() => page.mutate()}>
              Open the whole page with the link
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

function SuggestionsPanel({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<string>("proposed");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [chosen, setChosen] = useState<number[]>([]);
  const [editing, setEditing] = useState<Suggestion | null>(null);
  const [previewing, setPreviewing] = useState<Suggestion | null>(null);
  const [dry, setDry] = useState(false);
  const params = { site: siteId, status: status === "all" ? undefined : status, q: q || undefined, page };
  const { data } = useQuery({ queryKey: key(siteId, "suggestions", params), queryFn: () => api<{ count: number; results: Suggestion[] }>(`/interlinking/suggestions/${qs(params)}`), placeholderData: keepPreviousData, refetchInterval: 10_000 });
  const decide = useMutation({
    mutationFn: ({ ids, action }: { ids: number[]; action: string }) => post<{ changed: number }>("/interlinking/suggestions/bulk/", { ids, action }),
    onSuccess: (r) => (notifyOk(`${r.changed} changed`), setChosen([]), qc.invalidateQueries({ queryKey: ["interlinking", siteId] })),
    onError: notifyError,
  });
  const run = useRun(siteId);
  const rows = data?.results ?? [];
  const all = rows.length > 0 && rows.every((r) => chosen.includes(r.id));
  return (
    <Stack>
      <Group justify="space-between">
        <Group>
          <SegmentedControl value={status} onChange={(v) => (setStatus(v), setPage(1), setChosen([]))} data={["proposed", "approved", "applied", "rejected", "failed", "rolled_back", "all"].map((v) => ({ value: v, label: v.replace("_", " ") }))} />
          <TextInput placeholder="A page or an anchor" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} />
        </Group>
        <Group gap="xs">
          <Button variant="light" disabled={!chosen.length} onClick={() => decide.mutate({ ids: chosen, action: "approve" })}>
            Approve {chosen.length || ""}
          </Button>
          <Button variant="light" color="gray" disabled={!chosen.length} onClick={() => decide.mutate({ ids: chosen, action: "reject" })}>
            Reject
          </Button>
          <Switch size="xs" label="Dry run" checked={dry} onChange={(e) => setDry(e.currentTarget.checked)} />
          <Button loading={run.isPending} onClick={() => run.mutate({ kind: "apply", dry_run: dry, ids: status === "approved" && chosen.length ? chosen : undefined })}>
            Apply approved
          </Button>
        </Group>
      </Group>
      <Text size="xs" c="dimmed">
        Applying puts each link into its page as a Content revision: a draft until it is published (from Content, or by the run when the site's settings say so).
      </Text>
      <Table.ScrollContainer minWidth={900}>
        <Table striped verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>
                <Checkbox checked={all} onChange={() => setChosen(all ? [] : rows.map((r) => r.id))} />
              </Table.Th>
              <Table.Th>From → to</Table.Th>
              <Table.Th>Anchor in its sentence</Table.Th>
              <Table.Th>Score</Table.Th>
              <Table.Th>Why</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((s) => (
              <Table.Tr key={s.id}>
                <Table.Td>
                  <Checkbox checked={chosen.includes(s.id)} onChange={() => setChosen((c) => (c.includes(s.id) ? c.filter((x) => x !== s.id) : [...c, s.id]))} />
                </Table.Td>
                <Table.Td>
                  <Text size="sm">{s.source}</Text>
                  <Text size="sm" c="blue">
                    → {s.target}
                  </Text>
                </Table.Td>
                <Table.Td maw={420}>
                  <Group gap={4} mb={2}>
                    <Badge size="xs" variant="outline">
                      {s.anchor_type}
                    </Badge>
                    <Text size="sm" fw={600}>
                      {s.anchor}
                    </Text>
                  </Group>
                  <InContext context={s.context} anchor={s.anchor} />
                </Table.Td>
                <Table.Td>
                  <Tooltip label={Object.entries(s.signals).map(([k, v]) => `${k}: ${v.toFixed(3)}`).join("\n")} multiline style={{ whiteSpace: "pre-line" }}>
                    <Badge variant="light">{s.score.toFixed(2)}</Badge>
                  </Tooltip>
                </Table.Td>
                <Table.Td maw={260}>
                  <Text size="xs">{s.reasons.join("; ")}</Text>
                  {s.warnings.map((w) => (
                    <Text key={w} size="xs" c="orange">
                      ! {w}
                    </Text>
                  ))}
                  {s.error && (
                    <Text size="xs" c="red">
                      {s.error}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Badge color={STATUS_COLOR[s.status]} variant="light">
                    {s.status.replace("_", " ")}
                  </Badge>
                  {s.live && (
                    <Badge ml={4} color="teal" variant="dot">
                      live
                    </Badge>
                  )}
                </Table.Td>
                <Table.Td>
                  <Group gap={4} wrap="nowrap">
                    {["proposed", "approved", "failed"].includes(s.status) && (
                      <>
                        <Button size="compact-xs" variant="subtle" onClick={() => setPreviewing(s)}>
                          Preview
                        </Button>
                        <Button size="compact-xs" variant="subtle" onClick={() => setEditing(s)}>
                          Edit
                        </Button>
                      </>
                    )}
                    {s.status !== "approved" && s.status !== "applied" && (
                      <Button size="compact-xs" variant="subtle" onClick={() => decide.mutate({ ids: [s.id], action: "approve" })}>
                        Approve
                      </Button>
                    )}
                    {["proposed", "approved", "failed"].includes(s.status) && (
                      <Button size="compact-xs" variant="subtle" color="gray" onClick={() => decide.mutate({ ids: [s.id], action: "reject" })}>
                        Reject
                      </Button>
                    )}
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {data && data.count === 0 && <Text c="dimmed">Nothing here. Suggest links to find some.</Text>}
      {data && <Pager count={data.count} page={page} onChange={setPage} size={100} />}
      {editing && <EditModal s={editing} onClose={() => setEditing(null)} />}
      {previewing && <PreviewModal s={previewing} onClose={() => setPreviewing(null)} />}
    </Stack>
  );
}

function PageLinksModal({ siteId, path, onClose }: { siteId: number; path: string; onClose: () => void }) {
  const { data } = useQuery({ queryKey: key(siteId, "page-links", path), queryFn: () => api<{ title: string; out: Edge[]; in: Edge[] }>(`/interlinking/page-links/${qs({ site: siteId, path })}`) });
  const list = (edges: Edge[]) => (
    <Table verticalSpacing={2}>
      <Table.Tbody>
        {edges.map((e, i) => (
          <Table.Tr key={i}>
            <Table.Td>
              <Text size="xs">{e.page}</Text>
            </Table.Td>
            <Table.Td>
              <Text size="xs" c="dimmed">
                {e.anchor || "—"}
              </Text>
            </Table.Td>
            <Table.Td>
              <Badge size="xs" variant="light" color={e.in_content ? "teal" : "gray"}>
                {e.in_content ? "text" : "menu"}
              </Badge>
            </Table.Td>
            <Table.Td>
              <Badge size="xs" color={e.status === 200 ? "gray" : e.status === 404 || !e.final ? "red" : "orange"} variant="outline">
                {e.status ?? "?"}
                {e.hops > 1 ? ` ×${e.hops}` : ""}
              </Badge>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
  return (
    <Modal opened onClose={onClose} title={`${path} ${data?.title ? `— ${data.title}` : ""}`} size="xl">
      {data && (
        <SimpleGrid cols={{ base: 1, md: 2 }}>
          <div>
            <Text fw={600} size="sm">
              Links on it ({data.out.length})
            </Text>
            {list(data.out)}
          </div>
          <div>
            <Text fw={600} size="sm">
              Pages linking to it ({data.in.length})
            </Text>
            {list(data.in)}
          </div>
        </SimpleGrid>
      )}
    </Modal>
  );
}

function PagesPanel({ siteId }: { siteId: number }) {
  const [issue, setIssue] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const params = { site: siteId, issue: issue || undefined, q: q || undefined, page };
  const { data } = useQuery({ queryKey: key(siteId, "pages", params), queryFn: () => api<{ count: number; results: PageRow[] }>(`/interlinking/pages/${qs(params)}`), placeholderData: keepPreviousData });
  return (
    <Stack>
      <Group>
        <Select data={ISSUE_FILTERS} value={issue} onChange={(v) => (setIssue(v ?? ""), setPage(1))} w={240} />
        <TextInput placeholder="A path or a title" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} />
      </Group>
      <Table.ScrollContainer minWidth={800}>
        <Table striped verticalSpacing={4} highlightOnHover>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Page</Table.Th>
              <Table.Th>Type</Table.Th>
              <Table.Th>In (text)</Table.Th>
              <Table.Th>Out (text)</Table.Th>
              <Table.Th>Clicks from home</Table.Th>
              <Table.Th>Words</Table.Th>
              <Table.Th>Notes</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(data?.results ?? []).map((p) => (
              <Table.Tr key={p.path} style={{ cursor: "pointer" }} onClick={() => setOpen(p.path)}>
                <Table.Td>
                  <Text size="sm">{p.path}</Text>
                  <Text size="xs" c="dimmed" lineClamp={1}>
                    {p.title}
                  </Text>
                </Table.Td>
                <Table.Td>{p.page_type}</Table.Td>
                <Table.Td c={p.inbound === 0 && p.path !== "/" ? "orange" : undefined}>
                  {p.inbound} ({p.content_inbound})
                </Table.Td>
                <Table.Td>
                  {p.outbound} ({p.content_outbound})
                </Table.Td>
                <Table.Td>{p.depth ?? <Text span c="orange">unreachable</Text>}</Table.Td>
                <Table.Td>{p.words}</Table.Td>
                <Table.Td>
                  <Group gap={4}>
                    {p.noindex && <Badge size="xs">noindex</Badge>}
                    {p.canonical && <Badge size="xs">canonical {p.canonical}</Badge>}
                    {!p.in_sitemap && <Badge size="xs" color="gray">not in sitemap</Badge>}
                    {!p.editable && <Badge size="xs" color="gray">read only</Badge>}
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {data && <Pager count={data.count} page={page} onChange={setPage} size={100} />}
      {open && <PageLinksModal siteId={siteId} path={open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}

/** The most linked pages by their distance from the home page (a column a click), links among them as lines. */
function GraphPanel({ siteId }: { siteId: number }) {
  const { data } = useQuery({ queryKey: key(siteId, "graph"), queryFn: () => api<Graph>(`/interlinking/graph/${qs({ site: siteId })}`) });
  const [open, setOpen] = useState<string | null>(null);
  const [textOnly, setTextOnly] = useState(true);
  const layout = useMemo(() => {
    const cols = new Map<number, GraphNode[]>();
    for (const n of data?.nodes ?? []) {
      const c = n.depth ?? -1;
      cols.set(c, [...(cols.get(c) ?? []), n]);
    }
    const order = [...cols.keys()].sort((a, b) => (a < 0 ? 1 : b < 0 ? -1 : a - b));
    const at = new Map<string, { x: number; y: number }>();
    order.forEach((c, i) => cols.get(c)!.forEach((n, j) => at.set(n.id, { x: 90 + i * 220, y: 30 + j * 26 })));
    const height = Math.max(120, ...[...cols.values()].map((v) => 40 + v.length * 26));
    return { at, order, width: 180 + order.length * 220, height };
  }, [data]);
  if (!data) return null;
  if (!data.nodes.length) return <Alert variant="light">Not scanned yet.</Alert>;
  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm" c="dimmed">
          {data.nodes.length} of {data.total} pages (the most linked), by clicks from the home page; the last column cannot be reached from it. Click a page for its links.
        </Text>
        <Switch size="xs" label="Links in the text only" checked={textOnly} onChange={(e) => setTextOnly(e.currentTarget.checked)} />
      </Group>
      <div style={{ overflow: "auto", border: "1px solid var(--mantine-color-default-border)", borderRadius: 8, maxHeight: 640 }}>
        <svg width={layout.width} height={layout.height} role="img" aria-label="Internal links">
          {data.edges
            .filter((e) => !textOnly || e.content)
            .map((e, i) => {
              const a = layout.at.get(e.source);
              const b = layout.at.get(e.target);
              return a && b ? <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={e.content ? "var(--mantine-color-blue-4)" : "var(--mantine-color-gray-4)"} strokeOpacity={0.5} /> : null;
            })}
          {data.nodes.map((n) => {
            const p = layout.at.get(n.id)!;
            return (
              <g key={n.id} onClick={() => setOpen(n.id)} style={{ cursor: "pointer" }}>
                <circle cx={p.x} cy={p.y} r={5 + Math.min(6, n.inbound / 3)} fill={n.orphan ? "var(--mantine-color-orange-6)" : n.depth === null ? "var(--mantine-color-red-6)" : "var(--mantine-color-blue-6)"} />
                <text x={p.x + 12} y={p.y + 4} fontSize={11} fill="var(--mantine-color-text)">
                  {n.id.length > 26 ? `${n.id.slice(0, 25)}…` : n.id}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
      {open && <PageLinksModal siteId={siteId} path={open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}

function HistoryPanel({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: key(siteId, "runs"), queryFn: () => api<{ count: number; results: Run[] }>(`/interlinking/runs/${qs({ site: siteId })}`), refetchInterval: 5_000 });
  const run = useRun(siteId);
  const cancel = useMutation({
    mutationFn: (id: number) => post(`/interlinking/runs/${id}/cancel/`),
    onSuccess: () => (notifyOk("Cancelled"), qc.invalidateQueries({ queryKey: ["interlinking", siteId] })),
    onError: notifyError,
  });
  const [open, setOpen] = useState<number | null>(null);
  const detail = useQuery({ queryKey: key(siteId, "run", open), queryFn: () => api<Run>(`/interlinking/runs/${open}/`), enabled: open !== null });
  return (
    <Stack>
      <Table striped verticalSpacing={4}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Run</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th>What it did</Table.Th>
            <Table.Th>By</Table.Th>
            <Table.Th>When</Table.Th>
            <Table.Th />
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {(data?.results ?? []).map((r) => (
            <Table.Tr key={r.id}>
              <Table.Td>
                <Anchor size="sm" onClick={() => setOpen(r.id)}>
                  #{r.id} {KIND_LABEL[r.kind]}
                </Anchor>{" "}
                {r.dry_run && <Badge size="xs">dry run</Badge>}
                {r.rolled_back && <Text size="xs" c="dimmed">undoes #{r.rolled_back}</Text>}
              </Table.Td>
              <Table.Td>
                <Badge color={r.status === "done" ? "teal" : r.status === "failed" ? "red" : r.status === "cancelled" ? "gray" : "blue"} variant="light">
                  {r.status}
                </Badge>
                {r.job && (
                  <Anchor component={Link} to={`/jobs/${r.job}`} size="xs" ml={6}>
                    job
                  </Anchor>
                )}
              </Table.Td>
              <Table.Td maw={420}>
                <Text size="xs">
                  {Object.entries(r.summary)
                    .filter(([, v]) => typeof v === "number" || typeof v === "boolean")
                    .map(([k, v]) => `${k}: ${v}`)
                    .join(", ")}
                  {r.stats.pages !== undefined && ` · ${r.stats.pages} pages, ${r.stats.links} links, ${r.stats.errors} errors, ${r.stats.warnings} warnings`}
                </Text>
                {r.error && (
                  <Text size="xs" c="red">
                    {r.error}
                  </Text>
                )}
              </Table.Td>
              <Table.Td>{r.by || "system"}</Table.Td>
              <Table.Td>{ago(r.created_at)}</Table.Td>
              <Table.Td>
                {r.status === "running" && (
                  <Button size="compact-xs" variant="subtle" color="red" onClick={() => cancel.mutate(r.id)}>
                    Cancel
                  </Button>
                )}
                {r.status === "done" && !r.dry_run && (r.kind === "apply" || r.kind === "auto") && Number(r.summary.applied ?? 0) > 0 && (
                  <Button size="compact-xs" variant="subtle" color="orange" loading={run.isPending} onClick={() => window.confirm(`Take the links of run #${r.id} out of their pages?`) && run.mutate({ kind: "rollback", undo: r.id })}>
                    Roll back
                  </Button>
                )}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      <Modal opened={open !== null} onClose={() => setOpen(null)} title={`Run #${open}`} size="xl">
        {detail.data && (
          <Stack gap="xs">
            {(detail.data.result?.pages ?? []).map((p) => (
              <Card key={p.path} withBorder padding="xs">
                <Text size="sm" fw={600}>
                  {p.path} {p.revision ? <Text span size="xs" c="dimmed">revision {p.revision}</Text> : null}
                </Text>
                {p.error && (
                  <Text size="xs" c="red">
                    {p.error}
                  </Text>
                )}
                {(p.links ?? []).map((l, i) => (
                  <Text key={i} size="xs" c={l.error ? "red" : undefined}>
                    → {l.target} {l.anchor && `“${l.anchor}”`} {l.error}
                  </Text>
                ))}
              </Card>
            ))}
            {!detail.data.result?.pages?.length && <Code block>{JSON.stringify(detail.data.summary, null, 1)}</Code>}
          </Stack>
        )}
      </Modal>
    </Stack>
  );
}

const lines = (v: string) => v.split("\n").map((x) => x.trim()).filter(Boolean);

function SettingsPanel({ siteId, settings }: { siteId: number; settings: Settings }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<Settings>(settings);
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => setForm((f) => ({ ...f, [k]: v }));
  const save = useMutation({
    mutationFn: () => {
      // what the server says about the form (not settings), and the AI fields unless this user may set them
      const readOnly = new Set(["can_edit_ai", "anchor_choices", "signals", "site"]);
      const sent = Object.fromEntries(Object.entries(form).filter(([k]) => !readOnly.has(k) && (form.can_edit_ai || !k.startsWith("ai_"))));
      return patch<Settings>(`/interlinking/settings/${siteId}/`, sent);
    },
    onSuccess: (s) => (setForm(s), notifyOk("Settings saved"), qc.invalidateQueries({ queryKey: ["interlinking", siteId] })),
    onError: notifyError,
  });
  const num = (k: keyof Settings, label: string, opts: { min?: number; max?: number; step?: number; decimalScale?: number } = {}) => (
    <NumberInput label={label} value={form[k] as number} onChange={(v) => set(k, Number(v) as never)} min={opts.min ?? 0} max={opts.max} step={opts.step} decimalScale={opts.decimalScale} />
  );
  return (
    <Stack maw={900}>
      <Group>
        <Switch label="Internal linking on for this site" checked={form.enabled} onChange={(e) => set("enabled", e.currentTarget.checked)} />
        <Select label="Mode" w={300} value={form.mode} onChange={(v) => set("mode", (v ?? "suggest") as Settings["mode"])} data={[{ value: "analyze", label: "Analyze: report only" }, { value: "suggest", label: "Suggest: proposals wait for approval" }, { value: "auto", label: "Auto: safe proposals applied" }]} />
        <Select label="After applying" w={340} value={form.publish} onChange={(v) => set("publish", (v ?? "draft") as Settings["publish"])} data={[{ value: "draft", label: "Leave drafts (published from Content)" }, { value: "publish", label: "Publish (only with the publish right)" }]} />
      </Group>
      <SimpleGrid cols={{ base: 2, md: 4 }}>
        {num("max_links_per_run", "New links a run")}
        {num("max_links_per_source", "New links a page gets")}
        {num("max_links_per_target", "New links to a page")}
        {num("max_content_links", "A page with this many text links gets none")}
        {num("min_score", "Minimum score", { max: 1, step: 0.05, decimalScale: 2 })}
        {num("auto_min_score", "Auto: minimum score", { max: 1, step: 0.05, decimalScale: 2 })}
        {num("anchor_repeat_share", "Warn when one anchor is this share", { max: 1, step: 0.05, decimalScale: 2 })}
        {num("rescan_hours", "Parse an unchanged page again after (hours)")}
        {num("schedule_hours", "A run in this mode every (hours; 0: off)")}
        {num("min_inbound", "Report pages with fewer inbound links")}
        {num("max_outbound", "Report pages with more links")}
        {num("max_depth", "Report pages deeper than (clicks)")}
      </SimpleGrid>
      <Card withBorder padding="sm">
        <Text size="sm" fw={600} mb={4}>
          Signal weights (normalised to 1)
        </Text>
        <SimpleGrid cols={{ base: 2, md: 5 }}>
          {form.signals.map((k) => (
            <NumberInput key={k} label={k} value={form.weights[k] ?? 0} min={0} step={0.05} decimalScale={2} onChange={(v) => set("weights", { ...form.weights, [k]: Number(v) })} />
          ))}
        </SimpleGrid>
      </Card>
      <MultiSelect label="Anchor types, in order of preference" data={form.anchor_choices.filter((a) => a !== "custom")} value={form.anchor_types} onChange={(v) => set("anchor_types", v)} />
      <SimpleGrid cols={{ base: 1, md: 3 }}>
        <Textarea label="Only these paths (one prefix a line; empty: all)" autosize minRows={3} value={form.include_paths.join("\n")} onChange={(e) => set("include_paths", lines(e.currentTarget.value))} />
        <Textarea label="Never these paths" autosize minRows={3} value={form.exclude_paths.join("\n")} onChange={(e) => set("exclude_paths", lines(e.currentTarget.value))} />
        <Textarea label="Query parameters that make no new page (a prefix ends with _)" autosize minRows={3} value={form.strip_query.join("\n")} onChange={(e) => set("strip_query", lines(e.currentTarget.value))} />
      </SimpleGrid>
      <Group>
        <TextInput label="Page types linked (comma separated; empty: all)" w={360} value={form.page_types.join(", ")} onChange={(e) => set("page_types", e.currentTarget.value.split(",").map((x) => x.trim()).filter(Boolean))} />
        <Switch label="Propose links to noindex pages" checked={form.link_noindex} onChange={(e) => set("link_noindex", e.currentTarget.checked)} />
      </Group>
      <Card withBorder padding="sm">
        <Text size="sm" fw={600}>
          AI fallback
        </Text>
        <Text size="xs" c="dimmed" mb="xs">
          Not used by any run yet: links are found without a language model. Off, with a budget of zero calls; admins set it.
        </Text>
        <Group>
          <Switch label="Enabled" disabled={!form.can_edit_ai} checked={form.ai_enabled} onChange={(e) => set("ai_enabled", e.currentTarget.checked)} />
          <NumberInput label="Calls a run" w={130} disabled={!form.can_edit_ai} value={form.ai_max_calls_per_run} min={0} onChange={(v) => set("ai_max_calls_per_run", Number(v))} />
          <TextInput label="Cost a run, $" w={130} disabled={!form.can_edit_ai} value={form.ai_max_cost_per_run} onChange={(e) => set("ai_max_cost_per_run", e.currentTarget.value)} />
          <NumberInput label="Tokens a call" w={130} disabled={!form.can_edit_ai} value={form.ai_max_tokens_per_call} min={0} onChange={(v) => set("ai_max_tokens_per_call", Number(v))} />
        </Group>
      </Card>
      <Group>
        <Button onClick={() => save.mutate()} loading={save.isPending}>
          Save settings
        </Button>
      </Group>
    </Stack>
  );
}

export function SiteInterlinking({ siteId }: { siteId: number }) {
  const { data } = useQuery({ queryKey: key(siteId, "overview"), queryFn: () => api<Overview>(`/interlinking/overview/${qs({ site: siteId })}`), refetchInterval: 10_000 });
  if (!data) return null;
  return (
    <Stack>
      <RunBar siteId={siteId} settings={data.settings} />
      <Tabs defaultValue="overview" keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="overview">Overview</Tabs.Tab>
          <Tabs.Tab value="suggestions">Suggestions {data.suggestions.proposed ? <Badge size="xs" ml={4}>{data.suggestions.proposed}</Badge> : null}</Tabs.Tab>
          <Tabs.Tab value="pages">Pages</Tabs.Tab>
          <Tabs.Tab value="graph">Graph</Tabs.Tab>
          <Tabs.Tab value="history">History</Tabs.Tab>
          <Tabs.Tab value="settings">Settings</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="overview" pt="md">
          <OverviewPanel data={data} />
        </Tabs.Panel>
        <Tabs.Panel value="suggestions" pt="md">
          <SuggestionsPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="pages" pt="md">
          <PagesPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="graph" pt="md">
          <GraphPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="history" pt="md">
          <HistoryPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="settings" pt="md">
          <SettingsPanel siteId={siteId} settings={data.settings} />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

export default function InterlinkingPage() {
  const [site, setSite] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const { data } = useQuery({
    queryKey: ["interlinking", "sites", page],
    queryFn: () => api<{ sites: { site: number; domain: string; pages: number; orphans: number }[]; count: number; page: number; page_size: number }>(`/interlinking/overview/${qs({ page })}`),
    enabled: !site,
    placeholderData: keepPreviousData,
  });
  return (
    <Stack>
      <Group justify="space-between" align="flex-end" wrap="nowrap">
        <div>
          <Title order={2}>Internal Linking</Title>
          <Text c="dimmed" size="sm" maw={820}>
            Links between a site's own pages, proposed from words its pages already have and put in as Content revisions. No AI is used.
          </Text>
        </div>
        <SiteSearchSelect value={site} onChange={setSite} label="Site" w={280} />
      </Group>
      {site ? (
        <SiteInterlinking siteId={Number(site)} />
      ) : (
        <Stack gap="sm">
          <Alert variant="light">The sites scanned so far. Choose one, here or above, to analyze it, see its proposals or change its settings.</Alert>
          <Table striped highlightOnHover verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Site</Table.Th>
                <Table.Th>Pages</Table.Th>
                <Table.Th>Without inbound links</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {(data?.sites ?? []).map((s) => (
                <Table.Tr key={s.site} style={{ cursor: "pointer" }} onClick={() => setSite(String(s.site))}>
                  <Table.Td>{s.domain}</Table.Td>
                  <Table.Td>{s.pages}</Table.Td>
                  <Table.Td c={s.orphans ? "orange" : undefined}>{s.orphans}</Table.Td>
                </Table.Tr>
              ))}
              {data && !data.sites.length && (
                <Table.Tr>
                  <Table.Td colSpan={3} c="dimmed">
                    No site scanned yet: choose a live site above and Analyze it.
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
          {data && data.count > data.page_size && <Pager count={data.count} page={data.page} onChange={setPage} size={data.page_size} />}
        </Stack>
      )}
    </Stack>
  );
}
