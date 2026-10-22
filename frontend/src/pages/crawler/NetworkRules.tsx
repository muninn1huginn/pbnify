/** Rules by client address: every request from a Network Sources group answered alike, whatever its User-Agent
 * (search engines exempt). On for every site, or set for chosen sites, a project or a share of them; like any
 * change, the sites then wait for an apply. */
import { ActionIcon, Alert, Anchor, Badge, Button, Card, Checkbox, Group, Modal, NumberInput, Select, Stack, Switch, Table, Text, Textarea, TextInput, Tooltip } from "@mantine/core";
import { IconPencil, IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, patch, post, type CrawlerAction, type NetworkRule } from "../../api";
import { notifyOk } from "../../components/notify";
import { SetForSites } from "./SetForSites";
import { NETWORK_ACTIONS, QueryState, sourceGroups, useInvalidate, useNetworkRules, useSources } from "./shared";

const EMPTY: Partial<NetworkRule> = { name: "", group: "", action: "forbid", enabled: false, retry_after: 3600, notes: "" };

function NetworkRuleModal({ rule, groups, onClose }: { rule: Partial<NetworkRule>; groups: ReturnType<typeof sourceGroups>; onClose: () => void }) {
  const invalidate = useInvalidate();
  const [form, setForm] = useState<Partial<NetworkRule>>(rule);
  const set = (k: keyof NetworkRule, v: unknown) => setForm((f) => ({ ...f, [k]: v }));
  const save = useMutation({
    mutationFn: () => (form.id ? patch(`/crawler/network-rules/${form.id}/`, form) : post("/crawler/network-rules/", form)),
    onSuccess: () => (notifyOk("Saved. Apply to send it to the servers."), invalidate(), onClose()),
  });
  return (
    <Modal opened onClose={onClose} title={form.id ? `Network rule: ${rule.name}` : "New network rule"} size="lg">
      <Stack>
        <TextInput label="Name" placeholder="e.g. Ahrefs addresses" value={form.name} onChange={(e) => set("name", e.currentTarget.value)} required />
        <Select
          label="Addresses"
          description="A Network Sources group: its enabled networks when a config is generated, so new addresses in it reach the sites with the next apply"
          placeholder={groups.length ? "Pick a group" : "No groups yet: add addresses with a group on Network Sources"}
          data={groups.map(([g, n]) => ({ value: g, label: `${g} · ${n.enabled} of ${n.all} enabled` }))}
          value={form.group || null}
          onChange={(v) => set("group", v ?? "")}
          searchable
          required
        />
        <Select label="Answer" data={NETWORK_ACTIONS} value={form.action} allowDeselect={false} onChange={(v) => set("action", v)} />
        {form.action === "unavailable" && (
          <NumberInput label="Retry-After, s" description="sent with the 503" min={1} value={form.retry_after} onChange={(v) => set("retry_after", Number(v))} />
        )}
        <Textarea label="Notes" autosize minRows={2} value={form.notes} onChange={(e) => set("notes", e.currentTarget.value)} />
        <Switch
          label="Enabled for every site"
          description="Off: the rule acts only on sites that set it (Set for sites…)"
          checked={form.enabled}
          onChange={(e) => set("enabled", e.currentTarget.checked)}
        />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!form.name?.trim() || !form.group}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export function NetworkRules() {
  const rules = useNetworkRules();
  const sources = useSources();
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState<Partial<NetworkRule> | null>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const [settingSites, setSettingSites] = useState(false);
  const update = useMutation({
    mutationFn: ({ id, ...body }: Partial<NetworkRule> & { id: number }) => patch(`/crawler/network-rules/${id}/`, body),
    onSuccess: invalidate,
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/crawler/network-rules/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Network rule deleted"), invalidate()),
  });
  const bulk = useMutation({
    mutationFn: (body: { enabled?: boolean; action?: CrawlerAction }) => post<{ updated: number }>("/crawler/network-rules/bulk/", { ids: picked, ...body }),
    onSuccess: (r) => (notifyOk(`${r.updated} network rules changed`), setPicked([]), invalidate()),
  });
  if (!rules.data) return <QueryState query={rules} what="the network rules" />;
  const groups = sourceGroups(sources.data);
  const toggle = (id: number) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <Card withBorder>
      <Stack gap="sm">
        <Group justify="space-between" align="start">
          <div>
            <Text fw={600}>By address</Text>
            <Text size="sm" c="dimmed" maw={760}>
              Every request from a group of{" "}
              <Anchor component={Link} to="?tab=sources" size="sm">
                Network Sources
              </Anchor>{" "}
              gets this answer, whatever its User-Agent, ahead of the User-Agent rules and A/B tests. Search engines' User-Agents are still exempt.
            </Text>
          </div>
          <Button leftSection={<IconPlus size={16} />} variant="light" onClick={() => setEditing(EMPTY)}>
            Add network rule
          </Button>
        </Group>
        {settingSites && (
          <SetForSites network rules={rules.data.filter((r) => picked.includes(r.id))} opened onClose={() => setSettingSites(false)} onDone={() => setPicked([])} />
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
              <Select size="xs" placeholder="Set answer…" data={NETWORK_ACTIONS} value={null} onChange={(v) => v && bulk.mutate({ action: v as CrawlerAction })} w={220} />
              <Button size="xs" variant="light" color="violet" onClick={() => setSettingSites(true)}>
                Set for sites…
              </Button>
              <Button size="xs" variant="subtle" onClick={() => setPicked([])}>
                Clear
              </Button>
            </Group>
          </Card>
        )}
        {rules.data.length === 0 ? (
          <Alert variant="light" color="gray">
            No network rules. Add the addresses on Network Sources with one group name (a whole pool at once), then add a rule for that group here.
          </Alert>
        ) : (
          <Table.ScrollContainer minWidth={720}>
            <Table striped highlightOnHover verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th w={32}>
                    <Checkbox
                      checked={rules.data.every((r) => picked.includes(r.id))}
                      onChange={(e) => setPicked(e.currentTarget.checked ? rules.data.map((r) => r.id) : [])}
                      aria-label="Select all network rules"
                    />
                  </Table.Th>
                  <Table.Th>Rule</Table.Th>
                  <Table.Th>Addresses</Table.Th>
                  <Table.Th>Answer</Table.Th>
                  <Table.Th>On</Table.Th>
                  <Table.Th>Site overrides</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {rules.data.map((r) => (
                  <Table.Tr key={r.id}>
                    <Table.Td>
                      <Checkbox checked={picked.includes(r.id)} onChange={() => toggle(r.id)} aria-label={`Select ${r.name}`} />
                    </Table.Td>
                    <Table.Td fw={500}>{r.name}</Table.Td>
                    <Table.Td>
                      <Group gap={6} wrap="nowrap">
                        <Badge variant="outline" tt="none">
                          {r.group}
                        </Badge>
                        {r.networks ? (
                          <Text size="xs" c="dimmed">
                            {r.networks} network{r.networks === 1 ? "" : "s"}
                          </Text>
                        ) : (
                          <Tooltip label="No enabled network in the group: the rule answers nobody">
                            <Text size="xs" c="orange">
                              no enabled network
                            </Text>
                          </Tooltip>
                        )}
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      <Select
                        size="xs"
                        w={200}
                        data={NETWORK_ACTIONS}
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
                          onClick={() => window.confirm(`Delete the network rule ${r.name}? Sites that set it lose that setting.`) && remove.mutate(r.id)}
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
      {editing && <NetworkRuleModal rule={editing} groups={groups} onClose={() => setEditing(null)} />}
    </Card>
  );
}
