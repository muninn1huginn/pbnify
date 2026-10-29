import {
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Checkbox,
  Code,
  Group,
  Modal,
  MultiSelect,
  NumberInput,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  Tabs,
  Text,
  Textarea,
  TextInput,
  Title,
  Tooltip,
  ActionIcon,
} from "@mantine/core";
import { IconPencil, IconPlus, IconShieldCheck, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import {
  api,
  patch,
  post,
  type ApplyResult,
  type CrawlerAction,
  type CrawlerChange,
  type CrawlerOverview,
  type CrawlerRule,
  type Experiment,
  type ExperimentEnvironment,
  type ExperimentResults,
  type ExperimentVariant,
  type Page,
  type Rollout,
  type VariantMetrics,
} from "../api";
import { Loading, StatusBadge, fmtDate, labelOf } from "../components/common";
import { CsvButton } from "../components/Export";
import { notifyOk } from "../components/notify";
import { GatesTab } from "./crawler/Gates";
import { NetworkRules } from "./crawler/NetworkRules";
import { SetForSites } from "./crawler/SetForSites";
import { SitesMultiSelect } from "./crawler/SiteSelect";
import SourcesTab from "./crawler/Sources";
import TemplatesTab from "./crawler/Templates";
import {
  ACTION_COLORS,
  ACTIONS,
  ActionBadge,
  QueryState,
  actionLabel,
  actionsFor,
  sourceGroups,
  templatesFor,
  useInvalidate,
  useOverview,
  useRules,
  useSources,
  useTemplates,
} from "./crawler/shared";
import type { CsvColumn } from "../lib/csv";

// --- CSV --------------------------------------------------------------------------------------
const RULE_CSV: CsvColumn<CrawlerRule>[] = [
  { label: "Client", value: (r) => r.name },
  { label: "Category", value: (r) => r.category },
  { label: "Pattern", value: (r) => r.pattern },
  { label: "Match", value: (r) => r.match },
  { label: "Action", value: (r) => r.action },
  { label: "Enabled", value: (r) => r.enabled },
  { label: "Retry-After s", value: (r) => r.retry_after },
  { label: "Rate events", value: (r) => r.rate_events },
  { label: "Rate window s", value: (r) => r.rate_window },
  { label: "Site overrides", value: (r) => r.sites_overridden },
  { label: "Sample user agent", value: (r) => r.sample_user_agent },
  { label: "Notes", value: (r) => r.notes },
  { label: "Updated", value: (r) => r.updated_at },
];
type ApplyRow = { rollout: Rollout; site: string; res: ApplyResult };
const APPLY_CSV: CsvColumn<ApplyRow>[] = [
  { label: "Apply #", value: (a) => a.rollout.id },
  { label: "Reason", value: (a) => a.rollout.reason },
  { label: "Apply status", value: (a) => a.rollout.status },
  { label: "By", value: (a) => a.rollout.created_by ?? "system" },
  { label: "Started", value: (a) => a.rollout.created_at },
  { label: "Site", value: (a) => a.res.domain ?? a.site },
  { label: "OK", value: (a) => a.res.ok },
  { label: "Rolled back", value: (a) => a.res.rolled_back },
  { label: "Validated", value: (a) => a.res.validated },
  { label: "Skipped", value: (a) => a.res.skipped },
  { label: "Error", value: (a) => a.res.error },
  { label: "Warnings", value: (a) => a.res.warnings?.join("; ") },
  { label: "At", value: (a) => a.res.at },
];
type VariantRow = ExperimentResults["variants"][number];
const variantCsv = (scope: "test" | "all"): CsvColumn<VariantRow>[] => [
  { label: "Variant", value: (v) => v.key },
  { label: "Name", value: (v) => v.name },
  { label: "Action", value: (v) => v.action },
  { label: "Weight", value: (v) => v.weight },
  { label: "Sites", value: (v) => v.sites.join("; ") },
  { label: "Samples", value: (v) => v.samples },
  { label: "Traffic", value: () => (scope === "test" ? "test clients" : "all") },
  { label: "Requests", value: (v) => v[scope].requests },
  { label: "Statuses", value: (v) => Object.entries(v[scope].statuses).map(([k, n]) => `${k}:${n}`).join("; ") },
  { label: "P50 ms", value: (v) => v[scope].p50_ms },
  { label: "P95 ms", value: (v) => v[scope].p95_ms },
  { label: "False blocks", value: (v) => v[scope].false_blocks },
  { label: "Search engines blocked", value: (v) => v[scope].search_engines_blocked },
  { label: "Repeats", value: (v) => v[scope].repeats },
  { label: "Repeat rate", value: (v) => v[scope].repeat_rate },
  { label: "Server CPU %", value: (v) => v.server.cpu_pct },
  { label: "Server RAM %", value: (v) => v.server.ram_pct },
  { label: "Caddy RSS MB", value: (v) => v.server.caddy_rss_mb },
  { label: "Caddy CPU %", value: (v) => v.server.caddy_cpu_pct },
  { label: "Template", value: (v) => v.template?.name },
  { label: "Probes checked", value: (v) => v.probes.checked },
  { label: "Probes as expected", value: (v) => v.probes.ok },
  { label: "Pages checked", value: (v) => v.probes.template_checked },
  { label: "Pages exact", value: (v) => v.probes.template_ok },
];
const CHANGE_CSV: CsvColumn<CrawlerChange>[] = [
  { label: "When", value: (c) => c.at },
  { label: "Who", value: (c) => c.actor },
  { label: "What", value: (c) => c.action },
  { label: "Object", value: (c) => c.object },
  { label: "Details", value: (c) => JSON.stringify(c.details) },
];

// --- rules ------------------------------------------------------------------------------------
const EMPTY_RULE: Partial<CrawlerRule> = {
  name: "",
  category: "custom",
  pattern: "",
  match: "contains",
  action: "log",
  enabled: false,
  retry_after: 3600,
  rate_events: 60,
  rate_window: 60,
  sample_user_agent: "",
  notes: "",
};

function RuleModal({ rule, onClose, overview }: { rule: Partial<CrawlerRule> | null; onClose: () => void; overview: CrawlerOverview }) {
  const invalidate = useInvalidate();
  const [form, setForm] = useState<Partial<CrawlerRule>>(rule ?? EMPTY_RULE);
  const set = (k: keyof CrawlerRule, v: unknown) => setForm((f) => ({ ...f, [k]: v }));
  const save = useMutation({
    mutationFn: () => (form.id ? patch(`/crawler/rules/${form.id}/`, form) : post("/crawler/rules/", form)),
    onSuccess: () => (notifyOk("Saved. Apply to send it to the servers."), invalidate(), onClose()),
  });
  const searchEngine = form.category === "search_engines";
  return (
    <Modal opened onClose={onClose} title={form.id ? `Rule: ${rule?.name}` : "New rule"} size="lg">
      <Stack>
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <TextInput label="Name" value={form.name} onChange={(e) => set("name", e.currentTarget.value)} required />
          <Select label="Category" data={overview.categories} value={form.category} allowDeselect={false} onChange={(v) => set("category", v)} />
        </SimpleGrid>
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <TextInput
            label="User-Agent pattern"
            description="Case-insensitive"
            value={form.pattern}
            onChange={(e) => set("pattern", e.currentTarget.value)}
            required
            ff="monospace"
          />
          <Select label="Match" data={overview.matches} value={form.match} allowDeselect={false} onChange={(v) => set("match", v)} />
        </SimpleGrid>
        <Select
          label="Action"
          description={searchEngine ? "Search engines can only be allowed or logged" : undefined}
          data={actionsFor(form.category)}
          value={form.action}
          allowDeselect={false}
          onChange={(v) => set("action", v)}
        />
        {form.action === "unavailable" && (
          <NumberInput label="Retry-After, s" description="sent with the 503" min={1} value={form.retry_after} onChange={(v) => set("retry_after", Number(v))} />
        )}
        {form.action === "throttle" && (
          <SimpleGrid cols={3}>
            <NumberInput label="Retry-After, s" min={1} value={form.retry_after} onChange={(v) => set("retry_after", Number(v))} />
            <NumberInput label="Requests" description="with rate_limit plugin" min={1} value={form.rate_events} onChange={(v) => set("rate_events", Number(v))} />
            <NumberInput label="Per seconds" description="per client address" min={1} value={form.rate_window} onChange={(v) => set("rate_window", Number(v))} />
          </SimpleGrid>
        )}
        <TextInput
          label="Sample User-Agent"
          description="A real UA of this client: after an apply the site is probed with it to confirm the rule works"
          value={form.sample_user_agent}
          onChange={(e) => set("sample_user_agent", e.currentTarget.value)}
          ff="monospace"
        />
        <Textarea label="Notes" autosize minRows={2} value={form.notes} onChange={(e) => set("notes", e.currentTarget.value)} />
        <Switch
          label="Enabled for every site"
          description="Off: the rule acts only on sites that set it themselves, or in an experiment"
          checked={form.enabled}
          onChange={(e) => set("enabled", e.currentTarget.checked)}
        />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!form.name?.trim() || !form.pattern?.trim()}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function ApplyBar({ overview }: { overview: CrawlerOverview }) {
  const invalidate = useInvalidate();
  const [batch, setBatch] = useState<number>(10);
  const apply = useMutation({
    mutationFn: () => post<Rollout>("/crawler/apply/", { batch_size: batch }),
    onSuccess: (r) => (notifyOk(`Rollout #${r.id}: ${r.status}`), invalidate()),
  });
  const count = overview.pending_count;
  const shown = overview.pending_sample.slice(0, 8);
  if (!count)
    return (
      <Alert color="teal" variant="light" icon={<IconShieldCheck size={18} />}>
        Every deployed site ({overview.deployed_count}) has the current policy.
      </Alert>
    );
  return (
    <Alert color="yellow" variant="light" title={`${count} site${count === 1 ? "" : "s"} not up to date`}>
      <Stack gap="xs">
        <Text size="sm">
          {shown.map((s) => s.domain).join(", ")}
          {count > shown.length ? ` and ${count - shown.length} more` : ""}. An apply goes server by server: one canary server first, then waves of servers in parallel. Each server gets all its sites' snippets at once,
          one <Code>caddy validate</Code> and one reload; each site is then checked over HTTP as a visitor and as a search engine, and a site that fails gets its
          previous config back. The first failure stops the rollout.
        </Text>
        <Group align="end">
          <NumberInput label="Servers per wave" min={1} max={100} w={140} value={batch} onChange={(v) => setBatch(Number(v) || 1)} />
          <Button onClick={() => apply.mutate()} loading={apply.isPending}>
            Apply to {count} site{count === 1 ? "" : "s"}
          </Button>
        </Group>
      </Stack>
    </Alert>
  );
}

function Rules({ overview }: { overview: CrawlerOverview }) {
  const rules = useRules();
  const invalidate = useInvalidate();
  const [category, setCategory] = useState("all");
  const [editing, setEditing] = useState<Partial<CrawlerRule> | null>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const [settingSites, setSettingSites] = useState(false);
  const update = useMutation({
    mutationFn: ({ id, ...body }: Partial<CrawlerRule> & { id: number }) => patch(`/crawler/rules/${id}/`, body),
    onSuccess: invalidate,
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/crawler/rules/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Rule deleted"), invalidate()),
  });
  const bulk = useMutation({
    mutationFn: (body: { enabled?: boolean; action?: CrawlerAction }) => post<{ updated: number }>("/crawler/rules/bulk/", { ids: picked, ...body }),
    onSuccess: (r) => (notifyOk(`${r.updated} rules changed`), setPicked([]), invalidate()),
  });
  if (!rules.data) return <Loading />;
  const shown = rules.data.filter((r) => category === "all" || r.category === category);
  const toggle = (id: number) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <Stack>
      <NetworkRules />
      <Text fw={600}>By User-Agent</Text>
      <Group justify="space-between">
        <SegmentedControl
          value={category}
          onChange={setCategory}
          data={[{ value: "all", label: "All" }, ...overview.categories]}
          size="xs"
          style={{ overflowX: "auto", maxWidth: "100%" }}
        />
        <Group gap="xs">
          <CsvButton name="crawler-rules" columns={RULE_CSV} rows={shown} />
          <Button leftSection={<IconPlus size={16} />} onClick={() => setEditing(EMPTY_RULE)}>
            Add rule
          </Button>
        </Group>
      </Group>
      {settingSites && (
        <SetForSites rules={rules.data.filter((r) => picked.includes(r.id))} opened onClose={() => setSettingSites(false)} onDone={() => setPicked([])} />
      )}
      {picked.length > 0 && (
        <Card withBorder py="xs">
          <Group>
            <Text size="sm">{picked.length} selected</Text>
            <Button size="xs" variant="light" onClick={() => bulk.mutate({ enabled: true })}>
              Enable
            </Button>
            <Button size="xs" variant="light" color="gray" onClick={() => bulk.mutate({ enabled: false })}>
              Disable
            </Button>
            <Select size="xs" placeholder="Set action…" data={ACTIONS} value={null} onChange={(v) => v && bulk.mutate({ action: v as CrawlerAction })} w={220} />
            <Button size="xs" variant="light" color="violet" onClick={() => setSettingSites(true)}>
              Set for sites…
            </Button>
            <Button size="xs" variant="subtle" onClick={() => setPicked([])}>
              Clear
            </Button>
          </Group>
        </Card>
      )}
      <Table.ScrollContainer minWidth={760}>
        <Table striped highlightOnHover verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th w={32}>
                <Checkbox
                  checked={shown.length > 0 && shown.every((r) => picked.includes(r.id))}
                  onChange={(e) => setPicked(e.currentTarget.checked ? shown.map((r) => r.id) : [])}
                  aria-label="Select all"
                />
              </Table.Th>
              <Table.Th>Client</Table.Th>
              <Table.Th>Category</Table.Th>
              <Table.Th>Pattern</Table.Th>
              <Table.Th>Action</Table.Th>
              <Table.Th>On</Table.Th>
              <Table.Th>Site overrides</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {shown.map((r) => {
              return (
                <Table.Tr key={r.id}>
                  <Table.Td>
                    <Checkbox checked={picked.includes(r.id)} onChange={() => toggle(r.id)} aria-label={`Select ${r.name}`} />
                  </Table.Td>
                  <Table.Td fw={500}>{r.name}</Table.Td>
                  <Table.Td>
                    <Text size="sm" c="dimmed">
                      {labelOf(overview.categories, r.category)}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Code>{r.pattern}</Code>
                    {r.match === "regex" && (
                      <Badge size="xs" ml={4} variant="outline">
                        regex
                      </Badge>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <Select
                      size="xs"
                      w={200}
                      data={actionsFor(r.category)}
                      value={r.action}
                      allowDeselect={false}
                      onChange={(v) => v && update.mutate({ id: r.id, action: v as CrawlerAction })}
                    />
                  </Table.Td>
                  <Table.Td>
                    <Switch checked={r.enabled} onChange={(e) => update.mutate({ id: r.id, enabled: e.currentTarget.checked })} aria-label="Enabled" />
                  </Table.Td>
                  <Table.Td>{r.sites_overridden || "—"}</Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap">
                      <ActionIcon variant="subtle" onClick={() => setEditing(r)} aria-label="Edit">
                        <IconPencil size={16} />
                      </ActionIcon>
                      <ActionIcon
                        variant="subtle"
                        color="red"
                        aria-label="Delete"
                        onClick={() => window.confirm(`Delete the rule ${r.name}?`) && remove.mutate(r.id)}
                      >
                        <IconTrash size={16} />
                      </ActionIcon>
                    </Group>
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {editing && <RuleModal rule={editing} onClose={() => setEditing(null)} overview={overview} />}
    </Stack>
  );
}

// --- rollouts ---------------------------------------------------------------------------------
function Rollouts() {
  const rollouts = useQuery({
    queryKey: ["crawler-rollouts"],
    queryFn: () => api<Page<Rollout>>("/crawler/rollouts/"),
    refetchInterval: (q) => (q.state.data?.results.some((r) => r.status === "pending" || r.status === "running") ? 3000 : false),
  });
  const [open, setOpen] = useState<number | null>(null);
  if (!rollouts.data) return <Loading />;
  if (!rollouts.data.results.length) return <Text c="dimmed">No applies yet.</Text>;
  const perSite = rollouts.data.results.flatMap((r) => Object.entries(r.results).map(([site, res]) => ({ rollout: r, site, res })));
  return (
    <Stack gap="xs">
      <Group justify="flex-end">
        <CsvButton name="crawler-applies" columns={APPLY_CSV} rows={perSite} label="CSV, one row per site" />
      </Group>
    <Table.ScrollContainer minWidth={640}>
      <Table verticalSpacing="xs">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>#</Table.Th>
            <Table.Th>Reason</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th>Sites</Table.Th>
            <Table.Th>By</Table.Th>
            <Table.Th>Started</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rollouts.data.results.map((r) => (
            <Fragment key={r.id}>
              <Table.Tr onClick={() => setOpen(open === r.id ? null : r.id)} style={{ cursor: "pointer" }}>
                <Table.Td>{r.id}</Table.Td>
                <Table.Td>{r.reason}</Table.Td>
                <Table.Td>
                  <StatusBadge value={r.status === "halted" ? "failed" : r.status} label={r.status} />
                </Table.Td>
                <Table.Td>
                  {r.done}/{r.site_ids.length}
                  {r.failed > 0 && (
                    <Text span c="red" size="sm">
                      {" "}
                      · {r.failed} failed
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>{r.created_by ?? "system"}</Table.Td>
                <Table.Td>{fmtDate(r.created_at)}</Table.Td>
              </Table.Tr>
              {open === r.id && (
                <Table.Tr>
                  <Table.Td colSpan={6}>
                    <Stack gap={4}>
                      {Object.entries(r.results).map(([id, res]) => (
                        <Group key={id} gap="xs" wrap="nowrap" align="start">
                          <StatusBadge value={res.ok ? "done" : "failed"} label={res.ok ? "ok" : res.rolled_back ? "rolled back" : "failed"} />
                          <Anchor component={Link} to={`/sites/${id}`} size="sm">
                            {res.domain ?? `site ${id}`}
                          </Anchor>
                          <Text size="xs" c="dimmed">
                            {res.skipped ?? (res.validated ? "caddy validate ✓" : res.ok ? "reload checked the config" : "")}
                          </Text>
                          {res.error && (
                            <Text size="xs" c="red">
                              {res.error}
                            </Text>
                          )}
                          {res.warnings?.map((w) => (
                            <Text key={w} size="xs" c="orange">
                              {w}
                            </Text>
                          ))}
                          {res.probes?.map((c) => (
                            <Tooltip key={c.name} label={c.error ?? `${c.ua}${c.ms != null ? ` · ${c.ms} ms` : ""}`} multiline maw={420}>
                              <Badge size="xs" variant="light" color={c.ok ? "teal" : "orange"}>
                                {c.name}: {c.got ?? "—"}
                                {c.template ? ` · ${c.template_ok ? "page ✓" : "page ✗"}` : ""}
                              </Badge>
                            </Tooltip>
                          ))}
                        </Group>
                      ))}
                      {Object.keys(r.results).length < r.site_ids.length && (
                        <Text size="xs" c="dimmed">
                          {r.site_ids.length - Object.keys(r.results).length} site(s) {r.status === "halted" ? "left untouched" : "waiting"}
                        </Text>
                      )}
                    </Stack>
                  </Table.Td>
                </Table.Tr>
              )}
            </Fragment>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
    </Stack>
  );
}

// --- experiments ------------------------------------------------------------------------------
const DEFAULT_VARIANTS: ExperimentVariant[] = [
  { key: "A", name: "Allow + logging", action: "log", weight: 1 },
  { key: "B", name: "Rate limiting", action: "throttle", weight: 1 },
  { key: "C", name: "403", action: "forbid", weight: 1 },
];

const ENVIRONMENT_HELP: Record<ExperimentEnvironment, string> = {
  controlled: "The variants answer only requests from the test sources; every other client gets the site's ordinary policy.",
  sandbox: "Test servers only (no real visitors): the whole cycle without touching a live site.",
  all_traffic: "Every client matching the test rules gets the variant, as experiments did before test sources.",
};

function ExperimentModal({ onClose, overview }: { onClose: () => void; overview: CrawlerOverview }) {
  const rules = useRules();
  const sources = useSources();
  const templates = useTemplates();
  const invalidate = useInvalidate();
  const [name, setName] = useState("");
  const [hypothesis, setHypothesis] = useState("");
  const [environment, setEnvironment] = useState<ExperimentEnvironment>("controlled");
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [ruleIds, setRuleIds] = useState<string[]>([]);
  const [siteIds, setSiteIds] = useState<string[]>([]);
  const [variants, setVariants] = useState<ExperimentVariant[]>(DEFAULT_VARIANTS);
  const create = useMutation({
    mutationFn: () =>
      post("/crawler/experiments/", {
        name,
        hypothesis,
        environment,
        sources: environment === "controlled" ? sourceIds.map(Number) : [],
        rules: ruleIds.map(Number),
        sites: siteIds.map(Number),
        variants,
      }),
    onSuccess: () => (notifyOk("Experiment saved as a draft"), invalidate(), onClose()),
  });
  // a variant's page must be for the status its action answers with: a new action drops a page that no longer fits
  const setVariant = (i: number, patchV: Partial<ExperimentVariant>) =>
    setVariants((vs) =>
      vs.map((v, j) => {
        if (j !== i) return v;
        const next = { ...v, ...patchV };
        const fits = templatesFor(templates.data, overview, next.action).some((t) => t.id === next.template);
        return fits ? next : { ...next, template: null };
      }),
    );
  const enabledSources = (sources.data ?? []).filter((s) => s.enabled);
  const groups = sourceGroups(enabledSources);
  const addGroup = (g: string) => setSourceIds((ids) => [...new Set([...ids, ...enabledSources.filter((s) => s.group === g).map((s) => String(s.id))])]);
  const needsSources = environment === "controlled" && sourceIds.length === 0;
  return (
    <Modal opened onClose={onClose} title="New experiment" size="xl">
      <Stack>
        <TextInput label="Name" value={name} onChange={(e) => setName(e.currentTarget.value)} required />
        <Textarea label="Hypothesis" autosize minRows={2} value={hypothesis} onChange={(e) => setHypothesis(e.currentTarget.value)} />
        <div>
          <Text fw={500} size="sm" mb={4}>
            Environment
          </Text>
          <SegmentedControl
            value={environment}
            onChange={(v) => setEnvironment(v as ExperimentEnvironment)}
            data={overview.environments.map((e) => ({ value: e.value, label: e.label.split(":")[0] }))}
          />
          <Text size="xs" c={environment === "all_traffic" ? "orange.7" : "dimmed"} mt={4}>
            {ENVIRONMENT_HELP[environment]}
          </Text>
        </div>
        {environment === "controlled" && groups.length > 0 && (
          <Group gap="xs" align="center">
            <Text size="sm">Add a whole group:</Text>
            {groups.map(([g, n]) => (
              <Button key={g} size="compact-xs" variant="light" onClick={() => addGroup(g)}>
                {g} ({n.enabled})
              </Button>
            ))}
          </Group>
        )}
        {environment === "controlled" && (
          <MultiSelect
            label="Test sources"
            description={
              enabledSources.length
                ? "Addresses you control (Network Sources). Add the platform's own address to check the pages after each apply."
                : "No enabled sources yet: add them on the Network Sources tab"
            }
            data={enabledSources.map((s) => ({ value: String(s.id), label: `${s.name} · ${s.cidr}${s.group ? ` · ${s.group}` : ""}` }))}
            value={sourceIds}
            onChange={setSourceIds}
            searchable
            required
          />
        )}
        <MultiSelect
          label="Test clients"
          description="The only rules the variants change; search engines cannot be tested"
          data={(rules.data ?? []).filter((r) => r.category !== "search_engines").map((r) => ({ value: String(r.id), label: r.name }))}
          value={ruleIds}
          onChange={setRuleIds}
          searchable
        />
        <SitesMultiSelect
          label="Sites"
          description="A controlled group of deployed sites, split between the variants by a recorded seed"
          value={siteIds}
          onChange={setSiteIds}
        />
        <Text fw={500} size="sm">
          Variants
        </Text>
        {variants.map((v, i) => (
          <Group key={i} wrap="nowrap" align="end">
            <TextInput label={i === 0 ? "Key" : undefined} w={60} value={v.key} onChange={(e) => setVariant(i, { key: e.currentTarget.value })} />
            <TextInput label={i === 0 ? "Name" : undefined} style={{ flex: 1 }} value={v.name} onChange={(e) => setVariant(i, { name: e.currentTarget.value })} />
            <Select
              label={i === 0 ? "HTTP action" : undefined}
              w={210}
              data={ACTIONS}
              value={v.action}
              allowDeselect={false}
              onChange={(a) => a && setVariant(i, { action: a as CrawlerAction })}
            />
            <Select
              label={i === 0 ? "Response template" : undefined}
              w={200}
              placeholder={overview.action_statuses[v.action] ? "Status default" : "— (site answers)"}
              disabled={!overview.action_statuses[v.action]}
              clearable
              data={templatesFor(templates.data, overview, v.action).map((t) => ({ value: String(t.id), label: t.name }))}
              value={v.template ? String(v.template) : null}
              onChange={(t) => setVariant(i, { template: t ? Number(t) : null })}
            />
            <NumberInput label={i === 0 ? "Weight" : undefined} w={80} min={1} value={v.weight} onChange={(w) => setVariant(i, { weight: Number(w) || 1 })} />
            <ActionIcon variant="subtle" color="red" disabled={variants.length <= 2} onClick={() => setVariants((vs) => vs.filter((_, j) => j !== i))} aria-label="Remove">
              <IconTrash size={16} />
            </ActionIcon>
          </Group>
        ))}
        <Button
          variant="subtle"
          w="fit-content"
          leftSection={<IconPlus size={16} />}
          onClick={() => setVariants((vs) => [...vs, { key: String.fromCharCode(65 + vs.length), name: "", action: "log", weight: 1 }])}
        >
          Variant
        </Button>
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => create.mutate()} loading={create.isPending} disabled={!name.trim() || !ruleIds.length || siteIds.length < variants.length || needsSources}>
            Save draft
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function pct(n: number | null) {
  return n === null ? "—" : `${(n * 100).toFixed(1)}%`;
}

function MetricsRows({ label, m }: { label: string; m: VariantMetrics }) {
  return (
    <>
      <Table.Td>{m.requests}</Table.Td>
      <Table.Td>
        {Object.entries(m.statuses)
          .map(([code, n]) => `${code}: ${n}`)
          .join(" · ") || "—"}
      </Table.Td>
      <Table.Td>{m.p50_ms ?? "—"}</Table.Td>
      <Table.Td>{m.p95_ms ?? "—"}</Table.Td>
      <Table.Td c={m.false_blocks ? "red" : undefined} title={label}>
        {m.false_blocks}
        {m.search_engines_blocked > 0 && ` (${m.search_engines_blocked} search engine)`}
      </Table.Td>
      <Table.Td>{pct(m.repeat_rate)}</Table.Td>
    </>
  );
}

/** The answers checked at each collection: the policy's status, and for templated ones the exact page. */
function ProbeSummary({ v }: { v: ExperimentResults["variants"][number] }) {
  const p = v.probes;
  const page = v.template?.name ?? "status default";
  if (!p.checked)
    return (
      <Tooltip label="Checked on real servers at each collection (test servers have no HTTP to probe)">
        <Text size="sm" c="dimmed">
          —
        </Text>
      </Tooltip>
    );
  const bad = p.ok < p.checked;
  return (
    <Tooltip label={bad ? p.failures.join("\n") : `Page: ${page}`} multiline maw={420} style={{ whiteSpace: "pre-line" }}>
      <Text size="sm" c={bad ? "red" : undefined}>
        {p.ok}/{p.checked} as expected
        {p.template_checked > 0 && (
          <Text span size="xs" c={p.template_ok < p.template_checked ? "red" : "dimmed"}>
            {" "}
            · page {p.template_ok}/{p.template_checked}
          </Text>
        )}
      </Text>
    </Tooltip>
  );
}

function ExperimentResultsView({ exp }: { exp: Experiment }) {
  const invalidate = useInvalidate();
  const res = useQuery({ queryKey: ["crawler-experiments", exp.id, "results"], queryFn: () => api<ExperimentResults>(`/crawler/experiments/${exp.id}/results/`) });
  const collect = useMutation({
    mutationFn: () => post<{ samples: number }>(`/crawler/experiments/${exp.id}/collect/`),
    onSuccess: (r) => (notifyOk(`${r.samples} samples collected`), invalidate()),
  });
  const [scope, setScope] = useState<"test" | "all">("test");
  if (!res.data) return <Loading />;
  return (
    <Stack>
      <Group justify="space-between">
        <SegmentedControl
          size="xs"
          value={scope}
          onChange={(v) => setScope(v as "test" | "all")}
          data={[
            { value: "test", label: "Test clients" },
            { value: "all", label: "All traffic" },
          ]}
        />
        <Group gap="xs">
          <CsvButton name={`experiment-${exp.id}-${scope}`} columns={variantCsv(scope)} rows={res.data.variants} />
          {exp.status === "running" && (
            <Button size="xs" variant="light" onClick={() => collect.mutate()} loading={collect.isPending}>
              Collect now
            </Button>
          )}
        </Group>
      </Group>
      <Table.ScrollContainer minWidth={900}>
        <Table verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Variant</Table.Th>
              <Table.Th>Sites</Table.Th>
              <Table.Th>Requests</Table.Th>
              <Table.Th>Statuses</Table.Th>
              <Table.Th>P50, ms</Table.Th>
              <Table.Th>P95, ms</Table.Th>
              <Table.Th>False blocks</Table.Th>
              <Table.Th>Repeats</Table.Th>
              <Table.Th>CPU / RAM</Table.Th>
              <Table.Th>Caddy RSS</Table.Th>
              <Table.Th>Page shown</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {res.data.variants.map((v) => (
              <Table.Tr key={v.key}>
                <Table.Td>
                  <Group gap={6} wrap="nowrap">
                    <Text fw={600}>{v.key}</Text>
                    <ActionBadge action={v.action} />
                  </Group>
                  {v.name && (
                    <Text size="xs" c="dimmed">
                      {v.name}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Tooltip label={v.sites.join(", ") || "none"} multiline maw={360}>
                    <Text size="sm">
                      {v.sites.length} · {v.samples} samples
                    </Text>
                  </Tooltip>
                </Table.Td>
                <MetricsRows label={scope} m={v[scope]} />
                <Table.Td>
                  {v.server.cpu_pct ?? "—"}% / {v.server.ram_pct ?? "—"}%
                </Table.Td>
                <Table.Td>{v.server.caddy_rss_mb === null ? "—" : `${v.server.caddy_rss_mb} MB`}</Table.Td>
                <Table.Td>
                  <ProbeSummary v={v} />
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Text size="xs" c="dimmed">
        Every variant is read from Caddy access logs in the same collection pass and measured by the same code. False blocks: 403/410/429/503 to a client the policy
        does not answer so (404/500 also happen on their own). Page shown: answers probed on real servers, the status and the exact template page. Repeats: the same client, User-Agent and URL again within 10 minutes. CPU is load average per core on the sites' servers.
      </Text>
      {res.data.assignments.length > 0 && (
        <Text size="xs" c="dimmed">
          Split (seed <Code>{res.data.seed}</Code>):{" "}
          {res.data.assignments.map((a) => `${a.site} → ${a.variant} (bucket ${a.bucket})`).join(" · ")}
        </Text>
      )}
    </Stack>
  );
}

function Experiments({ overview }: { overview: CrawlerOverview }) {
  const invalidate = useInvalidate();
  const exps = useQuery({ queryKey: ["crawler-experiments"], queryFn: () => api<Page<Experiment>>("/crawler/experiments/") });
  const rules = useRules();
  const sources = useSources();
  const [creating, setCreating] = useState(false);
  const act = useMutation({
    mutationFn: ({ id, what }: { id: number; what: "start" | "stop" }) => post<{ rollout: Rollout }>(`/crawler/experiments/${id}/${what}/`),
    onSuccess: (r) => (notifyOk(`Rollout #${r.rollout.id}: ${r.rollout.status}`), invalidate()),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/crawler/experiments/${id}/`, { method: "DELETE" }),
    onSuccess: invalidate,
  });
  if (!exps.data) return <Loading />;
  const ruleName = (id: number) => rules.data?.find((r) => r.id === id)?.name ?? `#${id}`;
  const sourceLabel = (id: number) => {
    const s = sources.data?.find((x) => x.id === id);
    return s ? `${s.name} (${s.cidr})${s.enabled ? "" : ", off"}` : `#${id}`;
  };
  const envLabel = (v: string) => overview.environments.find((e) => e.value === v)?.label.split(":")[0] ?? v;
  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm" c="dimmed" maw={640}>
          Variants of how chosen test clients are answered, each on its own group of sites. Only those clients change; everything else on the sites keeps its
          policy.
        </Text>
        <Button leftSection={<IconPlus size={16} />} onClick={() => setCreating(true)}>
          New experiment
        </Button>
      </Group>
      {!exps.data.results.length && <Text c="dimmed">No experiments yet.</Text>}
      {exps.data.results.map((e) => (
        <Card withBorder key={e.id}>
          <Stack>
            <Group justify="space-between">
              <Group gap="xs">
                <Text fw={600}>{e.name}</Text>
                <StatusBadge value={e.status} />
                <Tooltip label={e.sources.length ? e.sources.map(sourceLabel).join(", ") : "every client matching the test rules"} multiline maw={360}>
                  <Badge variant="light" color={e.environment === "all_traffic" ? "orange" : "gray"} radius="sm">
                    {envLabel(e.environment)}
                    {e.environment === "controlled" && ` · ${e.sources.length} source${e.sources.length === 1 ? "" : "s"}`}
                  </Badge>
                </Tooltip>
                <Text size="xs" c="dimmed">
                  {e.site_count} sites · {e.rules.map(ruleName).join(", ")}
                  {e.started_at && ` · started ${fmtDate(e.started_at)}`}
                  {e.stopped_at && ` · stopped ${fmtDate(e.stopped_at)}`}
                </Text>
              </Group>
              <Group gap="xs">
                {e.status === "draft" && (
                  <Button size="xs" onClick={() => act.mutate({ id: e.id, what: "start" })} loading={act.isPending}>
                    Start
                  </Button>
                )}
                {e.status === "running" && (
                  <Button size="xs" color="orange" onClick={() => window.confirm("Stop and return the sites to their policy?") && act.mutate({ id: e.id, what: "stop" })}>
                    Stop
                  </Button>
                )}
                {e.status !== "running" && (
                  <ActionIcon variant="subtle" color="red" aria-label="Delete" onClick={() => window.confirm(`Delete ${e.name}?`) && remove.mutate(e.id)}>
                    <IconTrash size={16} />
                  </ActionIcon>
                )}
              </Group>
            </Group>
            {e.hypothesis && (
              <Text size="sm" c="dimmed">
                {e.hypothesis}
              </Text>
            )}
            <Group gap="xs">
              {e.variants.map((v) => (
                <Badge key={v.key} variant="outline" color={ACTION_COLORS[v.action]}>
                  {v.key}: {actionLabel(v.action)} ×{v.weight}
                  {v.template_name ? ` · ${v.template_name}` : ""}
                </Badge>
              ))}
            </Group>
            {e.status !== "draft" && <ExperimentResultsView exp={e} />}
          </Stack>
        </Card>
      ))}
      {creating && <ExperimentModal onClose={() => setCreating(false)} overview={overview} />}
    </Stack>
  );
}

// --- change log -------------------------------------------------------------------------------
function Changes() {
  const changes = useQuery({ queryKey: ["crawler-changes"], queryFn: () => api<CrawlerChange[]>("/crawler/changes/") });
  if (!changes.data) return <Loading />;
  if (!changes.data.length) return <Text c="dimmed">No changes yet.</Text>;
  return (
    <Stack gap="xs">
      <Group justify="flex-end">
        <CsvButton name="crawler-changes" columns={CHANGE_CSV} rows={changes.data} />
      </Group>
    <Table.ScrollContainer minWidth={640}>
      <Table verticalSpacing="xs" striped>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>When</Table.Th>
            <Table.Th>Who</Table.Th>
            <Table.Th>What</Table.Th>
            <Table.Th>Details</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {changes.data.map((c) => (
            <Table.Tr key={c.id}>
              <Table.Td style={{ whiteSpace: "nowrap" }}>{fmtDate(c.at)}</Table.Td>
              <Table.Td>{c.actor}</Table.Td>
              <Table.Td>
                <Text size="sm" fw={500}>
                  {c.action.replace(/^crawler_/, "").replace(/_/g, " ")}
                </Text>
                {c.object && (
                  <Text size="xs" c="dimmed">
                    {c.object}
                  </Text>
                )}
              </Table.Td>
              <Table.Td>
                <Code block style={{ maxHeight: 120, overflow: "auto", fontSize: 11 }}>
                  {JSON.stringify(c.details, null, 1)}
                </Code>
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
    </Stack>
  );
}

const TABS = ["rules", "gates", "experiments", "sources", "templates", "rollouts", "changes"] as const;

export default function CrawlerAccessPage() {
  const overview = useOverview();
  const [params, setParams] = useSearchParams();
  const tab = TABS.find((t) => t === params.get("tab")) ?? "rules";
  if (!overview.data) return <QueryState query={overview} what="Crawler Access" />;
  const o = overview.data;
  return (
    <Stack>
      <div>
        <Title order={2}>Crawler Access</Title>
        <Text size="sm" c="dimmed" maw={760}>
          One registry of automated clients for every site, applied by Caddy at the HTTP level. Nothing is blocked until you enable a rule; search engines (
          {o.search_engine_tokens.slice(0, 6).join(", ")}…) are never answered by a blocking action, whatever a rule says.
        </Text>
      </div>
      <ApplyBar overview={o} />
      <Tabs value={tab} onChange={(v) => setParams(v && v !== "rules" ? { tab: v } : {}, { replace: true })} keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="rules">
            Rules{" "}
            <Badge size="xs" variant="light" ml={4}>
              {o.enabled}/{o.rules}
            </Badge>
          </Tabs.Tab>
          <Tabs.Tab value="gates">
            Open only to{" "}
            {o.gates > 0 && (
              <Badge size="xs" variant="light" ml={4}>
                {o.gates}
              </Badge>
            )}
          </Tabs.Tab>
          <Tabs.Tab value="experiments">
            A/B tests{" "}
            {o.running_experiments > 0 && (
              <Badge size="xs" color="blue" ml={4}>
                {o.running_experiments} running
              </Badge>
            )}
          </Tabs.Tab>
          <Tabs.Tab value="sources">
            Network Sources{" "}
            <Badge size="xs" variant="light" ml={4}>
              {o.sources_enabled}/{o.sources}
            </Badge>
          </Tabs.Tab>
          <Tabs.Tab value="templates">
            Templates{" "}
            <Badge size="xs" variant="light" ml={4}>
              {o.templates}
            </Badge>
          </Tabs.Tab>
          <Tabs.Tab value="rollouts">Applies</Tabs.Tab>
          <Tabs.Tab value="changes">Change log</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="rules">
          <Rules overview={o} />
        </Tabs.Panel>
        <Tabs.Panel value="gates">
          <GatesTab overview={o} />
        </Tabs.Panel>
        <Tabs.Panel value="experiments">
          <Experiments overview={o} />
        </Tabs.Panel>
        <Tabs.Panel value="sources">
          <SourcesTab />
        </Tabs.Panel>
        <Tabs.Panel value="templates">
          <TemplatesTab overview={o} />
        </Tabs.Panel>
        <Tabs.Panel value="rollouts">
          <Rollouts />
        </Tabs.Panel>
        <Tabs.Panel value="changes">
          <Changes />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
