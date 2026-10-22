/** Network Sources: the addresses operators control. They block nothing on their own: a controlled experiment
 * answers its variants only to them, and the simulator shows what a client there would get. */
import {
  ActionIcon,
  Alert,
  Autocomplete,
  Badge,
  Button,
  Card,
  Checkbox,
  FileButton,
  Group,
  List,
  Modal,
  MultiSelect,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { IconFileImport, IconPencil, IconPlayerPlay, IconPlus, IconSearch, IconTrash } from "@tabler/icons-react";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { ApiError, api, patch, post, postForm, type NetworkSource, type SimulationRow } from "../../api";
import { CsvButton, CsvLink } from "../../components/Export";
import { notifyError, notifyOk } from "../../components/notify";
import type { CsvColumn } from "../../lib/csv";
import { ActionBadge, QueryState, useInvalidate, useSources } from "./shared";
import { SiteSelect } from "./SiteSelect";

type Draft = Pick<NetworkSource, "name" | "group" | "purpose" | "cidr" | "enabled" | "notes"> & { id?: number };
const EMPTY: Draft = { name: "", group: "", purpose: "test_client", cidr: "", enabled: true, notes: "" };

/** A quick check while typing; the server normalizes and decides (it also refuses networks that are too wide). */
const looksLikeAddress = (v: string) => /^[0-9a-fA-F:.]+(\/\d{1,3})?$/.test(v.trim());

type Pool = { new: string[]; listed: string[]; errors: string[] };

function SourceModal({ draft, groups, onClose }: { draft: Draft; groups: string[]; onClose: () => void }) {
  const invalidate = useInvalidate();
  const [form, setForm] = useState<Draft>(draft);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setForm((f) => ({ ...f, [k]: v }));
  const adding = !form.id;
  const [addresses] = useDebouncedValue(form.cidr, 300);
  const pool = useQuery({
    queryKey: ["crawler-source-pool", addresses],
    queryFn: () => post<Pool>("/crawler/sources/add_many/", { addresses, dry_run: true }),
    enabled: adding && !!addresses.trim(),
    placeholderData: keepPreviousData,
  });
  const p = adding && form.cidr.trim() ? pool.data : undefined;
  const save = useMutation({
    mutationFn: () =>
      adding
        ? post<{ created: number }>("/crawler/sources/add_many/", { addresses: form.cidr, name: form.name, group: form.group, notes: form.notes, enabled: form.enabled })
        : patch(`/crawler/sources/${form.id}/`, form),
    onSuccess: (r) => {
      notifyOk(adding ? `${(r as { created: number }).created} added` : "Source saved");
      invalidate();
      onClose();
    },
    onError: (e) => {
      const body = e instanceof ApiError ? (e.body as Record<string, string[] | string>) : null;
      if (!adding && body && typeof body === "object" && !("detail" in body))
        setErrors(Object.fromEntries(Object.entries(body).map(([k, v]) => [k, Array.isArray(v) ? v.join(" ") : String(v)])));
      else notifyError(e);
    },
  });
  return (
    <Modal opened onClose={onClose} title={adding ? "Add network sources" : `Edit ${draft.name}`}>
      <Stack>
        {adding ? (
          <Textarea
            label="Addresses"
            description="A pool at once: one per line, or separated by commas or spaces. IPv4, IPv6, CIDR (198.51.100.0/24) or a range (198.51.100.10-198.51.100.40); at most /16 for IPv4, /32 for IPv6"
            placeholder={"198.51.100.7\n198.51.100.10-198.51.100.40\n2001:db8::/48"}
            autosize
            minRows={4}
            maxRows={14}
            styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }}
            value={form.cidr}
            onChange={(e) => set("cidr", e.currentTarget.value)}
            data-autofocus
            required
          />
        ) : (
          <TextInput
            label="Address or network"
            description="IPv4, IPv6 or CIDR; at most /16 for IPv4, /32 for IPv6"
            value={form.cidr}
            onChange={(e) => (set("cidr", e.currentTarget.value), setErrors({}))}
            error={errors.cidr ?? (form.cidr && !looksLikeAddress(form.cidr) ? "Not an IP address or CIDR network" : undefined)}
            ff="monospace"
            required
          />
        )}
        {p && (
          <Stack gap={4}>
            <Text size="sm" c={p.new.length ? "teal" : "dimmed"}>
              {p.new.length} new {p.new.length === 1 ? "network" : "networks"}
              {p.listed.length ? ` · ${p.listed.length} already listed, skipped` : ""}
            </Text>
            {p.errors.map((err) => (
              <Text key={err} size="xs" c="red">
                {err}
              </Text>
            ))}
          </Stack>
        )}
        <TextInput label="Name" placeholder="e.g. QA proxies" value={form.name} onChange={(e) => set("name", e.currentTarget.value)} error={errors.name} required />
        <Autocomplete label="Group" placeholder="e.g. QA lab" data={groups} value={form.group} onChange={(v) => set("group", v)} />
        <Textarea label="Notes" autosize minRows={2} value={form.notes} onChange={(e) => set("notes", e.currentTarget.value)} />
        <Switch label="Enabled: experiments scoped to it answer it" checked={form.enabled} onChange={(e) => set("enabled", e.currentTarget.checked)} />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            onClick={() => save.mutate()}
            loading={save.isPending}
            disabled={!form.name.trim() || (adding ? !p || !p.new.length || p.errors.length > 0 : !looksLikeAddress(form.cidr))}
          >
            {adding && p?.new.length ? `Add ${p.new.length}` : "Save"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

type ImportError = { line: number; error: string };

function ImportButton() {
  const invalidate = useInvalidate();
  const [errors, setErrors] = useState<ImportError[] | null>(null);
  const run = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return postForm<{ rows: number; created: number; updated: number; unchanged: number }>("/crawler/sources/import/", form);
    },
    onSuccess: (r) => (notifyOk(`Imported ${r.rows}: ${r.created} new, ${r.updated} updated, ${r.unchanged} unchanged`), invalidate()),
    onError: (e) => {
      const body = e instanceof ApiError ? (e.body as { errors?: ImportError[] }) : null;
      if (body?.errors) setErrors(body.errors);
      else notifyError(e);
    },
  });
  return (
    <>
      <FileButton onChange={(f) => f && run.mutate(f)} accept=".csv,text/csv">
        {(props) => (
          <Tooltip label="Columns: name, group, purpose, cidr, enabled, notes (cidr required). All rows or none; a listed network is updated.">
            <Button {...props} size="xs" variant="default" leftSection={<IconFileImport size={14} />} loading={run.isPending}>
              Import CSV
            </Button>
          </Tooltip>
        )}
      </FileButton>
      {errors && (
        <Modal opened onClose={() => setErrors(null)} title="Nothing imported: fix these lines">
          <List size="sm" spacing={4}>
            {errors.map((e) => (
              <List.Item key={e.line}>
                <b>Line {e.line}:</b> {e.error}
              </List.Item>
            ))}
          </List>
        </Modal>
      )}
    </>
  );
}

const SOURCE_CSV: CsvColumn<NetworkSource>[] = [
  { label: "name", value: (s) => s.name },
  { label: "group", value: (s) => s.group },
  { label: "purpose", value: (s) => s.purpose },
  { label: "cidr", value: (s) => s.cidr },
  { label: "enabled", value: (s) => s.enabled },
  { label: "notes", value: (s) => s.notes },
];

function Simulator({ sources }: { sources: NetworkSource[] }) {
  const [siteId, setSiteId] = useState<string | null>(null);
  const [sourceIds, setSourceIds] = useState<string[]>([]);
  const [uas, setUas] = useState("");
  const [ips, setIps] = useState("");
  const run = useMutation({
    mutationFn: () =>
      post<{ site: string; scope: string[] | null; rows: SimulationRow[] }>("/crawler/simulate/", {
        site_id: Number(siteId),
        source_ids: sourceIds.map(Number),
        user_agents: uas.split("\n").map((l) => l.trim()).filter(Boolean),
        ips: ips.split(/[\s,]+/).filter(Boolean),
      }),
  });
  const rows = run.data?.rows ?? [];
  return (
    <Card withBorder>
      <Stack>
        <div>
          <Text fw={600}>Simulate traffic</Text>
          <Text size="sm" c="dimmed">
            What a site's current policy (as it would be generated now, applied or not) answers each client from each source. Nothing is sent: it is the same decision Caddy makes
            from the config.
          </Text>
        </div>
        <Group align="end" grow>
          <SiteSelect label="Site" value={siteId} onChange={setSiteId} />
          <MultiSelect
            label="From sources"
            placeholder="All enabled"
            data={sources.filter((s) => s.enabled).map((s) => ({ value: String(s.id), label: `${s.name} · ${s.cidr}` }))}
            value={sourceIds}
            onChange={setSourceIds}
            searchable
          />
          <TextInput label="Other addresses" placeholder="203.0.113.5, 2001:db8::9" value={ips} onChange={(e) => setIps(e.currentTarget.value)} />
        </Group>
        <Textarea
          label="User-Agents"
          description="One per line; empty = every rule's sample, a browser and a search engine"
          autosize
          minRows={2}
          maxRows={6}
          ff="monospace"
          value={uas}
          onChange={(e) => setUas(e.currentTarget.value)}
        />
        <Group justify="space-between">
          <Button leftSection={<IconPlayerPlay size={16} />} onClick={() => run.mutate()} loading={run.isPending} disabled={!siteId} w="fit-content">
            Simulate
          </Button>
          {rows.length > 0 && (
            <CsvButton
              name={`simulation-${run.data?.site}`}
              rows={rows}
              columns={[
                { label: "Address", value: (r) => r.address },
                { label: "IP", value: (r) => r.ip },
                { label: "Client", value: (r) => r.client },
                { label: "User-Agent", value: (r) => r.ua },
                { label: "Status", value: (r) => r.status },
                { label: "Answered by", value: (r) => r.answered_by },
                { label: "Action", value: (r) => r.action },
                { label: "Rule", value: (r) => r.rule },
                { label: "Rule source", value: (r) => r.rule_source },
                { label: "Template", value: (r) => (r.template ? `${r.template.name} v${r.template.version}` : null) },
                { label: "Experiment scope", value: (r) => r.scoped },
              ]}
            />
          )}
        </Group>
        {run.data && (
          <>
            <Text size="xs" c="dimmed">
              {run.data.site}:{" "}
              {run.data.scope === null ? "no controlled experiment" : run.data.scope.length ? `controlled experiment scoped to ${run.data.scope.join(", ")}` : "controlled experiment with no enabled source (answers nobody)"}
            </Text>
            <Table.ScrollContainer minWidth={800}>
              <Table verticalSpacing={4} fz="sm" striped>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>From</Table.Th>
                    <Table.Th>Client</Table.Th>
                    <Table.Th>Answer</Table.Th>
                    <Table.Th>Rule</Table.Th>
                    <Table.Th>Page</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((r, i) => (
                    <Table.Tr key={i}>
                      <Table.Td>
                        <Text size="sm">{r.address}</Text>
                        {r.ip && (
                          <Text size="xs" c="dimmed" ff="monospace">
                            {r.ip}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Tooltip label={r.ua} multiline maw={420}>
                          <Text size="sm">{r.client}</Text>
                        </Tooltip>
                      </Table.Td>
                      <Table.Td>
                        <Group gap={4} wrap="nowrap">
                          <Badge variant="light" color={r.status >= 400 ? "red" : "teal"} radius="sm">
                            {r.status}
                          </Badge>
                          {r.action && <ActionBadge action={r.action} />}
                          {r.scoped && (
                            <Badge variant="outline" size="xs">
                              experiment
                            </Badge>
                          )}
                        </Group>
                      </Table.Td>
                      <Table.Td>
                        {r.rule ?? "—"}
                        {r.rule_source && (
                          <Text span size="xs" c="dimmed">
                            {" "}
                            ({r.rule_source.split(":")[0]})
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>{r.template ? `${r.template.name} v${r.template.version}` : r.answered_by === "policy" ? "bare status" : "the site"}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </>
        )}
      </Stack>
    </Card>
  );
}

export default function SourcesTab() {
  const sources = useSources();
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState<Draft | null>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const [q, setQ] = useState("");
  const [group, setGroup] = useState<string | null>(null);
  const toggleOne = useMutation({
    mutationFn: (s: NetworkSource) => patch(`/crawler/sources/${s.id}/`, { enabled: !s.enabled }),
    onSuccess: invalidate,
  });
  const bulk = useMutation({
    mutationFn: (enabled: boolean) => post<{ updated: number }>("/crawler/sources/bulk/", { ids: picked, enabled }),
    onSuccess: (r) => (notifyOk(`${r.updated} sources changed`), setPicked([]), invalidate()),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/crawler/sources/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Source deleted"), invalidate()),
  });
  const all = sources.data ?? [];
  const groups = useMemo(() => [...new Set(all.map((s) => s.group).filter(Boolean))].sort(), [all]);
  if (!sources.data) return <QueryState query={sources} what="the network sources" />;
  const shown = all.filter((s) => (!group || s.group === group) && (!q || `${s.name} ${s.cidr} ${s.group} ${s.notes}`.toLowerCase().includes(q.toLowerCase())));
  const toggle = (id: number) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <Stack>
      <Alert variant="light" color="blue">
        Addresses in named groups: your own (test clients, office, monitoring, a lab) or a crawler's published ones. A source does nothing by itself: a <b>controlled</b> A/B test
        answers its variants to its sources (everyone else keeps the site's policy), a <b>network rule</b> (Rules tab, By address) answers every request from its group, and the
        simulator below shows what they would get. Adding, changing or turning off a source in use makes those sites pending until the next apply.
      </Alert>
      <Group justify="space-between" align="end">
        <Group gap="xs" align="end">
          <TextInput placeholder="Search name, address, notes" leftSection={<IconSearch size={14} />} value={q} onChange={(e) => setQ(e.currentTarget.value)} w={240} />
          <Select placeholder="All groups" clearable data={groups} value={group} onChange={setGroup} w={170} />
        </Group>
        <Group gap="xs">
          <ImportButton />
          <CsvLink href="/api/crawler/sources/export/" label="Export CSV" />
          <CsvButton name="network-sources-shown" columns={SOURCE_CSV} rows={shown} label="CSV (shown)" />
          <Button leftSection={<IconPlus size={16} />} onClick={() => setEditing(EMPTY)}>
            Add source
          </Button>
        </Group>
      </Group>
      {picked.length > 0 && (
        <Card withBorder py="xs">
          <Group>
            <Text size="sm">{picked.length} selected</Text>
            <Button size="xs" variant="light" onClick={() => bulk.mutate(true)}>
              Enable
            </Button>
            <Button size="xs" variant="light" color="gray" onClick={() => bulk.mutate(false)}>
              Disable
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
                  checked={shown.length > 0 && shown.every((s) => picked.includes(s.id))}
                  onChange={(e) => setPicked(e.currentTarget.checked ? shown.map((s) => s.id) : [])}
                  aria-label="Select all"
                />
              </Table.Th>
              <Table.Th>Name</Table.Th>
              <Table.Th>Address</Table.Th>
              <Table.Th>Group</Table.Th>
              <Table.Th>On</Table.Th>
              <Table.Th>Experiments</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {shown.map((s) => (
              <Table.Tr key={s.id} style={{ opacity: s.enabled ? 1 : 0.6 }}>
                <Table.Td>
                  <Checkbox checked={picked.includes(s.id)} onChange={() => toggle(s.id)} aria-label={`Select ${s.name}`} />
                </Table.Td>
                <Table.Td>
                  <Text size="sm" fw={500}>
                    {s.name}
                  </Text>
                  {s.notes && (
                    <Text size="xs" c="dimmed" lineClamp={1}>
                      {s.notes}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td ff="monospace">{s.cidr}</Table.Td>
                <Table.Td>{s.group || "—"}</Table.Td>
                <Table.Td>
                  <Switch size="xs" checked={s.enabled} onChange={() => toggleOne.mutate(s)} aria-label={`${s.name} enabled`} />
                </Table.Td>
                <Table.Td>{s.experiments || "—"}</Table.Td>
                <Table.Td>
                  <Group gap={4} wrap="nowrap" justify="end">
                    <ActionIcon variant="subtle" onClick={() => setEditing(s)} aria-label={`Edit ${s.name}`}>
                      <IconPencil size={16} />
                    </ActionIcon>
                    <ActionIcon variant="subtle" color="red" onClick={() => window.confirm(`Delete ${s.name} (${s.cidr})?`) && remove.mutate(s.id)} aria-label={`Delete ${s.name}`}>
                      <IconTrash size={16} />
                    </ActionIcon>
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
            {shown.length === 0 && (
              <Table.Tr>
                <Table.Td colSpan={8}>
                  <Text size="sm" c="dimmed" ta="center" py="md">
                    {all.length ? "Nothing matches these filters" : "No sources yet: add your test clients' addresses, or import a CSV"}
                  </Text>
                </Table.Td>
              </Table.Tr>
            )}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Simulator sources={all} />
      {editing && <SourceModal draft={editing} groups={groups} onClose={() => setEditing(null)} />}
    </Stack>
  );
}
