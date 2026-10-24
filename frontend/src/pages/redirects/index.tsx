/**
 * Redirects: every site's HTTP redirects, served by its own Caddy snippet. Rules are drafts until they are
 * validated and deployed; a deploy writes the snippet (validated by Caddy, the old one kept), checks every rule
 * on the live site and keeps a revision to roll back to. The same tabs, for one site, on its page.
 */
import { Alert, Anchor, Badge, Button, Card, FileButton, Group, NumberInput, SegmentedControl, Stack, Switch, Table, Tabs, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, postForm, put, qs } from "../../api";
import { ago, fmtDate, useMe } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { useCurrentProject } from "../../components/project";
import { type Issue, type Rules, RulesTable, SiteSearchSelect, StateBadge } from "./shared";

type Row = { line: number; source: string; destination: string; status: string; action: "create" | "update" | "skip" | "invalid"; errors: string[]; warnings: string[] };
type Batch = { id: number; site: number; filename: string; mode: string; status: string; total: number; valid: number; invalid: number; rows: Row[] };
type History = {
  revisions: { id: number; created_at: string; rules: number; job: number | null; by: string }[];
  deploys: { id: number; status: string; error: string; created_at: string; finished_at: string | null }[];
  imports: { id: number; filename: string; status: string; total: number; valid: number; invalid: number; applied: number; created_at: string }[];
};
type Settings = { allow_external: boolean; test_external: boolean; max_hops: number; verify_after_deploy: boolean; can_edit: boolean };

const ACTION_COLOR: Record<Row["action"], string> = { create: "teal", update: "blue", skip: "gray", invalid: "red" };

function DeployBar({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const validate = useMutation({
    mutationFn: () => post<{ issues: Issue[] }>("/redirects/validate/", { site: siteId }),
    onSuccess: (r) => {
      const errors = r.issues.filter((i) => i.severity === "error").length;
      (errors ? notifyError(new Error(`${errors} error(s): see Issues`)) : notifyOk(`Validated: ${r.issues.length} warning(s)`), qc.invalidateQueries({ queryKey: ["redirects"] }));
    },
    onError: notifyError,
  });
  const deploy = useMutation({
    mutationFn: () => post<{ job: number; status: string }>("/redirects/deploy/", { site: siteId }),
    onSuccess: (r) => (notifyOk(`Deploy job #${r.job}: ${r.status}`), qc.invalidateQueries({ queryKey: ["redirects"] })),
    onError: notifyError,
  });
  return (
    <Group gap="xs">
      <Button variant="light" onClick={() => validate.mutate()} loading={validate.isPending}>
        Validate
      </Button>
      <Button onClick={() => deploy.mutate()} loading={deploy.isPending}>
        Deploy to the site
      </Button>
    </Group>
  );
}

function ImportPanel({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState("skip");
  const [batch, setBatch] = useState<Batch | null>(null);
  const [lines, setLines] = useState<number[] | null>(null);
  const preview = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      form.append("site", String(siteId));
      form.append("mode", mode);
      return postForm<Batch>("/redirects/import/", form);
    },
    onSuccess: (b) => (setBatch(b), setLines(null)),
    onError: notifyError,
  });
  const apply = useMutation({
    mutationFn: () => post<{ applied: number; failed: { line: number; error: string }[] }>(`/redirects/import/${batch!.id}/apply/`, lines === null ? {} : { lines }),
    onSuccess: (r) => (notifyOk(`${r.applied} applied as drafts${r.failed.length ? `, ${r.failed.length} failed` : ""}`), setBatch(null), qc.invalidateQueries({ queryKey: ["redirects"] })),
    onError: notifyError,
  });
  const usable = batch?.rows.filter((r) => r.action === "create" || r.action === "update") ?? [];
  const chosen = lines ?? usable.map((r) => r.line);
  return (
    <Stack gap="sm">
      <Text size="sm" c="dimmed">
        A UTF-8 CSV with the columns source_url, destination_url, status_code. Every row is checked and shown first; nothing is applied before you confirm, and applied rows are drafts until deployed.
      </Text>
      <Group>
        <SegmentedControl value={mode} onChange={setMode} data={[{ value: "skip", label: "Skip existing" }, { value: "update", label: "Update existing" }]} />
        <FileButton onChange={(f) => f && preview.mutate(f)} accept=".csv,text/csv">
          {(props) => (
            <Button {...props} loading={preview.isPending}>
              Choose a CSV
            </Button>
          )}
        </FileButton>
      </Group>
      {batch && (
        <Card withBorder>
          <Group justify="space-between" mb="xs">
            <Text size="sm">
              {batch.filename}: {batch.total} rows, {batch.valid} to apply, {batch.invalid} invalid
            </Text>
            <Group gap="xs">
              <Button variant="default" component="a" href={`/api/redirects/import/${batch.id}/report/`}>
                Error report
              </Button>
              <Button onClick={() => apply.mutate()} loading={apply.isPending} disabled={chosen.length === 0}>
                Apply {chosen.length} row(s)
              </Button>
            </Group>
          </Group>
          <Table fz="xs" striped>
            <Table.Thead>
              <Table.Tr>
                <Table.Th />
                <Table.Th>Line</Table.Th>
                <Table.Th>Source</Table.Th>
                <Table.Th>Destination</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th>Action</Table.Th>
                <Table.Th>Notes</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {batch.rows.map((r) => {
                const can = r.action === "create" || r.action === "update";
                return (
                  <Table.Tr key={r.line}>
                    <Table.Td>
                      <input type="checkbox" disabled={!can} checked={can && chosen.includes(r.line)} onChange={() => setLines(chosen.includes(r.line) ? chosen.filter((n) => n !== r.line) : [...chosen, r.line])} aria-label={`Apply line ${r.line}`} />
                    </Table.Td>
                    <Table.Td>{r.line}</Table.Td>
                    <Table.Td ff="monospace">{r.source}</Table.Td>
                    <Table.Td ff="monospace">{r.destination}</Table.Td>
                    <Table.Td>{r.status}</Table.Td>
                    <Table.Td>
                      <Badge variant="light" color={ACTION_COLOR[r.action]}>
                        {r.action}
                      </Badge>
                    </Table.Td>
                    <Table.Td>
                      {[...r.errors.map((e) => `✗ ${e}`), ...r.warnings.map((w) => `! ${w}`)].map((n, i) => (
                        <Text key={i} size="xs" c={n.startsWith("✗") ? "red" : "dimmed"}>
                          {n}
                        </Text>
                      ))}
                    </Table.Td>
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        </Card>
      )}
    </Stack>
  );
}

function IssuesPanel({ siteId }: { siteId: number | null }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["redirects", "issues", siteId], queryFn: () => api<Rules>(`/redirects/issues/${qs({ site: siteId ?? undefined })}`) });
  const shorten = useMutation({
    mutationFn: (s: { rule: string; destination: string }) => post("/redirects/shorten/", s),
    onSuccess: () => (notifyOk("Shortened: a draft, deploy to put it live"), qc.invalidateQueries({ queryKey: ["redirects"] })),
    onError: notifyError,
  });
  const rules = data?.results ?? [];
  if (!rules.length) return <Text c="dimmed" size="sm">No loops, chains, conflicts or errors. Validate after a change to look again.</Text>;
  return (
    <Stack gap="xs">
      {rules.map((r) => (
        <Card key={r.id} withBorder padding="sm">
          <Group justify="space-between" mb={4}>
            <Text size="sm" ff="monospace">
              {!siteId && `${r.domain} `}
              {r.source} → {r.destination_url}
            </Text>
            <StateBadge rule={r} />
          </Group>
          {r.issues.map((i, n) => (
            <Group key={n} gap="xs" justify="space-between">
              <Text size="xs" c={i.severity === "error" ? "red" : "orange"}>
                {i.severity === "error" ? "✗" : "!"} {i.message}
              </Text>
              {i.suggestion
                .filter((s) => s.rule === String(r.id))
                .map((s) => (
                  <Button key={s.rule} size="compact-xs" variant="light" onClick={() => shorten.mutate(s)} loading={shorten.isPending}>
                    Send straight to {s.destination}
                  </Button>
                ))}
            </Group>
          ))}
        </Card>
      ))}
    </Stack>
  );
}

function HistoryPanel({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["redirects", "history", siteId], queryFn: () => api<History>(`/redirects/history/${qs({ site: siteId })}`), refetchInterval: 10_000 });
  const rollback = useMutation({
    mutationFn: (revision: number) => post<{ job: number }>("/redirects/rollback/", { revision }),
    onSuccess: (r) => (notifyOk(`Rolling back: job #${r.job}`), qc.invalidateQueries({ queryKey: ["redirects"] })),
    onError: notifyError,
  });
  if (!data) return null;
  return (
    <Stack>
      <Title order={5}>Deployed versions</Title>
      <Table fz="sm" striped>
        <Table.Tbody>
          {data.revisions.map((v, i) => (
            <Table.Tr key={v.id}>
              <Table.Td>{fmtDate(v.created_at)}</Table.Td>
              <Table.Td>{v.rules} rule(s)</Table.Td>
              <Table.Td>{v.by}</Table.Td>
              <Table.Td>{v.job && <Anchor component={Link} to={`/jobs/${v.job}`}>job #{v.job}</Anchor>}</Table.Td>
              <Table.Td>
                {i > 0 && (
                  <Button size="compact-xs" variant="light" color="orange" onClick={() => rollback.mutate(v.id)} loading={rollback.isPending}>
                    Roll back to this
                  </Button>
                )}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      <Title order={5}>Deploys</Title>
      {data.deploys.map((d) => (
        <Text key={d.id} size="sm">
          <Anchor component={Link} to={`/jobs/${d.id}`}>#{d.id}</Anchor> {d.status} · {ago(d.created_at)} {d.error && <Text span c="red" size="xs">{d.error}</Text>}
        </Text>
      ))}
      <Title order={5}>Imports</Title>
      {data.imports.map((b) => (
        <Text key={b.id} size="sm">
          {b.filename || "CSV"}: {b.status}, {b.total} rows, {b.applied} applied · {ago(b.created_at)}
        </Text>
      ))}
    </Stack>
  );
}

function SettingsPanel() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["redirects", "settings"], queryFn: () => api<Settings>("/redirects/settings/") });
  const save = useMutation({
    mutationFn: (body: Partial<Settings>) => put<Settings>("/redirects/settings/", body),
    onSuccess: () => (notifyOk("Settings saved"), qc.invalidateQueries({ queryKey: ["redirects", "settings"] })),
    onError: notifyError,
  });
  if (!data) return null;
  return (
    <Stack maw={560}>
      <Switch label="Destinations on other sites (http/https only)" checked={data.allow_external} onChange={(e) => save.mutate({ allow_external: e.currentTarget.checked })} />
      <Switch label="Ask every rule on the live site after a deploy (and roll back if one is wrong)" checked={data.verify_after_deploy} onChange={(e) => save.mutate({ verify_after_deploy: e.currentTarget.checked })} />
      <Switch label="The tester follows redirects to other sites (public addresses only)" checked={data.test_external} onChange={(e) => save.mutate({ test_external: e.currentTarget.checked })} />
      <NumberInput label="Redirects the tester follows at most" min={1} max={20} value={data.max_hops} onBlur={(e) => save.mutate({ max_hops: Number(e.currentTarget.value) || 5 })} w={220} />
    </Stack>
  );
}

/** The tabs for one site: on the Redirects page with a site chosen, and on the site's page. */
export function SiteRedirects({ siteId, withSettings = false }: { siteId: number; withSettings?: boolean }) {
  return (
    <Stack>
      <Group justify="flex-end">
        <DeployBar siteId={siteId} />
      </Group>
      <Tabs defaultValue="rules" keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="rules">Rules</Tabs.Tab>
          <Tabs.Tab value="import">Import</Tabs.Tab>
          <Tabs.Tab value="issues">Issues</Tabs.Tab>
          <Tabs.Tab value="history">History</Tabs.Tab>
          {withSettings && <Tabs.Tab value="settings">Settings</Tabs.Tab>}
        </Tabs.List>
        <Tabs.Panel value="rules" pt="md">
          <RulesTable siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="import" pt="md">
          <ImportPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="issues" pt="md">
          <IssuesPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="history" pt="md">
          <HistoryPanel siteId={siteId} />
        </Tabs.Panel>
        <Tabs.Panel value="settings" pt="md">
          <SettingsPanel />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

export default function RedirectsPage() {
  const project = useCurrentProject().id;
  const admin = useMe().data?.role === "admin";
  const [site, setSite] = useState<string | null>(null);
  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={2}>Redirects</Title>
          <Text c="dimmed" size="sm">
            HTTP redirects of the sites, served by each site's own Caddy config. A change is a draft until it is validated and deployed.
          </Text>
        </div>
        <SiteSearchSelect value={site} onChange={setSite} label="Site" w={280} />
      </Group>
      {site ? (
        <SiteRedirects siteId={Number(site)} withSettings={admin} />
      ) : (
        <Tabs defaultValue="rules" keepMounted={false}>
          <Tabs.List>
            <Tabs.Tab value="rules">Rules</Tabs.Tab>
            <Tabs.Tab value="issues">Issues</Tabs.Tab>
            {admin && <Tabs.Tab value="settings">Settings</Tabs.Tab>}
          </Tabs.List>
          <Tabs.Panel value="rules" pt="md">
            <Alert variant="light" mb="sm">
              Every site's rules. Choose a site above to import a CSV, see its history or deploy.
            </Alert>
            <RulesTable siteId={null} project={project} />
          </Tabs.Panel>
          <Tabs.Panel value="issues" pt="md">
            <IssuesPanel siteId={null} />
          </Tabs.Panel>
          <Tabs.Panel value="settings" pt="md">
            <SettingsPanel />
          </Tabs.Panel>
        </Tabs>
      )}
    </Stack>
  );
}
