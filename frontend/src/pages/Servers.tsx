import { ActionIcon, Alert, Badge, Button, Card, Code, CopyButton, Group, List, Modal, PasswordInput, SegmentedControl, Tooltip, NumberInput, Progress, Select, SimpleGrid, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { IconCheck, IconPencil, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, put, qs, type Job, type Page, type ProvidersResponse, type Server } from "../api";
import { Loading, Pager, StatusBadge, fmtDate } from "../components/common";
import { notifyOk } from "../components/notify";

type ConnectionCheck = { ok: boolean; checks: { label: string; ok: boolean; value: string; hint?: string }[] };

function AddServer({
  providers,
  cloudflare,
  onClose,
}: {
  providers: { value: string; label: string }[];
  cloudflare: { value: string; label: string }[];
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [form, setForm] = useState({
    provider: providers[0]?.value ?? null,
    name: "",
    ingress: "direct",
    tunnel_provider: cloudflare[0]?.value ?? null,
    ipv4: "",
    ssh_host: "",
    ssh_user: "root",
    ssh_port: 22,
    region: "",
    capacity: 25,
  });
  const [password, setPassword] = useState("");
  const [checked, setChecked] = useState<{ target: string; result: ConnectionCheck } | null>(null);
  const tunnel = form.ingress === "cloudflare_tunnel";
  const sshHost = form.ssh_host || form.ipv4;
  const target = `${form.ssh_user}@${sshHost}:${form.ssh_port}`;
  const test = useMutation({
    mutationFn: () =>
      post<ConnectionCheck>("/servers/test_connection/", { host: sshHost, port: form.ssh_port, user: form.ssh_user, password }),
    onSuccess: (result) => {
      setChecked({ target, result });
      if (result.ok) setPassword(""); // the key is installed now; the password is not needed again
    },
  });
  const connectionOk = checked?.target === target && checked.result.ok;
  const add = useMutation({
    mutationFn: () =>
      post<Server>("/servers/", {
        ...form,
        provider: Number(form.provider),
        tunnel_provider: tunnel ? Number(form.tunnel_provider) : null,
        ipv4: form.ipv4 || null,
      }),
    onSuccess: (s) => {
      notifyOk(`${s.name} added — hardening started (firewall, fail2ban, SSH, automatic updates)`);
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
        <SegmentedControl
          value={form.ingress}
          onChange={(v) => set("ingress", v)}
          data={[
            { value: "direct", label: "Public IP" },
            { value: "cloudflare_tunnel", label: "Cloudflare Tunnel (behind NAT)" },
          ]}
        />
        {tunnel ? (
          <>
            <Select
              label="Cloudflare account"
              description="The tunnel is created there; the sites' DNS must be on the same Cloudflare provider"
              data={cloudflare}
              value={form.tunnel_provider}
              onChange={(v) => set("tunnel_provider", v)}
              allowDeselect={false}
            />
            <Text size="xs" c="dimmed">
              No ports to forward: the server connects out to Cloudflare (TCP 7844), and only SSH stays open inbound.
            </Text>
          </>
        ) : (
          <TextInput
            label="Public IPv4"
            description="Where the sites' DNS A records point (behind NAT: the public IP with 80/443 forwarded to this server)"
            value={form.ipv4}
            onChange={(e) => set("ipv4", e.currentTarget.value)}
          />
        )}
        <Group align="flex-start" wrap="nowrap">
          <TextInput
            style={{ flex: 1 }}
            label={tunnel ? "SSH address" : "SSH address (optional)"}
            description={tunnel ? "Where the platform reaches it, e.g. its LAN IP 10.0.60.20" : "If the platform reaches it on another address, e.g. LAN IP 10.0.60.20"}
            value={form.ssh_host}
            onChange={(e) => set("ssh_host", e.currentTarget.value)}
          />
          <NumberInput label="SSH port" description=" " min={1} max={65535} w={110} value={form.ssh_port} onChange={(v) => set("ssh_port", Number(v) || 22)} />
          <TextInput
            label="SSH user"
            description="root or a sudo user"
            w={150}
            value={form.ssh_user}
            onChange={(e) => set("ssh_user", e.currentTarget.value.trim())}
          />
        </Group>
        <PasswordInput
          label="Password (optional)"
          description="Used once to log in and install the platform key below, then forgotten. Leave empty if the key is already on the server."
          value={password}
          onChange={(e) => setPassword(e.currentTarget.value)}
          autoComplete="new-password"
        />
        <Group grow>
          <TextInput label="Region / location" value={form.region} onChange={(e) => set("region", e.currentTarget.value)} />
          <NumberInput label="Sites per server" min={1} value={form.capacity} onChange={(v) => set("capacity", Number(v) || 1)} />
        </Group>
        <Alert variant="light">
          <Text size="sm" mb={6}>
            The platform logs in with this key: enter the password above to install it, or add it yourself to{" "}
            <b>~{form.ssh_user === "root" ? "root" : form.ssh_user}/.ssh/authorized_keys</b> (Debian 12+ or Ubuntu 24.04+). Adding the
            server then sets it up right away: nftables firewall (only SSH, 80, 443 open), fail2ban on SSH, keys-only SSH,
            automatic security updates, Caddy and the deploy user. An independent audit follows; the server takes sites
            only once every check passes.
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
        {checked?.target === target && (
          <Alert color={checked.result.ok ? "teal" : "red"} title={checked.result.ok ? `Connected to ${target}` : `Cannot set up ${target} yet`}>
            <List size="sm" spacing={2} center>
              {checked.result.checks.map((c) => (
                <List.Item key={c.label} icon={c.ok ? <IconCheck size={14} color="var(--mantine-color-teal-6)" /> : <IconX size={14} color="var(--mantine-color-red-6)" />}>
                  {c.label}
                  {c.value && (
                    <Text span size="xs" c="dimmed">
                      {" "}
                      · {c.value}
                    </Text>
                  )}
                  {c.hint && (
                    <Text size="xs" c="red">
                      {c.hint}
                    </Text>
                  )}
                </List.Item>
              ))}
            </List>
          </Alert>
        )}
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="light" onClick={() => test.mutate()} loading={test.isPending} disabled={!sshHost || !form.ssh_user}>
            Test connection
          </Button>
          <Tooltip label="Test the connection first" disabled={connectionOk}>
            <Button
              onClick={() => add.mutate()}
              loading={add.isPending}
              disabled={!connectionOk || !form.provider || !form.name || (tunnel ? !form.ssh_host || !form.tunnel_provider : !form.ipv4)}
            >
              Add
            </Button>
          </Tooltip>
        </Group>
      </Stack>
    </Modal>
  );
}

type Policy = { max_sites_per_subnet24: number | null; max_sites_per_asn: number | null; max_sites_per_provider: number | null };

/** Limits that keep the network spread out; automatic placement never breaks them (a hand pick may, with a warning). */
function PlacementRules() {
  const qc = useQueryClient();
  const policy = useQuery({ queryKey: ["placement-policy"], queryFn: () => api<Policy>("/servers/placement_policy/") });
  const [form, setForm] = useState<Policy | null>(null);
  const value = form ?? policy.data;
  const save = useMutation({
    mutationFn: () => put<Policy>("/servers/placement_policy/", value),
    onSuccess: (p) => {
      qc.setQueryData(["placement-policy"], p);
      setForm(null);
      notifyOk("Placement rules saved");
    },
  });
  if (!value) return null;
  const field = (key: keyof Policy, label: string, description: string) => (
    <NumberInput
      label={label}
      description={description}
      placeholder="No limit"
      min={1}
      value={value[key] ?? ""}
      onChange={(v) => setForm({ ...value, [key]: v === "" ? null : Number(v) })}
    />
  );
  return (
    <Card withBorder>
      <Group justify="space-between" align="flex-start">
        <div>
          <Text fw={600}>Placement rules</Text>
          <Text size="xs" c="dimmed" maw={720}>
            Automatic placement picks the server whose /24, ASN and provider are shared with the fewest network sites, then the
            lightest one, and never breaks these limits: if every server with room would, a new VPS is ordered where it adds the
            least footprint. Hand-picked servers may break them, with a warning.
          </Text>
        </div>
        <Button size="xs" onClick={() => save.mutate()} disabled={!form} loading={save.isPending}>
          Save
        </Button>
      </Group>
      <SimpleGrid cols={{ base: 1, sm: 3 }} mt="sm">
        {field("max_sites_per_subnet24", "Sites per /24", "Most network sites on servers in one /24")}
        {field("max_sites_per_asn", "Sites per ASN", "Most sites in one network (e.g. AS24940 Hetzner)")}
        {field("max_sites_per_provider", "Sites per provider", "Most sites at one hosting provider")}
      </SimpleGrid>
    </Card>
  );
}

function CapacityModal({ server, onClose }: { server: Server; onClose: () => void }) {
  const qc = useQueryClient();
  const [value, setValue] = useState<number>(server.capacity);
  const save = useMutation({
    mutationFn: () => post<Server>(`/servers/${server.id}/capacity/`, { capacity: value }),
    onSuccess: () => {
      notifyOk(`${server.name} may hold ${value} sites`);
      qc.invalidateQueries({ queryKey: ["servers"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={`Capacity of ${server.name}`}>
      <Stack>
        <NumberInput
          label="Sites per server"
          description={`Static sites are light: a 1 vCPU / 1 GB VPS serves 20–30 of them. Now ${server.site_count} on it.`}
          min={Math.max(server.site_count, 1)}
          max={500}
          value={value}
          onChange={(v) => setValue(Number(v) || 1)}
        />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function DeleteServer({ server, onClose }: { server: Server; onClose: () => void }) {
  const qc = useQueryClient();
  const [typed, setTyped] = useState("");
  const own = server.provider_type === "manual";
  const remove = useMutation({
    mutationFn: () =>
      api<{ cleanup_warning?: string }>(`/servers/${server.id}/?confirm=${encodeURIComponent(typed.trim())}`, { method: "DELETE" }),
    onSuccess: (r) => {
      notifyOk(`${server.name} deleted${r.cleanup_warning ? ` — ${r.cleanup_warning}` : ""}`);
      qc.invalidateQueries({ queryKey: ["servers"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={`Delete ${server.name}?`}>
      <Stack>
        <List size="sm" spacing={4}>
          {own ? (
            <List.Item>
              The machine itself stays yours. The platform logs in once more to remove its SSH key, cloudflared and the
              site configs, so it keeps no way in.
            </List.Item>
          ) : server.provider_type === "fake" ? (
            <List.Item>Test server: removed from the platform.</List.Item>
          ) : (
            <List.Item>
              The VPS is destroyed at {server.provider_name}: its disk is gone and billing stops.
            </List.Item>
          )}
          {server.ingress === "cloudflare_tunnel" && <List.Item>Its Cloudflare Tunnel is deleted.</List.Item>}
          <List.Item>The server disappears from the platform. This cannot be undone.</List.Item>
        </List>
        <TextInput label={`Type ${server.name} to confirm`} value={typed} onChange={(e) => setTyped(e.currentTarget.value)} data-autofocus />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button color="red" onClick={() => remove.mutate()} loading={remove.isPending} disabled={typed.trim() !== server.name}>
            Delete
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function Security({ server, onCheck, checking }: { server: Server; onCheck: () => void; checking: boolean }) {
  const sec = server.security ?? {};
  if (sec.fake)
    return (
      <Text size="xs" c="dimmed">
        test node
      </Text>
    );
  const failed = (sec.checks ?? []).filter((c) => !c.ok);
  const badge = !sec.checked_at ? (
    <Badge color="gray" variant="light" radius="sm">
      not checked
    </Badge>
  ) : sec.ok ? (
    <Badge color="teal" variant="light" radius="sm">
      secure
    </Badge>
  ) : (
    <Badge color="red" variant="light" radius="sm">
      {sec.error ? "unreachable" : `${failed.length} issue${failed.length === 1 ? "" : "s"}`}
    </Badge>
  );
  const details = (
    <Stack gap={2}>
      {sec.error && <Text size="xs">{sec.error}</Text>}
      {(sec.checks ?? []).map((c) => (
        <Text key={c.key} size="xs">
          {c.ok ? "✓" : "✗"} {c.label}
          {c.ok ? "" : ` — ${c.hint}`}
        </Text>
      ))}
      {sec.listening_ports && <Text size="xs">Listening: {sec.listening_ports.join(", ")} (firewall allows 22, 80, 443)</Text>}
      {sec.checked_at && <Text size="xs">Checked {fmtDate(sec.checked_at)}</Text>}
    </Stack>
  );
  return (
    <Group gap={4} wrap="nowrap">
      <Tooltip label={details} multiline w={360} disabled={!sec.checked_at}>
        {badge}
      </Tooltip>
      {server.provider_type === "manual" && (
        <Button size="compact-xs" variant="subtle" onClick={onCheck} loading={checking}>
          Check
        </Button>
      )}
    </Group>
  );
}

export default function ServersPage() {
  const qc = useQueryClient();
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<Server | null>(null);
  const [resizing, setResizing] = useState<Server | null>(null);
  const { data, isLoading } = useQuery({
    queryKey: ["servers", page],
    queryFn: () => api<Page<Server>>(`/servers/${qs({ page })}`),
  });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersResponse>("/providers/") });
  const cloudflare = (providers.data?.providers ?? [])
    .filter((p) => p.kind === "dns" && ["cloudflare", "fake"].includes(p.api_type) && p.is_active)
    .map((p) => ({ value: String(p.id), label: `${p.name} (${p.api_type})` }));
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
  const audit = useMutation({
    mutationFn: (id: number) => post<Server>(`/servers/${id}/audit/`),
    onSuccess: (s) => {
      notifyOk(`${s.name}: ${s.security.ok ? "all security checks pass" : "security issues found"}`);
      qc.invalidateQueries({ queryKey: ["servers"] });
    },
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
      <PlacementRules />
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
                <Table.Th>Security</Table.Th>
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
                    {s.ingress === "cloudflare_tunnel" ? (
                      <Badge size="xs" variant="light" color="orange" mr={4}>
                        tunnel
                      </Badge>
                    ) : null}
                    {s.ipv4 ?? "—"}
                    {s.ssh_host && (
                      <Text size="xs" c="dimmed">
                        SSH {s.ssh_host}
                      </Text>
                    )}
                    {(s.asn || s.subnet24) && (
                      <Text size="xs" c="dimmed">
                        {[s.asn, s.subnet24].filter(Boolean).join(" · ")}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>{s.region || "—"}</Table.Td>
                  <Table.Td>
                    <StatusBadge value={s.status} />
                  </Table.Td>
                  <Table.Td>
                    <Security server={s} onCheck={() => audit.mutate(s.id)} checking={audit.isPending && audit.variables === s.id} />
                  </Table.Td>
                  <Table.Td>
                    <Progress value={(100 * s.site_count) / Math.max(1, s.capacity)} size="sm" />
                    <Group gap={4} wrap="nowrap">
                      <Text size="xs" c="dimmed">
                        {s.site_count} / {s.capacity} sites{s.site_count === 0 ? " — idle cost" : ""}
                      </Text>
                      <Tooltip label="Change how many sites it may hold">
                        <ActionIcon size="xs" variant="subtle" onClick={() => setResizing(s)} aria-label={`Capacity of ${s.name}`}>
                          <IconPencil size={12} />
                        </ActionIcon>
                      </Tooltip>
                    </Group>
                  </Table.Td>
                  <Table.Td>{s.monthly_cost}</Table.Td>
                  <Table.Td>{fmtDate(s.created_at)}</Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap">
                      {s.provider_type === "manual" && (
                        <Button size="compact-xs" variant="light" onClick={() => prepare.mutate(s.id)} loading={prepare.isPending && prepare.variables === s.id}>
                          {s.status === "active" ? "Re-apply" : "Prepare"}
                        </Button>
                      )}
                      <Tooltip label="Move or delete its sites first" disabled={s.site_count === 0}>
                        <Button size="compact-xs" variant="subtle" color="red" disabled={s.site_count > 0} onClick={() => setDeleting(s)}>
                          Delete
                        </Button>
                      </Tooltip>
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {data && <Pager count={data.count} page={page} onChange={setPage} />}
      {adding && <AddServer providers={own} cloudflare={cloudflare} onClose={() => setAdding(false)} />}
      {deleting && <DeleteServer server={deleting} onClose={() => setDeleting(null)} />}
      {resizing && <CapacityModal server={resizing} onClose={() => setResizing(null)} />}
    </Stack>
  );
}
