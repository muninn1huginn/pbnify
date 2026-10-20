import { Alert, Button, Code, CopyButton, Group, Modal, NumberInput, Progress, Select, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, qs, type Job, type Page, type ProvidersResponse, type Server } from "../api";
import { Loading, Pager, StatusBadge, fmtDate } from "../components/common";
import { notifyOk } from "../components/notify";

function AddServer({ providers, onClose }: { providers: { value: string; label: string }[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ provider: providers[0]?.value ?? null, name: "", ipv4: "", ssh_host: "", region: "", capacity: 6 });
  const add = useMutation({
    mutationFn: () => post<Server>("/servers/", { ...form, provider: Number(form.provider) }),
    onSuccess: (s) => {
      notifyOk(`${s.name} added — press Prepare to set it up over SSH`);
      qc.invalidateQueries({ queryKey: ["servers"] });
      onClose();
    },
  });
  const set = (k: string, v: unknown) => setForm({ ...form, [k]: v });
  const key = useQuery({ queryKey: ["deploy-key"], queryFn: () => api<{ public_key: string }>("/servers/deploy_key/") });
  return (
    <Modal opened onClose={onClose} title="Add your own server" size="lg">
      <Stack>
        <Select label="Provider" data={providers} value={form.provider} onChange={(v) => set("provider", v)} allowDeselect={false} />
        <TextInput label="Name" placeholder="lxc-demo-1" value={form.name} onChange={(e) => set("name", e.currentTarget.value)} />
        <TextInput
          label="Public IPv4"
          description="Where the sites' DNS A records point (behind NAT: the public IP with 80/443 forwarded to this server)"
          value={form.ipv4}
          onChange={(e) => set("ipv4", e.currentTarget.value)}
        />
        <TextInput
          label="SSH address (optional)"
          description="If the platform reaches the server on another address, e.g. its LAN IP 10.0.60.20"
          value={form.ssh_host}
          onChange={(e) => set("ssh_host", e.currentTarget.value)}
        />
        <Group grow>
          <TextInput label="Region / location" value={form.region} onChange={(e) => set("region", e.currentTarget.value)} />
          <NumberInput label="Sites per server" min={1} value={form.capacity} onChange={(v) => set("capacity", Number(v) || 1)} />
        </Group>
        <Alert variant="light">
          <Text size="sm" mb={6}>
            Before Prepare: add this key to <b>/root/.ssh/authorized_keys</b> on the server (Debian 12 or Ubuntu 24.04).
            Prepare then installs Caddy, the firewall and the deploy user with Ansible.
          </Text>
          <Group gap={6} wrap="nowrap" align="flex-start">
            <Code block style={{ flex: 1, wordBreak: "break-all", whiteSpace: "pre-wrap" }}>
              {key.data?.public_key ?? "…"}
            </Code>
            <CopyButton value={key.data?.public_key ?? ""}>
              {({ copied, copy }) => (
                <Button size="compact-xs" variant="light" onClick={copy}>
                  {copied ? "Copied" : "Copy"}
                </Button>
              )}
            </CopyButton>
          </Group>
        </Alert>
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => add.mutate()} loading={add.isPending} disabled={!form.provider || !form.name || !form.ipv4}>
            Add
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export default function ServersPage() {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const { data, isLoading } = useQuery({
    queryKey: ["servers", page],
    queryFn: () => api<Page<Server>>(`/servers/${qs({ page })}`),
  });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersResponse>("/providers/") });
  const own = (providers.data?.providers ?? [])
    .filter((p) => p.kind === "hosting" && p.api_type === "manual")
    .map((p) => ({ value: String(p.id), label: p.name }));
  const prepare = useMutation({
    mutationFn: (id: number) => post<Job>(`/servers/${id}/prepare/`),
    onSuccess: (j) => {
      notifyOk(`Prepare job #${j.id}: ${j.status}${j.error ? ` — ${j.error}` : ""}`);
      qc.invalidateQueries({ queryKey: ["servers"] });
    },
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/servers/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Server removed"), qc.invalidateQueries({ queryKey: ["servers"] })),
  });
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Servers</Title>
        {own.length > 0 ? (
          <Button onClick={() => setAdding(true)}>Add server</Button>
        ) : (
          <Text size="sm" c="dimmed">
            To add a server you already run, create an "Own server (no API)" provider on{" "}
            <Link to="/providers">Providers</Link>.
          </Text>
        )}
      </Group>
      {isLoading ? (
        <Loading />
      ) : (
        <Table.ScrollContainer minWidth={900}>
          <Table striped verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Name</Table.Th>
                <Table.Th>Provider</Table.Th>
                <Table.Th>IPv4</Table.Th>
                <Table.Th>Region</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th w={160}>Load</Table.Th>
                <Table.Th>$/month</Table.Th>
                <Table.Th>Created</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data?.results.map((s) => (
                <Table.Tr key={s.id}>
                  <Table.Td fw={500}>{s.name}</Table.Td>
                  <Table.Td>{s.provider_name}</Table.Td>
                  <Table.Td>
                    {s.ipv4 ?? "—"}
                    {s.ssh_host && (
                      <Text size="xs" c="dimmed">
                        SSH {s.ssh_host}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>{s.region || "—"}</Table.Td>
                  <Table.Td>
                    <StatusBadge value={s.status} />
                  </Table.Td>
                  <Table.Td>
                    <Progress value={(100 * s.site_count) / Math.max(1, s.capacity)} size="sm" />
                    <Text size="xs" c="dimmed">
                      {s.site_count} / {s.capacity} sites{s.site_count === 0 ? " — idle cost" : ""}
                    </Text>
                  </Table.Td>
                  <Table.Td>{s.monthly_cost}</Table.Td>
                  <Table.Td>{fmtDate(s.created_at)}</Table.Td>
                  <Table.Td>
                    {s.provider_type === "manual" && (
                      <Group gap={4} wrap="nowrap">
                        <Button size="compact-xs" variant="light" onClick={() => prepare.mutate(s.id)} loading={prepare.isPending && prepare.variables === s.id}>
                          {s.status === "active" ? "Re-apply" : "Prepare"}
                        </Button>
                        <Button size="compact-xs" variant="subtle" color="red" disabled={s.site_count > 0} onClick={() => remove.mutate(s.id)}>
                          Remove
                        </Button>
                      </Group>
                    )}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {data && <Pager count={data.count} page={page} onChange={setPage} />}
      {adding && <AddServer providers={own} onClose={() => setAdding(false)} />}
    </Stack>
  );
}
