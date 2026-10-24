/** Redirects: the types, the site picker, the rule's form and the table, shared by the Redirects page and a site's tab. */
import { ActionIcon, Alert, Badge, Button, Checkbox, Group, Menu, Modal, Select, Stack, Switch, Table, Text, TextInput, Textarea, Tooltip } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconDots, IconPlayerPlay, IconRocket, IconTrash } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { ApiError, api, patch, post, qs } from "../../api";
import { Pager, ago, fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";

export type State = "draft" | "validated" | "pending" | "deploying" | "active" | "failed" | "disabled";
export type Issue = { code: string; severity: "error" | "warning"; message: string; rules: string[]; suggestion: { rule: string; destination: string }[] };
export type Check = { url: string; observed_status: number | null; observed_location: string; final_url: string; final_status: number | null; chain: { url: string; status: number | null; location: string; error: string }[]; hops: number; ok: boolean; result: string; checked_at: string };
export type Rule = {
  id: number;
  site: number;
  domain: string;
  source: string;
  destination_url: string;
  status_code: number;
  match_type: "exact" | "prefix";
  query_policy: "preserve" | "drop" | "explicit";
  enabled: boolean;
  state: State;
  description: string;
  origin: string;
  issues: Issue[];
  error: string;
  deployed_at: string | null;
  pending: boolean;
  remove_on_deploy: boolean;
  live_on_site: boolean;
  created_by: string;
  updated_at: string;
  last_check: Check | null;
};
/** undeployed: per site, the rules a deploy would change (removed, changed, switched off): said above the list */
export type Rules = { count: number; results: Rule[]; undeployed: { site: number; domain: string; changes: number }[] };

export const STATES: Record<State, { label: string; color: string }> = {
  draft: { label: "Draft", color: "gray" },
  validated: { label: "Validated", color: "blue" },
  pending: { label: "Pending deploy", color: "indigo" },
  deploying: { label: "Deploying", color: "cyan" },
  active: { label: "Active", color: "teal" },
  failed: { label: "Failed", color: "red" },
  disabled: { label: "Disabled", color: "gray" },
};
export const STATUSES = ["301", "302", "307", "308"].map((v) => ({ value: v, label: { "301": "301 Moved permanently", "302": "302 Found", "307": "307 Temporary", "308": "308 Permanent" }[v]! }));
const MATCHES = [
  { value: "exact", label: "Exact" },
  { value: "prefix", label: "Prefix (the rest of the path is kept)" },
];
const POLICIES = [
  { value: "preserve", label: "Preserve the request's query" },
  { value: "drop", label: "Drop it" },
  { value: "explicit", label: "The destination's own query" },
];

/** A site the user may see, found by searching (the list may hold thousands). */
export function SiteSearchSelect({ value, onChange, label = "Site", w }: { value: string | null; onChange: (v: string | null) => void; label?: string; w?: number }) {
  const [search, setSearch] = useState("");
  const [q] = useDebouncedValue(search, 250);
  const labels = useRef(new Map<string, string>());
  const found = useQuery({
    queryKey: ["redirect-sites", q],
    queryFn: () => api<{ results: { id: number; domain_name: string }[] }>(`/sites/${qs({ q, status: "live", page_size: 20 })}`),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });
  for (const s of found.data?.results ?? []) labels.current.set(String(s.id), s.domain_name);
  const data = (found.data?.results ?? []).map((s) => ({ value: String(s.id), label: s.domain_name }));
  if (value && !data.some((d) => d.value === value)) data.unshift({ value, label: labels.current.get(value) ?? `#${value}` });
  return <Select label={label} placeholder="Search a live site" searchable clearable data={data} value={value} onChange={onChange} searchValue={search} onSearchChange={setSearch} w={w} nothingFoundMessage="No live site" />;
}

export function StateBadge({ rule }: { rule: Rule }) {
  const st = STATES[rule.state];
  const errors = rule.issues.filter((i) => i.severity === "error").length;
  const badge = (
    <Group gap={4} wrap="nowrap">
      <Badge variant="light" color={st.color}>
        {rule.remove_on_deploy ? "Deleted at deploy" : st.label}
      </Badge>
      {rule.pending && rule.state === "active" && <Badge variant="dot">changed</Badge>}
      {errors > 0 && <Badge color="red" variant="filled">{errors} error{errors > 1 ? "s" : ""}</Badge>}
    </Group>
  );
  const notes = [...rule.issues.map((i) => `${i.severity === "error" ? "✗" : "!"} ${i.message}`), rule.error].filter(Boolean);
  return notes.length ? <Tooltip label={notes.join("\n")} multiline maw={460} style={{ whiteSpace: "pre-line" }}>{badge}</Tooltip> : badge;
}

type Form = { site: string | null; source: string; destination_url: string; status_code: string; match_type: string; query_policy: string; enabled: boolean; description: string };

/** Deleting a rule: gone at once when the site never had it, else taken out by the next deploy. */
/** Deploy a site's redirects: what the site serves becomes what the list says. The result comes as a notification. */
export function useDeploySite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (site: number) => post<{ job: number; status: string }>("/redirects/deploy/", { site }),
    onSuccess: (r) => (notifyOk(`Deploying (job #${r.job}): you get a notification when it is on the site`), qc.invalidateQueries({ queryKey: ["redirects"] })),
    onError: notifyError,
  });
}

/** Above the list: which sites serve something else than the list says, each with its deploy. */
function Undeployed({ sites }: { sites: Rules["undeployed"] }) {
  const deploy = useDeploySite();
  if (!sites.length) return null;
  const total = sites.reduce((n, s) => n + s.changes, 0);
  return (
    <Alert color="yellow" variant="light" title={`${total} change${total === 1 ? "" : "s"} not on the site yet`}>
      <Stack gap={6}>
        <Text size="sm">Deleted, edited or switched-off rules stay on the site until its redirects are deployed.</Text>
        {sites.map((s) => (
          <Group key={s.site} gap="sm">
            <Text size="sm" fw={600} miw={180}>
              {s.domain}
            </Text>
            <Text size="sm" c="dimmed">
              {s.changes} change{s.changes === 1 ? "" : "s"}
            </Text>
            <Button size="compact-sm" leftSection={<IconRocket size={14} />} onClick={() => deploy.mutate(s.site)} loading={deploy.isPending && deploy.variables === s.site}>
              Deploy
            </Button>
          </Group>
        ))}
      </Stack>
    </Alert>
  );
}

function useDeleteRule(onDone?: () => void) {
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: (rule: Rule) => api<{ deleted: boolean }>(`/redirects/${rule.id}/`, { method: "DELETE" }),
    onSuccess: (r) => (
      notifyOk(r.deleted ? "Rule deleted" : "Marked for removal: the site serves it until you deploy (the yellow bar above the list)"),
      qc.invalidateQueries({ queryKey: ["redirects"] }),
      onDone?.()
    ),
    onError: notifyError,
  });
  const ask = (rule: Rule) =>
    window.confirm(rule.live_on_site ? `Delete ${rule.source}? The site serves it until the next deploy.` : `Delete ${rule.source}?`) && remove.mutate(rule);
  return { ask, remove };
}

/** A new rule (rule null) or an edit; `source` starts a new one from a path (Traffic's 404s). */
export function RuleModal({ rule, site, onClose, source = "" }: { rule: Rule | null; site: number | null; onClose: () => void; source?: string }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<Form>(
    rule
      ? { site: String(rule.site), source: rule.source, destination_url: rule.destination_url, status_code: String(rule.status_code), match_type: rule.match_type, query_policy: rule.query_policy, enabled: rule.enabled, description: rule.description }
      : { site: site ? String(site) : null, source, destination_url: "", status_code: "301", match_type: "exact", query_policy: "preserve", enabled: true, description: "" },
  );
  const [errors, setErrors] = useState<Record<string, string[]>>({});
  const save = useMutation({
    mutationFn: () => {
      const body = { ...form, site: Number(form.site), status_code: Number(form.status_code) };
      return rule ? patch<Rule>(`/redirects/${rule.id}/`, body) : post<Rule>("/redirects/", body);
    },
    onSuccess: (r) => {
      notifyOk(r.issues.some((i) => i.severity === "error") ? "Saved as a draft: it has errors to fix" : "Saved as a draft: validate and deploy to put it live");
      qc.invalidateQueries({ queryKey: ["redirects"] });
      onClose();
    },
    onError: (e: unknown) => {
      setErrors(e instanceof ApiError ? ((e.body as { errors?: Record<string, string[]> })?.errors ?? {}) : {});
      notifyError(e);
    },
  });
  const del = useDeleteRule(onClose);
  const set = (k: keyof Form, v: Form[keyof Form]) => setForm({ ...form, [k]: v });
  const err = (k: string) => errors[k]?.join(" ");
  return (
    <Modal opened onClose={onClose} title={rule ? `Redirect ${rule.source}` : "New redirect"} size="lg">
      <Stack gap="sm">
        {!rule && !site && <SiteSearchSelect value={form.site} onChange={(v) => set("site", v)} />}
        <TextInput label="Source" description="A path on the site (/old-page/) or its full URL; a query (?id=3) for an exact rule" value={form.source} error={err("source")} onChange={(e) => set("source", e.currentTarget.value)} />
        <TextInput label="Destination" description="A path on the site or an http(s) URL" value={form.destination_url} error={err("destination_url")} onChange={(e) => set("destination_url", e.currentTarget.value)} />
        <Group grow>
          <Select label="Status" data={STATUSES} value={form.status_code} allowDeselect={false} onChange={(v) => v && set("status_code", v)} />
          <Select label="Match" data={MATCHES} value={form.match_type} allowDeselect={false} onChange={(v) => v && set("match_type", v)} />
          <Select label="Query" data={POLICIES} value={form.query_policy} allowDeselect={false} onChange={(v) => v && set("query_policy", v)} />
        </Group>
        <Textarea label="Description" autosize value={form.description} onChange={(e) => set("description", e.currentTarget.value)} />
        <Switch label="Enabled" checked={form.enabled} onChange={(e) => set("enabled", e.currentTarget.checked)} />
        <Group justify={rule && !rule.remove_on_deploy ? "space-between" : "flex-end"}>
          {rule && !rule.remove_on_deploy && (
            <Button variant="subtle" color="red" leftSection={<IconTrash size={15} />} onClick={() => del.ask(rule)} loading={del.remove.isPending}>
              Delete
            </Button>
          )}
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!form.site || !form.source || !form.destination_url}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export function CheckResult({ check }: { check: Check }) {
  return (
    <Stack gap={2}>
      <Text size="xs" fw={600} c={check.ok ? "teal" : "red"}>
        {check.ok ? "✓" : "✗"} {check.result}
      </Text>
      {check.chain.map((h, i) => (
        <Text key={i} size="xs" ff="monospace">
          {h.status ?? "—"} {h.url}
          {h.location ? ` → ${h.location}` : ""}
          {h.error ? ` (${h.error})` : ""}
        </Text>
      ))}
      <Text size="xs" c="dimmed">
        {check.hops} hop(s); final {check.final_status ?? "—"} · {ago(check.checked_at)}
      </Text>
    </Stack>
  );
}

/** The rules of a site (siteId) or of every site the user sees, with group actions. */
export function RulesTable({ siteId, project }: { siteId: number | null; project?: string | null }) {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [q, setQ] = useState("");
  const [state, setState] = useState<string | null>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const [editing, setEditing] = useState<Rule | "new" | null>(null);
  const [dq] = useDebouncedValue(q, 300);
  const params = { site: siteId ?? undefined, project: project ?? undefined, q: dq, state: state ?? undefined, page };
  const { data } = useQuery({ queryKey: ["redirects", "list", params], queryFn: () => api<Rules>(`/redirects/${qs(params)}`), placeholderData: keepPreviousData, refetchInterval: 10_000 });
  const bulk = useMutation({
    mutationFn: (action: string) => post<Record<string, unknown>>("/redirects/bulk/", { ids: picked, action }),
    onSuccess: (r, action) => (notifyOk(`${action}: ${JSON.stringify(r)}`), setPicked([]), qc.invalidateQueries({ queryKey: ["redirects"] })),
    onError: notifyError,
  });
  const test = useMutation({
    mutationFn: (id: number) => post<Check>("/redirects/test/", { rule: id }),
    onSuccess: (c) => (c.ok ? notifyOk(c.result) : notifyError(new Error(c.result)), qc.invalidateQueries({ queryKey: ["redirects"] })),
    onError: notifyError,
  });
  const del = useDeleteRule();
  const deploy = useDeploySite();
  const rows = data?.results ?? [];
  const all = rows.length > 0 && rows.every((r) => picked.includes(r.id));
  return (
    <Stack gap="sm">
      <Undeployed sites={data?.undeployed ?? []} />
      <Group justify="space-between">
        <Group gap="xs">
          <TextInput placeholder="Source, destination or site" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={260} />
          <Select placeholder="Any state" clearable data={Object.entries(STATES).map(([value, s]) => ({ value, label: s.label }))} value={state} onChange={(v) => (setState(v), setPage(1))} w={170} />
        </Group>
        <Group gap="xs">
          {picked.length > 0 && (
            <Menu>
              <Menu.Target>
                <Button variant="light" loading={bulk.isPending}>
                  {picked.length} selected
                </Button>
              </Menu.Target>
              <Menu.Dropdown>
                {["enable", "disable", "validate", "test", "deploy"].map((a) => (
                  <Menu.Item key={a} onClick={() => bulk.mutate(a)}>
                    {a[0].toUpperCase() + a.slice(1)}
                  </Menu.Item>
                ))}
                <Menu.Divider />
                <Menu.Item color="red" onClick={() => bulk.mutate("delete")}>
                  Delete
                </Menu.Item>
              </Menu.Dropdown>
            </Menu>
          )}
          <Button variant="default" component="a" href={`/api/redirects/export/${qs({ site: siteId ?? undefined })}`}>
            Export CSV
          </Button>
          <Button onClick={() => setEditing("new")}>New redirect</Button>
        </Group>
      </Group>
      <Table.ScrollContainer minWidth={900}>
        <Table striped highlightOnHover fz="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th w={32}>
                <Checkbox checked={all} onChange={() => setPicked(all ? [] : rows.map((r) => r.id))} aria-label="Select all" />
              </Table.Th>
              {!siteId && <Table.Th>Site</Table.Th>}
              <Table.Th>Source</Table.Th>
              <Table.Th>Destination</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th>State</Table.Th>
              <Table.Th>Last test</Table.Th>
              <Table.Th>Updated</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((r) => (
              <Table.Tr key={r.id} style={{ opacity: r.enabled ? 1 : 0.6 }}>
                <Table.Td>
                  <Checkbox checked={picked.includes(r.id)} onChange={() => setPicked(picked.includes(r.id) ? picked.filter((x) => x !== r.id) : [...picked, r.id])} aria-label={`Select ${r.source}`} />
                </Table.Td>
                {!siteId && <Table.Td>{r.domain}</Table.Td>}
                <Table.Td ff="monospace">
                  {r.source}
                  {r.match_type === "prefix" && <Badge ml={6} size="xs" variant="outline">prefix</Badge>}
                </Table.Td>
                <Table.Td ff="monospace">{r.destination_url}</Table.Td>
                <Table.Td>{r.status_code}</Table.Td>
                <Table.Td>
                  <StateBadge rule={r} />
                </Table.Td>
                <Table.Td>
                  {r.last_check ? (
                    <Tooltip label={<CheckResult check={r.last_check} />} multiline maw={520}>
                      <Badge variant="light" color={r.last_check.ok ? "teal" : "red"}>
                        {r.last_check.ok ? "ok" : "failed"}
                      </Badge>
                    </Tooltip>
                  ) : (
                    <Text c="dimmed" size="xs">—</Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Tooltip label={fmtDate(r.updated_at)}>
                    <Text size="xs">{ago(r.updated_at)}</Text>
                  </Tooltip>
                </Table.Td>
                <Table.Td>
                  <Group gap={4} wrap="nowrap">
                    <Tooltip label="Test on the live site">
                      <ActionIcon variant="subtle" onClick={() => test.mutate(r.id)} loading={test.isPending && test.variables === r.id} aria-label={`Test ${r.source}`}>
                        <IconPlayerPlay size={15} />
                      </ActionIcon>
                    </Tooltip>
                    <ActionIcon variant="subtle" onClick={() => setEditing(r)} aria-label={`Edit ${r.source}`}>
                      <IconDots size={15} />
                    </ActionIcon>
                    {(r.remove_on_deploy || (r.pending && r.state !== "draft")) && (
                      <Tooltip label={r.remove_on_deploy ? "Deploy: it leaves the site" : "Deploy: the site serves it as it is now"}>
                        <ActionIcon variant="subtle" color="yellow" onClick={() => deploy.mutate(r.site)} loading={deploy.isPending && deploy.variables === r.site} aria-label={`Deploy ${r.domain}`}>
                          <IconRocket size={15} />
                        </ActionIcon>
                      </Tooltip>
                    )}
                    {!r.remove_on_deploy && (
                      <ActionIcon variant="subtle" color="red" onClick={() => del.ask(r)} loading={del.remove.isPending && del.remove.variables?.id === r.id} aria-label={`Delete ${r.source}`}>
                        <IconTrash size={15} />
                      </ActionIcon>
                    )}
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {data && data.count === 0 && <Text c="dimmed" size="sm">No redirects yet.</Text>}
      {data && <Pager count={data.count} page={page} onChange={setPage} size={100} />}
      {editing && <RuleModal rule={editing === "new" ? null : editing} site={siteId} onClose={() => setEditing(null)} />}
    </Stack>
  );
}
