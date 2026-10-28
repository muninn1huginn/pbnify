import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Box,
  Button,
  Card,
  Code,
  Collapse,
  CopyButton,
  Group,
  List,
  Modal,
  NumberInput,
  PasswordInput,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
  Tooltip,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconChartBar,
  IconCheck,
  IconClockQuestion,
  IconCoin,
  IconFolder,
  IconPencil,
  IconPlayerPause,
  IconRoute,
  IconSearch,
  IconServer,
  IconShieldCheck,
  IconStack2,
  IconTool,
  IconTrash,
  IconX,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, post, put, qs, type Job, type Page, type ProvidersResponse, type Server, type ServerResources } from "../api";
import { Meter, StateBar, VIZ_CSS } from "../components/charts";
import { CsvButton } from "../components/Export";
import ServerCostModal from "../components/ServerCostModal";
import type { CsvColumn } from "../lib/csv";
import { Loading, Pager, ago, fmtDate } from "../components/common";
import { notifyError, notifyOk } from "../components/notify";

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
            server then sets it up right away: nftables firewall (only SSH, 80, 443 open; SSH rate-limited per address
            except for the platform), fail2ban on SSH, keys-only SSH for this login and the deploy user alone, root&apos;s
            password locked, automatic updates with a nightly reboot when one waits, time sync, Caddy and the deploy user.
            An independent audit follows, and again every day; the server takes sites only once every check passes.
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

type Policy = {
  max_sites_per_subnet24: number | null;
  max_sites_per_asn: number | null;
  max_sites_per_provider: number | null;
  /** most network sites on one DNS account: Cloudflare gives an account one NS pair for all its zones */
  max_sites_per_dns_account: number | null;
  /** move a dead server's sites to other servers after this many hours down (null: never) */
  failover_after_hours: number | null;
  /** admins: each active DNS account, its NS pair and the network sites on it */
  dns_accounts?: { id: number; name: string; api_type: string; nameservers: string; sites: number }[];
};

/** Limits that keep the network spread out; automatic placement never breaks them (a hand pick may, with a warning). */
function PlacementRules() {
  const qc = useQueryClient();
  const policy = useQuery({ queryKey: ["placement-policy"], queryFn: () => api<Policy>("/servers/placement_policy/") });
  const [form, setForm] = useState<Policy | null>(null);
  const value = form ?? policy.data;
  const save = useMutation({
    mutationFn: () => {
      const { dns_accounts: _, ...limits } = value ?? ({} as Policy);
      return put<Policy>("/servers/placement_policy/", limits);
    },
    onSuccess: (p) => {
      qc.setQueryData(["placement-policy"], p);
      setForm(null);
      notifyOk("Placement rules saved");
    },
  });
  if (!value) return null;
  const field = (key: Exclude<keyof Policy, "dns_accounts">, label: string, description: string) => (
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
    <Stack gap="sm">
      <Group justify="space-between" align="flex-start" wrap="nowrap">
        <Text size="xs" c="dimmed" maw={720}>
          Automatic placement picks the server whose /24, ASN and provider are shared with the fewest network sites, then the
          lightest one, and never breaks these limits: if every server with room would, a new VPS is ordered where it adds the
          least footprint. Hand-picked servers may break them, with a warning. A domain goes to the DNS account with the fewest
          network sites: Cloudflare gives every zone of an account the same NS pair, and anyone can see it.
        </Text>
        <Button size="xs" onClick={() => save.mutate()} disabled={!form} loading={save.isPending}>
          Save
        </Button>
      </Group>
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
        {field("max_sites_per_subnet24", "Sites per /24", "Most network sites on servers in one /24")}
        {field("max_sites_per_asn", "Sites per ASN", "Most sites in one network (e.g. AS24940 Hetzner)")}
        {field("max_sites_per_provider", "Sites per provider", "Most sites at one hosting provider")}
        {field("max_sites_per_dns_account", "Sites per DNS account", "Most sites on one NS pair (a Cloudflare account has one)")}
      </SimpleGrid>
      {!!value.dns_accounts?.length && (
        <Table withTableBorder fz="sm" maw={720}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>DNS account</Table.Th>
              <Table.Th>NS pair its zones get</Table.Th>
              <Table.Th>Network sites</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {value.dns_accounts.map((a) => {
              const over = value.max_sites_per_dns_account != null && a.sites > value.max_sites_per_dns_account;
              return (
                <Table.Tr key={a.id}>
                  <Table.Td>
                    {a.name}{" "}
                    <Text span size="xs" c="dimmed">
                      ({a.api_type})
                    </Text>
                  </Table.Td>
                  <Table.Td>{a.nameservers ? <Code>{a.nameservers}</Code> : <Text span size="xs" c="dimmed">no zone yet</Text>}</Table.Td>
                  <Table.Td>
                    <Text span c={over ? "red" : a.sites > 1 ? "orange" : undefined} fw={a.sites > 1 ? 600 : undefined}>
                      {a.sites}
                    </Text>
                    {over && (
                      <Text span size="xs" c="red">
                        {" "}
                        over the limit
                      </Text>
                    )}
                  </Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      )}
      <NumberInput
        label="Move sites off a dead server after, hours"
        description="When every site on a server has been down this long, each one is moved to the server placement would pick (a tunnel server only takes its Cloudflare account's domains). At most once a day per site; the old copy is removed when the server is back. Empty: never."
        placeholder="Off"
        min={1}
        max={168}
        maw={520}
        value={value.failover_after_hours ?? ""}
        onChange={(v) => setForm({ ...value, failover_after_hours: v === "" ? null : Number(v) })}
      />
    </Stack>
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

// --- list ---------------------------------------------------------------------------------------
type State = "failing" | "warning" | "unchecked" | "ok" | "inactive";
const STATE: Record<State, { label: string; color: string; icon: typeof IconCheck; rank: number }> = {
  failing: { label: "Needs a fix", color: "#d03b3b", icon: IconX, rank: 0 },
  warning: { label: "Warning", color: "#fab219", icon: IconAlertTriangle, rank: 1 },
  unchecked: { label: "Not audited", color: "#898781", icon: IconClockQuestion, rank: 2 },
  ok: { label: "Healthy", color: "#0ca30c", icon: IconCheck, rank: 3 },
  inactive: { label: "Off", color: "#c3c2b7", icon: IconPlayerPause, rank: 4 },
};
const ORDER: State[] = ["failing", "warning", "unchecked", "ok", "inactive"];
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** One state per server for the list, worst first, and why. */
function stateOf(s: Server): { state: State; reason: string } {
  const sec = s.security ?? {};
  const failed = (sec.checks ?? []).filter((c) => !c.ok);
  if (s.status === "error") return { state: "failing", reason: "Setup failed: run Prepare again, its job says why" };
  if (s.status === "deleted") return { state: "inactive", reason: "Deleted" };
  if (s.status === "draining") return { state: "inactive", reason: "Draining: takes no new sites" };
  if (sec.error) return { state: "failing", reason: `Unreachable: ${sec.error}` };
  if (sec.checked_at && !sec.ok) return { state: "failing", reason: `${plural(failed.length, "security issue")}: ${failed.map((c) => c.label).join(", ")}` };
  if (s.status === "provisioning") return { state: "warning", reason: "Being set up: it takes sites once the audit passes" };
  if (!sec.fake && !sec.checked_at) return { state: "unchecked", reason: "No security audit yet: press Audit" };
  if (s.site_count >= s.capacity) return { state: "warning", reason: `Full: ${s.site_count} of ${s.capacity} sites` };
  return { state: "ok", reason: "" };
}

function StateBadge({ server }: { server: Server }) {
  const { state, reason } = stateOf(server);
  const st = STATE[state];
  const Icon = st.icon;
  const sec = server.security ?? {};
  const details = (
    <Stack gap={2}>
      {reason && <Text size="xs" fw={600}>{reason}</Text>}
      {(sec.checks ?? []).map((c) => (
        <Text key={c.key} size="xs">
          {c.ok ? "✓" : "✗"} {c.label}
          {c.ok ? "" : ` — ${c.hint}`}
        </Text>
      ))}
      {sec.listening_ports && <Text size="xs">Listening: {sec.listening_ports.join(", ")} (firewall lets in {sec.firewall_ports?.join(", ") || "22, 80, 443"})</Text>}
      {!!sec.foreign_keys?.length && (
        <Text size="xs" c="orange">
          Other SSH keys (not the platform's): {sec.foreign_keys.join("; ")}
        </Text>
      )}
      {sec.checked_at && <Text size="xs">Audited {fmtDate(sec.checked_at)}</Text>}
      {sec.fake && <Text size="xs">Test node: nothing to audit</Text>}
    </Stack>
  );
  return (
    <Tooltip label={details} multiline w={380} withArrow disabled={!reason && !sec.checked_at && !sec.fake}>
      <Group gap={6} wrap="nowrap">
        <Icon size={15} color={st.color} />
        <Text size="sm">{st.label}</Text>
      </Group>
    </Tooltip>
  );
}

function Tile({ icon: Icon, title, value, active, onClick, children }: {
  icon: typeof IconCheck; title: string; value: React.ReactNode; active?: boolean; onClick?: () => void; children: React.ReactNode;
}) {
  return (
    <Card
      withBorder
      padding="md"
      onClick={onClick}
      className={onClick ? "pb-lift" : undefined}
      style={{ cursor: onClick ? "pointer" : undefined, outline: active ? "2px solid var(--mantine-primary-color-filled)" : undefined }}
    >
      <Group justify="space-between" mb={6} wrap="nowrap">
        <Group gap={8} wrap="nowrap">
          <Icon size={20} />
          <Text fw={600}>{title}</Text>
        </Group>
        <Text fz={26} fw={600} lh={1}>
          {value}
        </Text>
      </Group>
      <Stack gap={6}>{children}</Stack>
    </Card>
  );
}

/** Limits that keep the network spread out, folded to one line until they need changing. */
function PlacementSummary() {
  const [open, setOpen] = useState(false);
  const policy = useQuery({ queryKey: ["placement-policy"], queryFn: () => api<Policy>("/servers/placement_policy/") });
  const v = policy.data;
  const limit = (n: number | null | undefined, what: string) => (n ? `≤ ${n} per ${what}` : `no ${what} limit`);
  return (
    <Card withBorder padding="sm">
      <Group justify="space-between" wrap="nowrap">
        <Group gap={8} wrap="nowrap">
          <IconRoute size={18} />
          <Text fw={600} size="sm">
            Placement rules
          </Text>
          {v && (
            <Text size="sm" c="dimmed" visibleFrom="sm">
              {limit(v.max_sites_per_subnet24, "/24")} · {limit(v.max_sites_per_asn, "ASN")} · {limit(v.max_sites_per_provider, "provider")} ·{" "}
              {limit(v.max_sites_per_dns_account, "DNS account")}
            </Text>
          )}
        </Group>
        <Button size="compact-sm" variant="subtle" onClick={() => setOpen(!open)}>
          {open ? "Hide" : "Change"}
        </Button>
      </Group>
      <Collapse in={open}>
        <Box mt="sm">
          <PlacementRules />
        </Box>
      </Collapse>
    </Card>
  );
}

function fmtBytes(n: number | null | undefined): string {
  if (n == null) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let i = 0;
  for (; n >= 1024 && i < units.length - 1; i++) n /= 1024;
  return `${n.toFixed(n >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

function fmtUptime(s: number | null | undefined): string {
  if (s == null) return "—";
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  return d ? `${d}d ${h}h` : `${h}h ${Math.floor((s % 3600) / 60)}m`;
}

const LOW_DISK_PCT = 85;

function lowOnDisk(r: ServerResources | undefined): boolean {
  return [r?.disk, r?.sites_disk].some((d) => d && d.pct >= LOW_DISK_PCT);
}

/** The whole snapshot, for the tooltip on the Disk and RAM cells. */
function ResourceDetails({ r }: { r: ServerResources }) {
  const rows: [string, string][] = [
    ["Disk /", r.disk ? `${fmtBytes(r.disk.used)} of ${fmtBytes(r.disk.total)} · ${fmtBytes(r.disk.free)} free` : "—"],
    ...(r.sites_disk && r.sites_disk.mount !== "/"
      ? ([[`Disk ${r.sites_disk.mount}`, `${fmtBytes(r.sites_disk.used)} of ${fmtBytes(r.sites_disk.total)} · ${fmtBytes(r.sites_disk.free)} free`]] as [string, string][])
      : []),
    ["Sites directory", fmtBytes(r.sites_bytes)],
    ["Memory", r.memory ? `${fmtBytes(r.memory.total - r.memory.available)} of ${fmtBytes(r.memory.total)}` : "—"],
    ...(r.load?.host
      ? ([
          ["CPU (container)", r.load.pct != null ? `${r.load.pct}% of ${r.load.cpus} CPU` : "—"],
          ["Load (host)", `${r.load["1m"]} · ${r.load["5m"]} · ${r.load["15m"]}`],
        ] as [string, string][])
      : ([["Load", r.load ? `${r.load["1m"]} · ${r.load["5m"]} · ${r.load["15m"]} on ${r.load.cpus} CPU` : "—"]] as [string, string][])),
    ["Uptime", fmtUptime(r.uptime_s)],
    ...Object.entries(r.services ?? {}).map(([k, v]) => [k, v] as [string, string]),
    ["Collected", r.collected_at ? fmtDate(r.collected_at) : "never"],
  ];
  return (
    <Stack gap={2}>
      {rows.map(([k, v]) => (
        <Group key={k} justify="space-between" gap="md" wrap="nowrap">
          <Text size="xs">{k}</Text>
          <Text size="xs" fw={500}>
            {v}
          </Text>
        </Group>
      ))}
      {r.warnings?.map((w) => (
        <Text key={w} size="xs" c="red.3" fw={600}>
          {w}
        </Text>
      ))}
    </Stack>
  );
}

/** The gist of a collection error for the cell (the full text is in the tooltip). */
function shortReason(error: string): string {
  const rules: [RegExp, string][] = [
    [/does not accept the platform's admin key/, "key not accepted: run Prepare"],
    [/another host key/, "host key changed"],
    [/does not answer|timed out|Timeout/i, "SSH port does not answer"],
    [/refuses connections/, "SSH refused"],
    [/cannot be reached|no route/i, "unreachable"],
    [/does not resolve/, "name does not resolve"],
  ];
  return rules.find(([re]) => re.test(error))?.[1] ?? error;
}

function UsageCell({ r, kind }: { r: ServerResources | undefined; kind: "disk" | "memory" }) {
  if (!r?.collected_at)
    return (
      <Text size="xs" c="dimmed">
        —
      </Text>
    );
  if (r.error)
    return (
      <Tooltip label={r.error} multiline w={300}>
        <div>
          <Text size="xs" c="red" fw={600}>
            not collected {ago(r.collected_at)}
          </Text>
          <Text size="xs" c="red" lineClamp={2}>
            {shortReason(r.error)}
          </Text>
        </div>
      </Tooltip>
    );
  const u = kind === "disk" ? (r.sites_disk?.mount !== "/" && r.sites_disk && r.sites_disk.pct > (r.disk?.pct ?? 0) ? r.sites_disk : r.disk) : r.memory;
  const used = u ? ("used" in u ? u.used : u.total - u.available) : 0;
  return (
    <Tooltip label={<ResourceDetails r={r} />} multiline w={320} withArrow>
      <div>
        {u ? <Meter value={u.pct} max={100} warnAt={0.7} critAt={LOW_DISK_PCT / 100} /> : null}
        <Text size="xs" c={kind === "disk" && lowOnDisk(r) ? "red" : "dimmed"} mt={2}>
          {u ? `${u.pct.toFixed(0)}% · ${fmtBytes(used)} / ${fmtBytes(u.total)}` : "—"}
        </Text>
      </div>
    </Tooltip>
  );
}

const PAGE = 25;

const SERVER_CSV: CsvColumn<Server>[] = [
  { label: "Server", value: (s) => s.name },
  { label: "Provider", value: (s) => s.provider_name },
  { label: "Status", value: (s) => s.status },
  { label: "State", value: (s) => STATE[stateOf(s).state].label },
  { label: "State reason", value: (s) => stateOf(s).reason },
  { label: "Region", value: (s) => s.region },
  { label: "IPv4", value: (s) => s.ipv4 },
  { label: "SSH host", value: (s) => s.ssh_host },
  { label: "Ingress", value: (s) => s.ingress },
  { label: "ASN", value: (s) => s.asn },
  { label: "Subnet /24", value: (s) => s.subnet24 },
  { label: "Sites", value: (s) => s.site_count },
  { label: "Capacity", value: (s) => s.capacity },
  { label: "Disk %", value: (s) => s.resources?.disk?.pct },
  { label: "RAM %", value: (s) => s.resources?.memory?.pct },
  { label: "Stats error", value: (s) => s.resources?.error },
  { label: "Stats collected", value: (s) => s.resources?.collected_at },
  { label: "USD per month", value: (s) => s.monthly_cost },
  { label: "Audited", value: (s) => s.security?.checked_at },
  { label: "Audit OK", value: (s) => (s.security?.checked_at ? s.security.ok : null) },
  { label: "Created", value: (s) => s.created_at },
];

export default function ServersPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const providerFilter = params.get("provider") ?? "";
  const setProviderFilter = (v: string | null) => (setParams(v ? { provider: v } : {}, { replace: true }), setPage(1));
  const [state, setState] = useState<"all" | "attention" | "ok" | "inactive">("all");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState("problems");
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const [deleting, setDeleting] = useState<Server | null>(null);
  const [resizing, setResizing] = useState<Server | null>(null);
  const [pricing, setPricing] = useState<Server | null>(null);
  const [auditing, setAuditing] = useState<number[]>([]);
  const [collecting, setCollecting] = useState<number[]>([]);
  const { data, isLoading } = useQuery({ queryKey: ["servers", "all"], queryFn: () => api<Page<Server>>(`/servers/${qs({ page_size: 500 })}`) });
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

  // One server: audited while the request waits, its result at once.
  const auditOne = async (s: Server) => {
    setAuditing([s.id]);
    try {
      const r = await post<Server>(`/servers/${s.id}/audit/`);
      notifyOk(`Audited ${s.name}${r.security.ok ? ": secure" : ": issues found"}`);
    } catch (e) {
      notifyError(e);
    } finally {
      setAuditing([]);
      qc.invalidateQueries({ queryKey: ["servers"] });
    }
  };

  // Many: queued on the provisioning worker (202), several at once; the page follows each server's
  // security.checked_at until all are newer than the request, showing which are still to come.
  const auditAll = async (targets: Server[]) => {
    const ids = targets.map((s) => s.id);
    setAuditing(ids);
    try {
      const { started_at } = await post<{ servers: number[]; started_at: string }>("/servers/audit_all/", { ids });
      const since = Date.parse(started_at);
      const deadline = Date.now() + 15 * 60_000;
      let fresh: Server[] = [];
      for (;;) {
        const page = await api<Page<Server>>(`/servers/${qs({ page_size: 500 })}`);
        qc.setQueryData(["servers", "all"], page);
        fresh = page.results.filter((s) => ids.includes(s.id) && Date.parse(s.security?.checked_at ?? "") >= since);
        setAuditing(ids.filter((id) => !fresh.some((s) => s.id === id)));
        if (fresh.length === ids.length || Date.now() > deadline) break;
        await new Promise((r) => setTimeout(r, 3000));
      }
      const bad = fresh.filter((s) => !s.security?.ok).length;
      const missing = ids.length - fresh.length;
      notifyOk(`Audited ${plural(fresh.length, "server")}${bad ? `, ${bad} with issues` : ", all secure"}${missing ? `; ${missing} did not answer in time` : ""}`);
    } catch (e) {
      notifyError(e);
    } finally {
      setAuditing([]);
    }
  };

  // Resource snapshots: read-only SSH from the provisioning worker; all requested servers in one call.
  // Queued on the provisioning worker (202); the page follows each server's resources.collected_at until all are
  // newer than the request, showing which are still to come.
  const collectStats = async (targets: Server[]) => {
    const ids = targets.map((s) => s.id);
    setCollecting(ids);
    try {
      const { started_at } = await post<{ servers: number[]; started_at: string }>("/servers/collect_stats/", { ids });
      const deadline = Date.now() + 15 * 60_000;
      let fresh: Server[] = [];
      for (;;) {
        const page = await api<Page<Server>>(`/servers/${qs({ page_size: 500 })}`);
        qc.setQueryData(["servers", "all"], page);
        fresh = page.results.filter((s) => ids.includes(s.id) && (s.resources?.collected_at ?? "") >= started_at);
        setCollecting(ids.filter((id) => !fresh.some((s) => s.id === id)));
        if (fresh.length === ids.length || Date.now() > deadline) break;
        await new Promise((r) => setTimeout(r, 3000));
      }
      const warned = fresh.filter((s) => s.resources?.warnings?.length).length;
      const missing = ids.length - fresh.length;
      notifyOk(`Stats from ${plural(fresh.length, "server")}${warned ? `, ${warned} with warnings` : ""}${missing ? `; ${missing} did not answer in time` : ""}`);
    } catch (e) {
      notifyError(e);
    } finally {
      setCollecting([]);
    }
  };

  if (isLoading || !data) return <Loading />;
  const all = data.results;
  const live = all.filter((s) => s.status !== "deleted");
  const auditable = live.filter((s) => !s.security?.fake);
  const withState = all.map((s) => ({ s, ...stateOf(s) }));
  const attention = withState.filter((x) => STATE[x.state].rank <= 1).length;
  const used = live.reduce((a, s) => a + s.site_count, 0);
  const cap = live.reduce((a, s) => a + s.capacity, 0);
  const idle = live.filter((s) => s.site_count === 0);
  const full = live.filter((s) => s.site_count >= s.capacity).length;
  const cost = live.reduce((a, s) => a + Number(s.monthly_cost || 0), 0);
  const idleCost = idle.reduce((a, s) => a + Number(s.monthly_cost || 0), 0);
  const secure = auditable.filter((s) => s.security?.ok).length;
  const issues = auditable.filter((s) => s.security?.checked_at && !s.security.ok).length;
  const collectable = live.filter((s) => s.status !== "creating");
  const lowDisk = live.filter((s) => lowOnDisk(s.resources));
  const byProvider = Object.entries(
    live.reduce<Record<string, { id: number; n: number; cost: number }>>((acc, s) => {
      const p = (acc[s.provider_name] ??= { id: s.provider, n: 0, cost: 0 });
      p.n += 1;
      p.cost += Number(s.monthly_cost || 0);
      return acc;
    }, {}),
  ).sort((a, b) => b[1].cost - a[1].cost || b[1].n - a[1].n);
  const providerOptions = byProvider.map(([name, p]) => ({ value: String(p.id), label: `${name} (${p.n})` }));

  const rows = withState
    .filter((x) => !providerFilter || String(x.s.provider) === providerFilter)
    .filter((x) => (state === "all" ? true : state === "attention" ? STATE[x.state].rank <= 1 : state === "ok" ? x.state === "ok" : x.state === "inactive"))
    .filter((x) => !q || `${x.s.name} ${x.s.ipv4 ?? ""} ${x.s.ssh_host} ${x.s.region} ${x.s.provider_name}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) =>
      sort === "name"
        ? a.s.name.localeCompare(b.s.name)
        : sort === "load"
          ? b.s.site_count / Math.max(1, b.s.capacity) - a.s.site_count / Math.max(1, a.s.capacity)
          : sort === "cost"
            ? Number(b.s.monthly_cost) - Number(a.s.monthly_cost)
            : sort === "newest"
              ? Date.parse(b.s.created_at) - Date.parse(a.s.created_at)
              : STATE[a.state].rank - STATE[b.state].rank || a.s.name.localeCompare(b.s.name),
    );
  const shown = rows.slice((page - 1) * PAGE, page * PAGE);

  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={2}>Servers</Title>
          <Text size="sm" c="dimmed" mt={2}>
            The machines the sites run on. Accounts and credentials are on{" "}
            <Anchor component={Link} to="/providers?kind=hosting" size="sm">
              Providers
            </Anchor>
            .
          </Text>
        </div>
        <Group gap="xs">
          <Button variant="light" leftSection={<IconChartBar size={16} />} disabled={!collectable.length || collecting.length > 0} onClick={() => collectStats(collectable)}>
            {collecting.length > 0 ? `Collecting… ${collecting.length} to go` : "Collect stats"}
          </Button>
          <Button variant="light" leftSection={<IconShieldCheck size={16} />} loading={auditing.length > 0} disabled={!auditable.length} onClick={() => auditAll(auditable)}>
            Audit all ({auditable.length})
          </Button>
          {own.length > 0 ? (
            <Button onClick={() => setAdding(true)}>Add server</Button>
          ) : (
            <Tooltip label='Create an "Own server (no API)" provider on Providers first' withArrow>
              <Button disabled>Add server</Button>
            </Tooltip>
          )}
        </Group>
      </Group>

      <style>{VIZ_CSS}</style>
      <SimpleGrid cols={{ base: 1, sm: 2, lg: 4 }}>
        <Tile icon={IconServer} title="Servers" value={live.length} active={state === "attention"} onClick={() => (setState(state === "attention" ? "all" : "attention"), setPage(1))}>
          <Text size="sm">
            <b>{live.filter((s) => s.status === "active").length}</b> active
            {live.some((s) => s.status === "provisioning") ? ` · ${live.filter((s) => s.status === "provisioning").length} being set up` : ""}
          </Text>
          <StateBar parts={ORDER.map((k) => ({ key: k, label: STATE[k].label, color: STATE[k].color, n: withState.filter((x) => x.state === k).length }))} />
          {attention > 0 && (
            <Text size="xs" c="red.7" fw={600}>
              {attention} need attention
            </Text>
          )}
          {lowDisk.length > 0 && (
            <Tooltip label={lowDisk.map((s) => s.name).join(", ")} withArrow>
              <Group gap={4} wrap="nowrap">
                <IconAlertTriangle size={14} color="var(--mantine-color-red-7)" />
                <Text size="xs" c="red.7" fw={600}>
                  {plural(lowDisk.length, "server")} running out of disk (≥ {LOW_DISK_PCT}%)
                </Text>
              </Group>
            </Tooltip>
          )}
        </Tile>
        <Tile icon={IconStack2} title="Site slots" value={`${used}/${cap}`} active={sort === "load"} onClick={() => (setSort(sort === "load" ? "problems" : "load"), setPage(1))}>
          {cap > 0 && <Meter value={used} max={cap} />}
          <Text size="sm">
            {cap ? `${Math.round((100 * used) / cap)}% used` : "no servers yet"}
            {full ? ` · ${full} full` : ""}
          </Text>
          <Text size="xs" c="dimmed">
            {idle.length ? `${plural(idle.length, "server")} without sites` : "every server carries sites"}
          </Text>
        </Tile>
        <Tile icon={IconShieldCheck} title="Security" value={`${secure}/${auditable.length}`}>
          <StateBar
            parts={[
              { key: "ok", label: "Secure", color: STATE.ok.color, n: secure },
              { key: "bad", label: "With issues", color: STATE.failing.color, n: issues },
              { key: "never", label: "Not audited", color: STATE.unchecked.color, n: auditable.length - secure - issues },
            ]}
            empty="nothing to audit"
          />
          <Text size="xs" c="dimmed">
            A server takes sites only while its audit passes
          </Text>
        </Tile>
        <Tile icon={IconCoin} title="Cost" value={`$${cost.toFixed(0)}`}>
          <Text size="sm">
            per month{idleCost > 0 ? ` · $${idleCost.toFixed(2)} on idle servers` : ""}
          </Text>
          {byProvider.slice(0, 3).map(([name, p]) => (
            <Group key={name} justify="space-between" gap={4} wrap="nowrap">
              <Anchor size="xs" component="button" onClick={() => setProviderFilter(String(p.id))} truncate>
                {name}
              </Anchor>
              <Text size="xs" c="dimmed">
                {plural(p.n, "server")} · ${p.cost.toFixed(2)}
              </Text>
            </Group>
          ))}
        </Tile>
      </SimpleGrid>

      <PlacementSummary />

      <Group gap="sm" align="center" wrap="wrap">
        <SegmentedControl
          value={state}
          onChange={(v) => (setState(v as typeof state), setPage(1))}
          data={[
            { value: "all", label: `All ${all.length}` },
            { value: "attention", label: `Needs attention ${attention}` },
            { value: "ok", label: "Healthy" },
            { value: "inactive", label: "Off" },
          ]}
        />
        <Select w={210} placeholder="All providers" clearable data={providerOptions} value={providerFilter || null} onChange={setProviderFilter} />
        <TextInput placeholder="Search name, IP, region" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={220} leftSection={<IconSearch size={14} />} />
        <Select
          w={170}
          value={sort}
          onChange={(v) => setSort(v ?? "problems")}
          allowDeselect={false}
          data={[
            { value: "problems", label: "Problems first" },
            { value: "load", label: "Most loaded" },
            { value: "cost", label: "Most expensive" },
            { value: "newest", label: "Newest" },
            { value: "name", label: "Name" },
          ]}
        />
        <div style={{ marginLeft: "auto" }}>
          <CsvButton name="servers" columns={SERVER_CSV} rows={rows.map((x) => x.s)} />
        </div>
      </Group>

      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={1260}>
          <Table highlightOnHover verticalSpacing="sm" horizontalSpacing="md">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Server</Table.Th>
                <Table.Th>Address</Table.Th>
                <Table.Th>State</Table.Th>
                <Table.Th w={190}>Load</Table.Th>
                <Table.Th w={150}>Disk</Table.Th>
                <Table.Th w={150}>RAM</Table.Th>
                <Table.Th>$/month</Table.Th>
                <Table.Th>Audited</Table.Th>
                <Table.Th w={180} />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {shown.map(({ s }) => (
                <Table.Tr key={s.id} style={{ opacity: s.status === "deleted" || s.status === "draining" ? 0.6 : 1 }}>
                  <Table.Td>
                    <Group gap={10} wrap="nowrap">
                      <IconServer size={18} color="var(--mantine-color-dimmed)" />
                      <div style={{ minWidth: 0 }}>
                        <Text fw={600} size="sm">
                          {s.name}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {s.provider_name}
                          {s.region ? ` · ${s.region}` : ""} · {s.status}
                        </Text>
                      </div>
                    </Group>
                  </Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap">
                      {s.ingress === "cloudflare_tunnel" && (
                        <Badge size="xs" variant="light" color="orange">
                          tunnel
                        </Badge>
                      )}
                      <Text size="sm">{s.ipv4 ?? (s.ingress === "cloudflare_tunnel" ? "no public IP" : "—")}</Text>
                    </Group>
                    {(s.ssh_host || s.asn || s.subnet24) && (
                      <Text size="xs" c="dimmed">
                        {[s.ssh_host && `SSH ${s.ssh_host}`, s.asn, s.subnet24].filter(Boolean).join(" · ")}
                      </Text>
                    )}
                  </Table.Td>
                  <Table.Td>
                    <StateBadge server={s} />
                  </Table.Td>
                  <Table.Td>
                    <Meter value={s.site_count} max={Math.max(1, s.capacity)} />
                    <Group gap={4} wrap="nowrap" mt={2}>
                      <Text size="xs" c="dimmed">
                        {s.site_count} / {s.capacity} sites{s.site_count === 0 ? " · idle" : ""}
                      </Text>
                      <Tooltip label="Change how many sites it may hold">
                        <ActionIcon size="xs" variant="subtle" onClick={() => setResizing(s)} aria-label={`Capacity of ${s.name}`}>
                          <IconPencil size={12} />
                        </ActionIcon>
                      </Tooltip>
                    </Group>
                  </Table.Td>
                  <Table.Td>
                    <UsageCell r={s.resources} kind="disk" />
                  </Table.Td>
                  <Table.Td>
                    <UsageCell r={s.resources} kind="memory" />
                  </Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap">
                      <Text size="sm">${Number(s.monthly_cost || 0).toFixed(2)}</Text>
                      <Tooltip label="Set the monthly cost">
                        <ActionIcon size="xs" variant="subtle" onClick={() => setPricing(s)} aria-label={`Monthly cost of ${s.name}`}>
                          <IconPencil size={12} />
                        </ActionIcon>
                      </Tooltip>
                    </Group>
                  </Table.Td>
                  <Table.Td>
                    <Tooltip label={s.security?.checked_at ? fmtDate(s.security.checked_at) : "never"}>
                      <Text size="sm" c="dimmed">
                        {s.security?.fake ? "—" : ago(s.security?.checked_at)}
                      </Text>
                    </Tooltip>
                  </Table.Td>
                  <Table.Td>
                    <Group gap={4} wrap="nowrap" justify="flex-end">
                      {s.status !== "creating" && s.status !== "deleted" && (
                        <Tooltip label="Files">
                          <ActionIcon variant="subtle" component={Link} to={`/servers/${s.id}/files`} aria-label={`Files on ${s.name}`}>
                            <IconFolder size={16} />
                          </ActionIcon>
                        </Tooltip>
                      )}
                      {s.status !== "creating" && s.status !== "deleted" && (
                        <Tooltip label={`Collect stats${s.resources?.collected_at ? ` (last ${ago(s.resources.collected_at)})` : ""}`}>
                          <ActionIcon variant="subtle" onClick={() => collectStats([s])} loading={collecting.includes(s.id)} aria-label={`Collect stats of ${s.name}`}>
                            <IconChartBar size={16} />
                          </ActionIcon>
                        </Tooltip>
                      )}
                      {!s.security?.fake && (
                        <Tooltip label="Audit now (read-only)">
                          <ActionIcon variant="subtle" onClick={() => auditOne(s)} loading={auditing.includes(s.id)} aria-label={`Audit ${s.name}`}>
                            <IconShieldCheck size={16} />
                          </ActionIcon>
                        </Tooltip>
                      )}
                      {s.provider_type === "manual" && (
                        <Tooltip label={s.status === "active" ? "Re-apply the setup" : "Prepare (set it up)"}>
                          <ActionIcon variant="subtle" onClick={() => prepare.mutate(s.id)} loading={prepare.isPending && prepare.variables === s.id} aria-label={`Prepare ${s.name}`}>
                            <IconTool size={16} />
                          </ActionIcon>
                        </Tooltip>
                      )}
                      <Tooltip label={s.site_count > 0 ? "Move or delete its sites first" : "Delete"}>
                        <ActionIcon variant="subtle" color="red" disabled={s.site_count > 0} onClick={() => setDeleting(s)} aria-label={`Delete ${s.name}`}>
                          <IconTrash size={16} />
                        </ActionIcon>
                      </Tooltip>
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
              {shown.length === 0 && (
                <Table.Tr>
                  <Table.Td colSpan={9}>
                    <Text size="sm" c="dimmed" ta="center" py="md">
                      {all.length ? "Nothing matches these filters" : "No servers yet: placement orders them, or add one you already run"}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      {rows.length > PAGE && <Pager count={rows.length} page={page} onChange={setPage} size={PAGE} />}
      {adding && <AddServer providers={own} cloudflare={cloudflare} onClose={() => setAdding(false)} />}
      {deleting && <DeleteServer server={deleting} onClose={() => setDeleting(null)} />}
      {resizing && <CapacityModal server={resizing} onClose={() => setResizing(null)} />}
      {pricing && <ServerCostModal server={pricing} onClose={() => setPricing(null)} />}
    </Stack>
  );
}
