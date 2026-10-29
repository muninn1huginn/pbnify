/** Gates: sites open only to the clients chosen (bots by User-Agent, published IP lists, Network Sources groups);
 * everyone else, people and search engines included, gets the template's answer. The platform's own address and the
 * node itself always get through. And the published IP lists, read from their URLs daily: the shipped ones and any
 * added in the same form. Like any change, the sites then wait for an apply. */
import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Group,
  Modal,
  MultiSelect,
  NumberInput,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Tooltip,
} from "@mantine/core";
import {
  IconPencil,
  IconPlus,
  IconRefresh,
  IconTrash,
} from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import {
  api,
  patch,
  post,
  type AccessGate,
  type CrawlerOverview,
  type IpList,
} from "../../api";
import { ago } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { SitesMultiSelect } from "./SiteSelect";
import {
  QueryState,
  sourceGroups,
  useGates,
  useInvalidate,
  useIpLists,
  useRules,
  useSources,
  useTemplates,
} from "./shared";

const EMPTY: Partial<AccessGate> = {
  name: "",
  enabled: true,
  rules: [],
  lists: [],
  groups: [],
  retry_after: 3600,
  notes: "",
  site_ids: [],
};

function GateModal({
  gate,
  overview,
  onClose,
}: {
  gate: Partial<AccessGate>;
  overview: CrawlerOverview;
  onClose: () => void;
}) {
  const invalidate = useInvalidate();
  const rules = useRules();
  const lists = useIpLists();
  const sources = useSources();
  const templates = useTemplates();
  const [form, setForm] = useState<Partial<AccessGate>>(gate);
  const set = (k: keyof AccessGate, v: unknown) =>
    setForm((f) => ({ ...f, [k]: v }));
  const save = useMutation({
    mutationFn: () =>
      form.id
        ? patch(`/crawler/gates/${form.id}/`, form)
        : post("/crawler/gates/", form),
    onSuccess: () => (
      notifyOk("Saved. Apply to send it to the servers."),
      invalidate(),
      onClose()
    ),
    onError: notifyError,
  });
  const pages = (templates.data ?? []).filter(
    (t) => t.current && overview.gate_statuses.includes(t.status),
  );
  const page = pages.find((t) => t.id === form.template);
  const letsIn =
    (form.rules?.length ?? 0) +
    (form.lists?.length ?? 0) +
    (form.groups?.length ?? 0);
  return (
    <Modal
      opened
      onClose={onClose}
      title={form.id ? `Gate: ${gate.name}` : "New gate"}
      size="xl"
    >
      <Stack>
        <TextInput
          label="Name"
          placeholder="e.g. Googlebot only"
          value={form.name}
          onChange={(e) => set("name", e.currentTarget.value)}
          required
        />
        <Text size="sm" fw={600}>
          The sites stay open only to
        </Text>
        <MultiSelect
          label="Bots, by User-Agent"
          description="Any rule of the registry, search engines too. A User-Agent is anyone's word: an IP list is the sure way"
          placeholder="Pick bots"
          data={(rules.data ?? []).map((r) => ({
            value: String(r.id),
            label: r.name,
          }))}
          value={(form.rules ?? []).map(String)}
          onChange={(v) => set("rules", v.map(Number))}
          searchable
          clearable
        />
        <MultiSelect
          label="Published IP lists"
          description="By address, read from the owner's list daily (a changed list reaches the sites by itself)"
          placeholder="Pick lists"
          data={(lists.data ?? []).map((l) => ({
            value: String(l.id),
            label: `${l.label || l.name} · ${l.prefixes} networks`,
            disabled: !l.prefixes,
          }))}
          value={(form.lists ?? []).map(String)}
          onChange={(v) => set("lists", v.map(Number))}
          searchable
          clearable
        />
        <MultiSelect
          label="Network Sources groups"
          description={
            <>
              By address: your own (an office, a VPN) to see the sites yourself.
              Groups are made on{" "}
              <Anchor component={Link} to="?tab=sources" size="xs">
                Network Sources
              </Anchor>
            </>
          }
          placeholder="Pick groups"
          data={sourceGroups(sources.data).map(([g, n]) => ({
            value: g,
            label: `${g} · ${n.enabled} enabled`,
            disabled: !n.enabled,
          }))}
          value={form.groups ?? []}
          onChange={(v) => set("groups", v)}
          searchable
          clearable
        />
        <Select
          label="Everyone else gets"
          description="People and search engines not picked above too. The platform's own checks always get through"
          placeholder="Pick a template"
          data={pages.map((t) => ({
            value: String(t.id),
            label: `${t.status} · ${t.name}`,
          }))}
          value={form.template ? String(form.template) : null}
          onChange={(v) => set("template", v ? Number(v) : undefined)}
          searchable
          required
        />
        {page?.status === 503 && (
          <NumberInput
            label="Retry-After, s"
            min={1}
            value={form.retry_after}
            onChange={(v) => set("retry_after", Number(v))}
          />
        )}
        <SitesMultiSelect
          label="Sites behind the gate"
          description="A site is behind one gate at most"
          value={(form.site_ids ?? []).map(String)}
          onChange={(v) => set("site_ids", v.map(Number))}
        />
        <Textarea
          label="Notes"
          autosize
          minRows={2}
          value={form.notes}
          onChange={(e) => set("notes", e.currentTarget.value)}
        />
        <Switch
          label="Enabled"
          description="Off: its sites are open as before"
          checked={form.enabled}
          onChange={(e) => set("enabled", e.currentTarget.checked)}
        />
        {letsIn === 0 && (
          <Alert variant="light" color="orange">
            Pick at least one bot, list or group: a gate that lets no one in
            closes the sites to everyone but the platform.
          </Alert>
        )}
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            onClick={() => save.mutate()}
            loading={save.isPending}
            disabled={!form.name?.trim() || !form.template || letsIn === 0}
          >
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

type CatalogueEntry = {
  name: string;
  label: string;
  url: string;
  note: string;
};
const OWN = "__own__";

function IpListModal({ onClose }: { onClose: () => void }) {
  const invalidate = useInvalidate();
  const catalogue = useQuery({
    queryKey: ["crawler-ip-lists", "catalogue"],
    queryFn: () => api<CatalogueEntry[]>("/crawler/ip-lists/catalogue/"),
  });
  const [picked, setPicked] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", label: "", url: "" });
  const own = picked === OWN;
  const entry = catalogue.data?.find((c) => c.name === picked);
  const body = own
    ? form
    : entry
      ? { name: entry.name, label: entry.label, url: entry.url }
      : null;
  const save = useMutation({
    mutationFn: () => post<IpList>("/crawler/ip-lists/", body),
    onSuccess: (l) => (
      l.error
        ? notifyError(new Error(`Added, but not read: ${l.error}`))
        : notifyOk(`${l.label || l.name}: ${l.prefixes} networks`),
      invalidate(),
      onClose()
    ),
    onError: notifyError,
  });
  return (
    <Modal opened onClose={onClose} title="Add an IP list">
      <Stack>
        <Text size="sm" c="dimmed">
          Big bots publish the addresses they crawl from. Add such a list here,
          then pick it in a gate: the sites open to those addresses. It is read
          again every day.
        </Text>
        <Select
          label="Which list"
          placeholder={
            catalogue.data?.length === 0
              ? "Every known list is added: use your own link"
              : "Pick a list"
          }
          data={[
            ...(catalogue.data ?? []).map((c) => ({
              value: c.name,
              label: c.label,
            })),
            { value: OWN, label: "Other: my own link…" },
          ]}
          value={picked}
          onChange={setPicked}
          allowDeselect={false}
        />
        {entry && (
          <Alert variant="light" color={entry.note ? "orange" : "blue"} py={6}>
            <Text size="xs">{entry.note || "Ready to add."}</Text>
            <Text size="xs" c="dimmed">
              {entry.url}
            </Text>
          </Alert>
        )}
        {own && (
          <>
            <TextInput
              label="Link to the list"
              description='A JSON file the bot&#39;s owner publishes, like Google&#39;s: {"prefixes": [{"ipv4Prefix": "66.249.64.0/27"}, …]}'
              placeholder="https://example.com/bot-ips.json"
              value={form.url}
              onChange={(e) => setForm({ ...form, url: e.currentTarget.value })}
              required
            />
            <TextInput
              label="Short name"
              description="Lowercase. Use the bot's name (e.g. claudebot): Traffic then counts its visits from these addresses as verified"
              placeholder="e.g. claudebot"
              value={form.name}
              onChange={(e) =>
                setForm({ ...form, name: e.currentTarget.value.toLowerCase() })
              }
              required
            />
            <TextInput
              label="Label"
              placeholder="e.g. Anthropic: ClaudeBot"
              value={form.label}
              onChange={(e) =>
                setForm({ ...form, label: e.currentTarget.value })
              }
            />
          </>
        )}
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            onClick={() => save.mutate()}
            loading={save.isPending}
            disabled={!body || !body.name.trim() || !body.url.trim()}
          >
            Add and read
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function IpLists() {
  const lists = useIpLists();
  const invalidate = useInvalidate();
  const [adding, setAdding] = useState(false);
  const refresh = useMutation({
    mutationFn: (id: number) =>
      post<IpList>(`/crawler/ip-lists/${id}/refresh/`),
    onSuccess: (l) => (
      l.error
        ? notifyError(new Error(l.error))
        : notifyOk(`${l.label || l.name}: ${l.prefixes} networks`),
      invalidate()
    ),
    onError: notifyError,
  });
  const remove = useMutation({
    mutationFn: (id: number) =>
      api(`/crawler/ip-lists/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("List deleted"), invalidate()),
    onError: notifyError,
  });
  if (!lists.data) return <QueryState query={lists} what="the IP lists" />;
  return (
    <Card withBorder>
      <Stack gap="sm">
        <Group justify="space-between" align="start">
          <div>
            <Text fw={600}>Published IP lists</Text>
            <Text size="sm" c="dimmed" maw={760}>
              The addresses bots' owners publish, read from their URLs every
              day; the last good list stays when a read fails. Any list in the
              same JSON form can be added.
            </Text>
          </div>
          <Button
            leftSection={<IconPlus size={16} />}
            variant="light"
            onClick={() => setAdding(true)}
          >
            Add list
          </Button>
        </Group>
        <Table.ScrollContainer minWidth={720}>
          <Table striped verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>List</Table.Th>
                <Table.Th>Networks</Table.Th>
                <Table.Th>Read</Table.Th>
                <Table.Th>Gates</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {lists.data.map((l) => (
                <Table.Tr key={l.id}>
                  <Table.Td>
                    <Text size="sm" fw={500}>
                      {l.label || l.name}
                    </Text>
                    <Anchor
                      href={l.url}
                      target="_blank"
                      rel="noreferrer"
                      size="xs"
                      c="dimmed"
                    >
                      {l.url}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>{l.prefixes || "—"}</Table.Td>
                  <Table.Td>
                    {l.error ? (
                      <Tooltip label={l.error} multiline maw={400}>
                        <Text size="xs" c="red">
                          failed
                          {l.fetched_at
                            ? `; last good ${ago(l.fetched_at)}`
                            : ""}
                        </Text>
                      </Tooltip>
                    ) : (
                      <Text size="xs" c="dimmed">
                        {l.fetched_at ? ago(l.fetched_at) : "not yet"}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>{l.gates || "—"}</Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap">
                      <ActionIcon
                        variant="subtle"
                        aria-label="Read now"
                        loading={
                          refresh.isPending && refresh.variables === l.id
                        }
                        onClick={() => refresh.mutate(l.id)}
                      >
                        <IconRefresh size={16} />
                      </ActionIcon>
                      {!l.builtin && (
                        <ActionIcon
                          variant="subtle"
                          color="red"
                          aria-label="Delete"
                          onClick={() =>
                            window.confirm(
                              `Delete the list ${l.label || l.name}?`,
                            ) && remove.mutate(l.id)
                          }
                        >
                          <IconTrash size={16} />
                        </ActionIcon>
                      )}
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Stack>
      {adding && <IpListModal onClose={() => setAdding(false)} />}
    </Card>
  );
}

export function GatesTab({ overview }: { overview: CrawlerOverview }) {
  const gates = useGates();
  const rules = useRules();
  const lists = useIpLists();
  const templates = useTemplates();
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState<Partial<AccessGate> | null>(null);
  const update = useMutation({
    mutationFn: ({ id, ...body }: Partial<AccessGate> & { id: number }) =>
      patch(`/crawler/gates/${id}/`, body),
    onSuccess: invalidate,
    onError: notifyError,
  });
  const remove = useMutation({
    mutationFn: (id: number) =>
      api(`/crawler/gates/${id}/`, { method: "DELETE" }),
    onSuccess: () => (
      notifyOk("Gate deleted: apply to open its sites again"),
      invalidate()
    ),
  });
  if (!gates.data) return <QueryState query={gates} what="the gates" />;
  const ruleName = new Map((rules.data ?? []).map((r) => [r.id, r.name]));
  const listName = new Map(
    (lists.data ?? []).map((l) => [l.id, l.label || l.name]),
  );
  const pageName = new Map(
    (templates.data ?? []).map((t) => [t.id, `${t.status} · ${t.name}`]),
  );
  return (
    <Stack>
      <Card withBorder>
        <Stack gap="sm">
          <Group justify="space-between" align="start">
            <div>
              <Text fw={600}>Open only to</Text>
              <Text size="sm" c="dimmed" maw={760}>
                A gate opens its sites only to the bots, IP lists and groups it
                names; everyone else — people and other search engines too —
                gets its template. It comes before every other rule; the
                platform's own checks always get through.
              </Text>
            </div>
            <Button
              leftSection={<IconPlus size={16} />}
              variant="light"
              onClick={() => setEditing(EMPTY)}
            >
              Add gate
            </Button>
          </Group>
          {gates.data.length === 0 ? (
            <Alert variant="light" color="gray">
              No gates: every site is open to everyone the rules do not answer.
            </Alert>
          ) : (
            <Table.ScrollContainer minWidth={760}>
              <Table striped highlightOnHover verticalSpacing="xs">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Gate</Table.Th>
                    <Table.Th>Open to</Table.Th>
                    <Table.Th>Everyone else</Table.Th>
                    <Table.Th>Sites</Table.Th>
                    <Table.Th>On</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {gates.data.map((g) => (
                    <Table.Tr key={g.id}>
                      <Table.Td fw={500}>{g.name}</Table.Td>
                      <Table.Td>
                        <Group gap={4}>
                          {g.rules.map((id) => (
                            <Badge key={`r${id}`} variant="light" tt="none">
                              {ruleName.get(id) ?? `#${id}`}
                            </Badge>
                          ))}
                          {g.lists.map((id) => (
                            <Badge
                              key={`l${id}`}
                              variant="light"
                              color="teal"
                              tt="none"
                            >
                              {listName.get(id) ?? `#${id}`}
                            </Badge>
                          ))}
                          {g.groups.map((name) => (
                            <Badge key={`g${name}`} variant="outline" tt="none">
                              {name}
                            </Badge>
                          ))}
                        </Group>
                      </Table.Td>
                      <Table.Td>{pageName.get(g.template) ?? "—"}</Table.Td>
                      <Table.Td>{g.site_ids.length || "—"}</Table.Td>
                      <Table.Td>
                        <Switch
                          checked={g.enabled}
                          onChange={(e) =>
                            update.mutate({
                              id: g.id,
                              enabled: e.currentTarget.checked,
                            })
                          }
                          aria-label="Enabled"
                        />
                      </Table.Td>
                      <Table.Td>
                        <Group gap={4} wrap="nowrap">
                          <ActionIcon
                            variant="subtle"
                            onClick={() => setEditing(g)}
                            aria-label="Edit"
                          >
                            <IconPencil size={16} />
                          </ActionIcon>
                          <ActionIcon
                            variant="subtle"
                            color="red"
                            aria-label="Delete"
                            onClick={() =>
                              window.confirm(
                                `Delete the gate ${g.name}? Its sites open to everyone again after an apply.`,
                              ) && remove.mutate(g.id)
                            }
                          >
                            <IconTrash size={16} />
                          </ActionIcon>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )}
        </Stack>
        {editing && (
          <GateModal
            gate={editing}
            overview={overview}
            onClose={() => setEditing(null)}
          />
        )}
      </Card>
      <IpLists />
    </Stack>
  );
}
