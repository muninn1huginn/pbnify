/** What a migration changes (stage 2): a brand profile, the job's own rules, a count of what they would change
 * before any build, and a page's diff. Rules apply to text, never to markup, styles or scripts. */
import { ActionIcon, Alert, Badge, Button, Card, Group, Modal, NumberInput, Select, SimpleGrid, Stack, Switch, Table, Text, Textarea, TextInput, Tooltip } from "@mantine/core";
import { IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError, api, patch, post, type BrandReplacementProfile, type Migration, type MigrationDryRun, type ReplacementRule } from "../../api";
import { useMe, useProjects } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";

const KINDS = [
  { value: "text", label: "Text" },
  { value: "domain", label: "Domain" },
  { value: "email", label: "Email" },
  { value: "phone", label: "Phone" },
];
const MATCHES = [
  { value: "phrase", label: "Phrase" },
  { value: "exact", label: "Exact" },
  { value: "ci", label: "Case-insensitive" },
  { value: "word", label: "Whole word" },
  { value: "regex", label: "Regex (Advanced)" },
];
const SCOPES = [
  { value: "everywhere", label: "Everywhere" },
  { value: "main", label: "Main content" },
  { value: "headings", label: "Headings" },
  { value: "navigation", label: "Navigation" },
  { value: "metadata", label: "Metadata" },
  { value: "contact", label: "Contact information" },
];
const PAIRS: [keyof BrandReplacementProfile, keyof BrandReplacementProfile, string][] = [
  ["old_brand", "new_brand", "Brand"],
  ["old_company", "new_company", "Company"],
  ["old_domain", "new_domain", "Domain"],
  ["old_email", "new_email", "Email"],
  ["old_phone", "new_phone", "Phone"],
];

/** "find => replace" a line (or tab-separated): the dictionary's and the bulk paste's format. */
function parsePairs(text: string) {
  return text
    .split("\n")
    .map((l) => l.split(/\t|\s*=>\s*/))
    .filter((p) => p.length >= 2 && p[0].trim())
    .map(([find, ...rest]) => ({ find: find.trim(), replace: rest.join(" ").trim() }));
}

function ProfileModal({ profile, onClose }: { profile: BrandReplacementProfile | "new"; onClose: () => void }) {
  const qc = useQueryClient();
  const projects = useProjects();
  const isAdmin = useMe().data?.role === "admin";
  const start = profile === "new" ? null : profile;
  const [form, setForm] = useState<Partial<BrandReplacementProfile>>(start ?? { name: "", project: null });
  const [dict, setDict] = useState((start?.dictionary ?? []).map((d) => `${d.find} => ${d.replace}`).join("\n"));
  const save = useMutation({
    mutationFn: () => {
      const body = { ...form, dictionary: parsePairs(dict) };
      return start ? patch<BrandReplacementProfile>(`/migration/profiles/${start.id}/`, body) : post<BrandReplacementProfile>("/migration/profiles/", body);
    },
    onSuccess: () => (notifyOk("Profile saved"), qc.invalidateQueries({ queryKey: ["brand-profiles"] }), onClose()),
    onError: notifyError,
  });
  const set = (k: keyof BrandReplacementProfile, v: string | number | null) => setForm({ ...form, [k]: v });
  return (
    <Modal opened onClose={onClose} title={start ? `Brand profile: ${start.name}` : "New brand profile"} size="lg">
      <Stack gap="sm">
        <Group grow>
          <TextInput label="Profile name" value={form.name ?? ""} onChange={(e) => set("name", e.currentTarget.value)} required />
          {!start && (
            <Select
              label="Project"
              description={isAdmin ? "Empty: admins only" : undefined}
              data={(projects.data?.results ?? []).map((p) => ({ value: String(p.id), label: p.name }))}
              value={form.project ? String(form.project) : null}
              onChange={(v) => set("project", v ? Number(v) : null)}
              clearable={isAdmin}
            />
          )}
        </Group>
        {PAIRS.map(([old, neu, label]) => (
          <Group key={label} grow>
            <TextInput label={`Old ${label.toLowerCase()}`} value={(form[old] as string) ?? ""} onChange={(e) => set(old, e.currentTarget.value)} />
            <TextInput label={`New ${label.toLowerCase()}`} value={(form[neu] as string) ?? ""} onChange={(e) => set(neu, e.currentTarget.value)} />
          </Group>
        ))}
        <Textarea label="Replacement dictionary" description="One a line: old => new" autosize minRows={3} value={dict} onChange={(e) => setDict(e.currentTarget.value)} />
        <Text size="xs" c="dimmed">
          Only what is written here goes into the site: no legal details, contacts, reviews or certifications are made up. Logos and branded images are listed for you to replace in
          the media library.
        </Text>
        <Group justify="end">
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!form.name}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function DiffModal({ siteId, pageId, onClose }: { siteId: number; pageId: number; onClose: () => void }) {
  const q = useQuery({
    queryKey: ["migration", siteId, "diff", pageId],
    queryFn: () => api<{ page: string; changes: { region: string; before: string; after: string }[] }>(`/sites/${siteId}/migration/diff/${pageId}/`),
  });
  return (
    <Modal opened onClose={onClose} title={q.data?.page ?? "Changes"} size="xl">
      {!q.data ? (
        <Text size="sm">Loading…</Text>
      ) : q.data.changes.length === 0 ? (
        <Text size="sm" c="dimmed">
          No rule changes this page.
        </Text>
      ) : (
        <Table fz="sm" verticalSpacing={6}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th w={100}>Where</Table.Th>
              <Table.Th>Before</Table.Th>
              <Table.Th>After</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {q.data.changes.map((c, i) => (
              <Table.Tr key={i}>
                <Table.Td>
                  <Badge size="xs" variant="light">
                    {c.region}
                  </Badge>
                </Table.Td>
                <Table.Td style={{ wordBreak: "break-word", background: "var(--mantine-color-red-light)" }}>{c.before}</Table.Td>
                <Table.Td style={{ wordBreak: "break-word", background: "var(--mantine-color-teal-light)" }}>{c.after}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </Modal>
  );
}

export function Rules({ m }: { m: Migration }) {
  const qc = useQueryClient();
  const site = m.site;
  const saved = useQuery({
    queryKey: ["migration", site, "pages", "saved"],
    queryFn: () => api<{ results: { id: number; url: string; selected: boolean }[] }>(`/sites/${site}/migration/pages/?status=saved`),
  });
  const pages = (saved.data?.results ?? []).filter((p) => p.selected);
  const isAdmin = useMe().data?.role === "admin";
  const refresh = () => qc.invalidateQueries({ queryKey: ["migration", site] });
  const profiles = useQuery({ queryKey: ["brand-profiles"], queryFn: () => api<BrandReplacementProfile[]>("/migration/profiles/") });
  const rules = useQuery({ queryKey: ["migration", site, "rules"], queryFn: () => api<ReplacementRule[]>(`/sites/${site}/migration/rules/`) });
  const [checked, setChecked] = useState<MigrationDryRun | null>(null);
  const [editing, setEditing] = useState<BrandReplacementProfile | "new" | null>(null);
  const [diffPage, setDiffPage] = useState<number | null>(null);
  const [draft, setDraft] = useState({ find: "", replace: "", kind: "text", match: "phrase", scope: "everywhere", priority: 100 });
  const [paste, setPaste] = useState("");
  const settings = useMutation({
    mutationFn: (body: object) => patch(`/sites/${site}/migration/settings/`, body),
    onSuccess: () => (setChecked(null), refresh()),
    onError: notifyError,
  });
  const add = useMutation({
    mutationFn: () => post(`/sites/${site}/migration/rules/`, draft),
    onSuccess: () => (setDraft({ ...draft, find: "", replace: "" }), setChecked(null), refresh()),
    onError: notifyError,
  });
  const change = useMutation({
    mutationFn: ({ id, ...body }: Partial<ReplacementRule> & { id: number }) => patch(`/sites/${site}/migration/rules/${id}/`, body),
    onSuccess: () => (setChecked(null), refresh()),
    onError: notifyError,
  });
  const remove = useMutation({ mutationFn: (id: number) => api(`/sites/${site}/migration/rules/${id}/`, { method: "DELETE" }), onSuccess: () => (setChecked(null), refresh()) });
  const bulk = useMutation({
    mutationFn: () => post<{ created: number }>(`/sites/${site}/migration/rules/bulk/`, { rules: parsePairs(paste) }),
    onSuccess: (r) => (notifyOk(`${r.created} rules added`), setPaste(""), setChecked(null), refresh()),
    onError: (e) =>
      notifyError(
        e instanceof ApiError && (e.body as { errors?: Record<string, string> }).errors
          ? new Error(`Line ${Object.entries((e.body as { errors: Record<string, string> }).errors)[0].join(": ")}`)
          : e,
      ),
  });
  const dry = useMutation({ mutationFn: () => api<MigrationDryRun>(`/sites/${site}/migration/dry-run/`), onSuccess: setChecked, onError: notifyError });
  const hits = new Map((checked?.rules ?? []).map((r) => [r.source === "rule" ? r.id : `p:${r.find}`, r.hits]));
  const t = m.report.transform;
  return (
    <Stack>
      {editing && <ProfileModal profile={editing} onClose={() => setEditing(null)} />}
      {diffPage !== null && <DiffModal siteId={site} pageId={diffPage} onClose={() => setDiffPage(null)} />}
      <Card withBorder>
        <Group justify="space-between" mb="xs">
          <Text fw={600}>Rebranding</Text>
          <Button size="xs" variant="subtle" onClick={() => setEditing("new")}>
            New profile
          </Button>
        </Group>
        <Group align="flex-end">
          <Select
            label="Brand profile"
            placeholder="None"
            w={280}
            clearable
            data={(profiles.data ?? []).map((p) => ({ value: String(p.id), label: p.name }))}
            value={m.profile ? String(m.profile) : null}
            onChange={(v) => settings.mutate({ profile: v ? Number(v) : null })}
          />
          {m.profile && (
            <Button size="xs" variant="default" onClick={() => setEditing((profiles.data ?? []).find((p) => p.id === m.profile) ?? null)}>
              Edit profile
            </Button>
          )}
        </Group>
      </Card>

      <Card withBorder>
        <Group justify="space-between" mb="xs">
          <Text fw={600}>Replacement rules</Text>
          <Group gap="xs">
            <Tooltip label={isAdmin ? "Regular expressions in the rules" : "Admins switch it"}>
              <div>
                <Switch size="xs" label="Advanced" checked={m.advanced} disabled={!isAdmin} onChange={(e) => settings.mutate({ advanced: e.currentTarget.checked })} />
              </div>
            </Tooltip>
            <Button size="xs" variant="light" onClick={() => dry.mutate()} loading={dry.isPending}>
              Count matches
            </Button>
          </Group>
        </Group>
        <Table fz="sm" verticalSpacing={4}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Find</Table.Th>
              <Table.Th>Replace with</Table.Th>
              <Table.Th>Kind · match · scope</Table.Th>
              <Table.Th w={80}>Priority</Table.Th>
              <Table.Th w={70}>Matches</Table.Th>
              <Table.Th w={80} />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(rules.data ?? []).map((r) => (
              <Table.Tr key={r.id} style={{ opacity: r.enabled ? 1 : 0.5 }}>
                <Table.Td style={{ wordBreak: "break-word" }}>{r.find}</Table.Td>
                <Table.Td style={{ wordBreak: "break-word" }}>
                  {r.replace || (
                    <Text span c="dimmed">
                      (removed)
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Text size="xs">
                    {r.kind} · {r.match} · {r.scope}
                    {r.pages.length ? ` · ${r.pages.length} pages` : ""}
                  </Text>
                </Table.Td>
                <Table.Td>{r.priority}</Table.Td>
                <Table.Td>{checked ? (hits.get(r.id) ?? 0) : "—"}</Table.Td>
                <Table.Td>
                  <Group gap={4} wrap="nowrap">
                    <Switch size="xs" checked={r.enabled} onChange={(e) => change.mutate({ id: r.id, enabled: e.currentTarget.checked })} aria-label={`Use ${r.find}`} />
                    <ActionIcon variant="subtle" color="red" onClick={() => remove.mutate(r.id)} aria-label={`Delete ${r.find}`}>
                      <IconTrash size={14} />
                    </ActionIcon>
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
            <Table.Tr>
              <Table.Td>
                <TextInput size="xs" placeholder="Find" value={draft.find} onChange={(e) => setDraft({ ...draft, find: e.currentTarget.value })} />
              </Table.Td>
              <Table.Td>
                <TextInput size="xs" placeholder="Replace with" value={draft.replace} onChange={(e) => setDraft({ ...draft, replace: e.currentTarget.value })} />
              </Table.Td>
              <Table.Td>
                <Group gap={4} wrap="nowrap">
                  <Select size="xs" w={90} data={KINDS} value={draft.kind} onChange={(v) => v && setDraft({ ...draft, kind: v })} allowDeselect={false} />
                  <Select
                    size="xs"
                    w={130}
                    data={MATCHES.filter((x) => x.value !== "regex" || m.advanced)}
                    value={draft.match}
                    onChange={(v) => v && setDraft({ ...draft, match: v })}
                    allowDeselect={false}
                  />
                  <Select size="xs" w={140} data={SCOPES} value={draft.scope} onChange={(v) => v && setDraft({ ...draft, scope: v })} allowDeselect={false} />
                </Group>
              </Table.Td>
              <Table.Td>
                <NumberInput size="xs" value={draft.priority} onChange={(v) => setDraft({ ...draft, priority: Number(v) || 0 })} />
              </Table.Td>
              <Table.Td />
              <Table.Td>
                <Button size="xs" onClick={() => add.mutate()} loading={add.isPending} disabled={!draft.find.trim()}>
                  Add
                </Button>
              </Table.Td>
            </Table.Tr>
          </Table.Tbody>
        </Table>
        <Textarea
          mt="sm"
          label="Paste rules"
          description="One a line: old => new (or tab-separated, from a spreadsheet). All are checked; none is added if one is wrong."
          autosize
          minRows={2}
          maxRows={8}
          value={paste}
          onChange={(e) => setPaste(e.currentTarget.value)}
        />
        <Group justify="end" mt={6}>
          <Button size="xs" variant="light" onClick={() => bulk.mutate()} loading={bulk.isPending} disabled={!parsePairs(paste).length}>
            Add {parsePairs(paste).length || ""} rules
          </Button>
        </Group>
        {checked && (
          <Alert
            color={Object.keys(checked.leftovers).length ? "yellow" : "teal"}
            variant="light"
            mt="sm"
            title={`${checked.pages_changed} of ${checked.pages} pages would change`}
          >
            {checked.rules
              .filter((r) => r.source === "profile")
              .map((r) => `${r.find}: ${r.hits}`)
              .join(" · ") || "No profile."}
            {Object.keys(checked.leftovers).length > 0 &&
              ` Still there: ${Object.entries(checked.leftovers)
                .map(([k, n]) => `${k} (${n})`)
                .join(", ")}.`}
            {" Build again to apply."}
          </Alert>
        )}
      </Card>

      {t && (t.pages_changed ?? 0) > 0 && (
        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="sm">
          <Card withBorder>
            <Text fw={600} mb={6}>
              Old brand left in the build
            </Text>
            {Object.keys(t.leftovers ?? {}).length === 0 ? (
              <Text size="sm" c="teal">
                Nothing of the old values is left.
              </Text>
            ) : (
              Object.entries(t.leftovers ?? {})
                .slice(0, 12)
                .map(([path, found]) => (
                  <Group key={path} justify="space-between" wrap="nowrap">
                    <Text size="sm" truncate>
                      {path}
                    </Text>
                    <Text size="xs" c="orange">
                      {Object.entries(found)
                        .map(([k, n]) => `${k} ×${n}`)
                        .join(", ")}
                    </Text>
                  </Group>
                ))
            )}
          </Card>
          <Card withBorder>
            <Text fw={600} mb={6}>
              Images to replace by hand
            </Text>
            {(t.brand_images ?? []).length === 0 ? (
              <Text size="sm" c="dimmed">
                No logo or branded image found.
              </Text>
            ) : (
              (t.brand_images ?? []).slice(0, 12).map((b) => (
                <Text key={`${b.page}${b.src}`} size="sm" truncate>
                  {b.src}{" "}
                  <Text span size="xs" c="dimmed">
                    on {b.page}
                  </Text>
                </Text>
              ))
            )}
          </Card>
        </SimpleGrid>
      )}
      {pages.length > 0 && (rules.data?.length || m.profile) ? (
        <Group gap="xs">
          <Text size="sm" c="dimmed">
            See a page's changes:
          </Text>
          {pages.slice(0, 8).map((p) => (
            <Button key={p.id} size="compact-xs" variant="default" onClick={() => setDiffPage(p.id)}>
              {new URL(p.url).pathname}
            </Button>
          ))}
        </Group>
      ) : null}
    </Stack>
  );
}
