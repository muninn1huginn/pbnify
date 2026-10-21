import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Checkbox,
  CopyButton,
  Group,
  Modal,
  NumberInput,
  PasswordInput,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  Text,
  TextInput,
  Title,
  Tooltip,
} from "@mantine/core";
import {
  IconAlertTriangle,
  IconCheck,
  IconClockQuestion,
  IconCopy,
  IconKey,
  IconPlayerPause,
  IconRefresh,
  IconRoute,
  IconSearch,
  IconServer,
  IconSettings,
  IconWorldWww,
  IconX,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, patch, post, type Provider, type ProviderKind, type ProvidersResponse } from "../api";
import { Meter, VIZ_CSS } from "../components/charts";
import { Loading, Pager, fmtDate, labelOf } from "../components/common";
import { notifyOk } from "../components/notify";

const SECTIONS: { kind: ProviderKind; title: string; hint: string }[] = [
  { kind: "registrar", title: "Registrars", hint: "Buy domains and point them at the DNS provider." },
  { kind: "dns", title: "DNS", hint: "Zones and records for every site." },
  { kind: "hosting", title: "Hosting", hint: "VPS for the sites; new servers go to the cheapest active provider." },
];

function CheckResult({ check }: { check: Provider["last_check"] }) {
  if (!check?.checked_at)
    return (
      <Text size="xs" c="dimmed">
        Not checked yet
      </Text>
    );
  const details = Object.entries(check).filter(([k]) => !["ok", "error", "checked_at", "cheapest_plan", "missing_permissions"].includes(k));
  return (
    <Stack gap={2}>
      <Group gap={6}>
        <Badge color={check.ok ? "teal" : "red"} variant="light" radius="sm">
          {check.ok ? "works" : "failed"}
        </Badge>
        <Text size="xs" c="dimmed">
          {fmtDate(check.checked_at)}
        </Text>
      </Group>
      {check.error && (
        <Text size="xs" c="red" style={{ wordBreak: "break-word" }}>
          {check.error}
        </Text>
      )}
      {Boolean(check.missing_permissions) && (
        <Text size="xs" c="orange" style={{ wordBreak: "break-word" }}>
          The token cannot use: {String(check.missing_permissions)}. Add them to the token in Cloudflare, or launches that need them fail.
        </Text>
      )}
      {details.length > 0 && (
        <Text size="xs" c="dimmed">
          {details.map(([k, v]) => `${k.replace(/_/g, " ")}: ${String(v)}`).join(" · ")}
        </Text>
      )}
      {check.cheapest_plan && (
        <Text size="xs" c="dimmed">
          cheapest plan in {check.cheapest_plan.region || "default region"}: {check.cheapest_plan.plan} — $
          {check.cheapest_plan.monthly_cost}/month
        </Text>
      )}
    </Stack>
  );
}

function EditModal({ provider, onClose }: { provider: Provider; onClose: () => void }) {
  const qc = useQueryClient();
  const [creds, setCreds] = useState<Record<string, string | boolean>>({ ...provider.credentials });
  const [form, setForm] = useState({
    is_active: provider.is_active,
    paid_operations_enabled: provider.paid_operations_enabled ?? false,
    auto_provision: provider.auto_provision ?? false,
    regions: (provider.regions ?? []).join(", "),
    default_plan: provider.default_plan ?? "",
    default_capacity: provider.default_capacity ?? 25,
    max_zones: provider.max_zones ?? "",
  });
  const [confirmDelete, setConfirmDelete] = useState(false);
  const remove = useMutation({
    mutationFn: () => api(`/providers/${provider.kind}/${provider.id}/`, { method: "DELETE" }),
    onSuccess: () => {
      notifyOk(`${provider.name} deleted`);
      qc.invalidateQueries({ queryKey: ["providers"] });
      onClose();
    },
    onSettled: () => setConfirmDelete(false),
  });
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { is_active: form.is_active, credentials: creds };
      if (provider.kind !== "dns") body.paid_operations_enabled = form.paid_operations_enabled;
      if (provider.kind === "hosting")
        Object.assign(body, {
          auto_provision: form.auto_provision,
          regions: form.regions.split(",").map((r) => r.trim()).filter(Boolean),
          default_plan: form.default_plan,
          default_capacity: form.default_capacity,
        });
      if (provider.kind === "dns") body.max_zones = form.max_zones === "" ? null : form.max_zones;
      return patch<Provider>(`/providers/${provider.kind}/${provider.id}/`, body);
    },
    onSuccess: () => {
      notifyOk(`${provider.name} saved`);
      qc.invalidateQueries({ queryKey: ["providers"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={`${provider.name} settings`} size="lg">
      <Stack>
        {provider.fields.map((f) =>
          f.type === "bool" ? (
            <Switch
              key={f.name}
              label={f.label}
              description={f.help}
              checked={Boolean(creds[f.name])}
              onChange={(e) => setCreds({ ...creds, [f.name]: e.currentTarget.checked })}
            />
          ) : f.secret ? (
            <PasswordInput
              key={f.name}
              label={f.label}
              description={f.help}
              withAsterisk={f.required}
              placeholder={provider.configured[f.name] ? "Stored — leave empty to keep" : ""}
              value={String(creds[f.name] ?? "")}
              onChange={(e) => setCreds({ ...creds, [f.name]: e.currentTarget.value })}
              autoComplete="new-password"
            />
          ) : (
            <TextInput
              key={f.name}
              label={f.label}
              description={f.help}
              withAsterisk={f.required}
              value={String(creds[f.name] ?? "")}
              onChange={(e) => setCreds({ ...creds, [f.name]: e.currentTarget.value })}
            />
          ),
        )}
        <Switch label="Active" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.currentTarget.checked })} />
        {provider.kind !== "dns" && (
          <Switch
            label="Allow paid operations"
            description="Real purchases also need PAID_OPERATIONS_ENABLED on the platform."
            checked={form.paid_operations_enabled}
            onChange={(e) => setForm({ ...form, paid_operations_enabled: e.currentTarget.checked })}
          />
        )}
        {provider.kind === "hosting" && (
          <>
            <Switch
              label="Create servers automatically"
              checked={form.auto_provision}
              onChange={(e) => setForm({ ...form, auto_provision: e.currentTarget.checked })}
            />
            <TextInput
              label="Regions"
              description="Comma-separated, first one is used for new servers"
              value={form.regions}
              onChange={(e) => setForm({ ...form, regions: e.currentTarget.value })}
            />
            <TextInput
              label="Plan"
              description="Empty = cheapest plan found by Check"
              value={form.default_plan}
              onChange={(e) => setForm({ ...form, default_plan: e.currentTarget.value })}
            />
            <NumberInput
              label="Sites per server"
              min={1}
              value={form.default_capacity}
              onChange={(v) => setForm({ ...form, default_capacity: Number(v) || 1 })}
            />
          </>
        )}
        {provider.kind === "dns" && (
          <NumberInput
            label="Zone quota"
            description="Empty = unlimited"
            min={1}
            value={form.max_zones}
            onChange={(v) => setForm({ ...form, max_zones: v === "" ? "" : Number(v) })}
          />
        )}
        <Group justify="space-between">
          {confirmDelete ? (
            <Group gap="xs">
              <Text size="sm">Delete {provider.name}?</Text>
              <Button color="red" size="xs" onClick={() => remove.mutate()} loading={remove.isPending}>
                Delete
              </Button>
              <Button variant="default" size="xs" onClick={() => setConfirmDelete(false)}>
                Keep
              </Button>
            </Group>
          ) : (
            <Button variant="subtle" color="red" onClick={() => setConfirmDelete(true)}>
              Delete provider
            </Button>
          )}
          <Group>
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={() => save.mutate()} loading={save.isPending}>
              Save
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}

function AddModal({ data, onClose }: { data: ProvidersResponse; onClose: () => void }) {
  const qc = useQueryClient();
  const [kind, setKind] = useState<ProviderKind>("registrar");
  const [apiType, setApiType] = useState<string | null>(null);
  const [name, setName] = useState("");
  const add = useMutation({
    mutationFn: () => post<Provider>("/providers/", { kind, api_type: apiType, name }),
    onSuccess: (p) => {
      notifyOk(`${p.name} added — now enter its credentials`);
      qc.invalidateQueries({ queryKey: ["providers"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title="Add provider">
      <Stack>
        <Select
          label="Kind"
          data={SECTIONS.map((s) => ({ value: s.kind, label: s.title }))}
          value={kind}
          onChange={(v) => (setKind((v as ProviderKind) ?? "registrar"), setApiType(null))}
          allowDeselect={false}
        />
        <Select label="Service" data={data.types[kind]} value={apiType} onChange={setApiType} />
        <TextInput label="Name" placeholder="e.g. Namecheap main" value={name} onChange={(e) => setName(e.currentTarget.value)} />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => add.mutate()} loading={add.isPending} disabled={!apiType || !name.trim()}>
            Add
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

// --- list ---------------------------------------------------------------------------------------
type Health = "failing" | "warning" | "incomplete" | "unchecked" | "ok" | "inactive";
const HEALTH: Record<Health, { label: string; color: string; icon: typeof IconCheck; rank: number }> = {
  failing: { label: "Failing", color: "#d03b3b", icon: IconX, rank: 0 },
  warning: { label: "Warning", color: "#fab219", icon: IconAlertTriangle, rank: 1 },
  incomplete: { label: "Needs credentials", color: "#ec835a", icon: IconKey, rank: 2 },
  unchecked: { label: "Not checked", color: "#898781", icon: IconClockQuestion, rank: 3 },
  ok: { label: "Working", color: "#0ca30c", icon: IconCheck, rank: 4 },
  inactive: { label: "Off", color: "#c3c2b7", icon: IconPlayerPause, rank: 5 },
};
const ORDER: Health[] = ["failing", "warning", "incomplete", "unchecked", "ok", "inactive"];
const KIND_LABEL: Record<ProviderKind, string> = { registrar: "Registrar", dns: "DNS", hosting: "Hosting" };
const KIND_ICON: Record<ProviderKind, typeof IconCheck> = { registrar: IconWorldWww, dns: IconRoute, hosting: IconServer };

const ago = (iso?: string) => {
  if (!iso) return "never";
  const s = (Date.now() - Date.parse(iso)) / 1000;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
};

function HealthBadge({ p }: { p: Provider }) {
  const h = HEALTH[p.health];
  const Icon = h.icon;
  const badge = (
    <Group gap={6} wrap="nowrap">
      <Icon size={15} color={h.color} />
      <Text size="sm">{h.label}</Text>
    </Group>
  );
  return p.health_reason ? (
    <Tooltip label={p.health_reason} multiline maw={360} withArrow>
      {badge}
    </Tooltip>
  ) : (
    badge
  );
}

/** Health of a group as one thin stacked bar (2px gaps), always with counts in words beside it. */
function HealthBar({ items }: { items: Provider[] }) {
  const counts = ORDER.map((h) => [h, items.filter((p) => p.health === h).length] as const).filter(([, n]) => n);
  const total = items.length || 1;
  let x = 0;
  return (
    <Stack gap={4}>
      <svg width="100%" height={8} viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden>
        {counts.map(([h, n]) => {
          const w = (100 * n) / total;
          const rect = <rect key={h} x={x} y={0} width={Math.max(w - 0.8, 0.6)} height={8} rx={1.5} fill={HEALTH[h].color} />;
          x += w;
          return rect;
        })}
      </svg>
      <Text size="xs" c="dimmed">
        {counts.map(([h, n]) => `${n} ${HEALTH[h].label.toLowerCase()}`).join(" · ") || "none yet"}
      </Text>
    </Stack>
  );
}

function KindTile({ kind, items, active, onClick }: { kind: ProviderKind; items: Provider[]; active: boolean; onClick: () => void }) {
  const Icon = KIND_ICON[kind];
  const sum = (key: string) => items.reduce((a, p) => a + Number((p.usage as Record<string, number | string>)[key] ?? 0), 0);
  const attention = items.filter((p) => HEALTH[p.health].rank <= 2).length;
  let metric: React.ReactNode;
  if (kind === "registrar") {
    const low = items.filter((p) => p.health_reason.startsWith("balance")).length;
    metric = (
      <Text size="sm">
        <b>{sum("domains")}</b> domains · <b>{sum("sites")}</b> with sites{low ? ` · ${low} low balance` : ""}
      </Text>
    );
  } else if (kind === "dns") {
    const capped = items.filter((p) => p.max_zones);
    const cap = capped.reduce((a, p) => a + (p.max_zones ?? 0), 0);
    const used = capped.reduce((a, p) => a + Number(p.usage.zones ?? 0), 0);
    metric = (
      <>
        <Text size="sm">
          <b>{sum("zones")}</b> zones · <b>{sum("tunnels")}</b> tunnels
          {cap ? ` · ${used}/${cap} on capped accounts` : ""}
        </Text>
        {cap > 0 && <Meter value={used} max={cap} />}
      </>
    );
  } else {
    const cap = sum("capacity");
    metric = (
      <>
        <Text size="sm">
          <b>{sum("active")}</b>/{sum("servers")} servers active · <b>${sum("cost").toFixed(2)}</b>/month
        </Text>
        {cap > 0 && <Meter value={sum("sites")} max={cap} />}
        {cap > 0 && (
          <Text size="xs" c="dimmed">
            {sum("sites")} of {cap} site slots used
          </Text>
        )}
      </>
    );
  }
  return (
    <Card
      withBorder
      padding="md"
      onClick={onClick}
      style={{ cursor: "pointer", outline: active ? "2px solid var(--mantine-primary-color-filled)" : undefined }}
      className="pb-lift"
    >
      <Group justify="space-between" mb={6} wrap="nowrap">
        <Group gap={8} wrap="nowrap">
          <Icon size={20} />
          <Text fw={600}>{SECTIONS.find((s) => s.kind === kind)?.title}</Text>
        </Group>
        <Text fz={26} fw={600} lh={1}>
          {items.length}
        </Text>
      </Group>
      <Stack gap={6}>
        {metric}
        <HealthBar items={items} />
        {attention > 0 && (
          <Text size="xs" c="red.7" fw={600}>
            {attention} need attention
          </Text>
        )}
      </Stack>
    </Card>
  );
}

function Usage({ p }: { p: Provider }) {
  const u = p.usage as Record<string, number | string | undefined>;
  if (p.kind === "registrar")
    return (
      <Text size="sm">
        {u.domains ?? 0} domains · {u.sites ?? 0} sites
        {p.balance != null && (
          <Text span size="xs" c="dimmed">
            {" "}
            · balance ${p.balance}
          </Text>
        )}
      </Text>
    );
  if (p.kind === "dns")
    return (
      <Stack gap={2}>
        <Text size="sm">
          {u.zones ?? 0}
          {p.max_zones ? ` / ${p.max_zones}` : ""} zones{u.tunnels ? ` · ${u.tunnels} tunnels` : ""}
        </Text>
        {p.max_zones ? <Meter value={Number(u.zones ?? 0)} max={p.max_zones} /> : null}
      </Stack>
    );
  return (
    <Stack gap={2}>
      <Text size="sm">
        {u.active ?? 0}/{u.servers ?? 0} servers · {u.sites ?? 0}/{u.capacity ?? 0} sites · ${Number(u.cost ?? 0).toFixed(2)}/mo
      </Text>
      {Number(u.capacity) > 0 && <Meter value={Number(u.sites ?? 0)} max={Number(u.capacity)} />}
    </Stack>
  );
}

const PAGE = 25;

export default function ProvidersPage() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersResponse>("/providers/") });
  const [editing, setEditing] = useState<Provider | null>(null);
  const [details, setDetails] = useState<Provider | null>(null);
  const [adding, setAdding] = useState(false);
  const [kind, setKind] = useState<"all" | ProviderKind>("all");
  const [health, setHealth] = useState<"all" | "attention" | "ok" | "inactive">("all");
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<string>("problems");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<string[]>([]);
  const [checking, setChecking] = useState<string[]>([]);

  const runChecks = async (targets: Provider[]) => {
    const keys = targets.map((p) => `${p.kind}-${p.id}`);
    setChecking(keys);
    let failed = 0;
    const queue = [...targets];
    // A few at a time: checks are free, read-only calls, but each provider has its own rate limits.
    await Promise.all(
      Array.from({ length: 3 }, async () => {
        for (let p = queue.shift(); p; p = queue.shift()) {
          try {
            await post(`/providers/${p.kind}/${p.id}/check/`);
          } catch {
            failed += 1;
          }
          setChecking((c) => c.filter((k) => k !== `${p!.kind}-${p!.id}`));
          qc.invalidateQueries({ queryKey: ["providers"] });
        }
      }),
    );
    setChecking([]);
    notifyOk(`Checked ${targets.length}${failed ? `, ${failed} could not be checked` : ""}`);
  };

  if (isLoading || !data) return <Loading />;
  const key = (p: Provider) => `${p.kind}-${p.id}`;
  const all = data.providers;
  const usageSize = (p: Provider) => Number(p.usage.domains ?? p.usage.zones ?? p.usage.sites ?? 0);
  const rows = all
    .filter((p) => kind === "all" || p.kind === kind)
    .filter((p) =>
      health === "all" ? true : health === "attention" ? HEALTH[p.health].rank <= 2 : health === "ok" ? p.health === "ok" : p.health === "inactive",
    )
    .filter((p) => !q || `${p.name} ${p.api_type}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) =>
      sort === "name"
        ? a.name.localeCompare(b.name)
        : sort === "usage"
          ? usageSize(b) - usageSize(a)
          : sort === "checked"
            ? Date.parse(a.last_check?.checked_at ?? "1970") - Date.parse(b.last_check?.checked_at ?? "1970")
            : HEALTH[a.health].rank - HEALTH[b.health].rank || a.name.localeCompare(b.name),
    );
  const shown = rows.slice((page - 1) * PAGE, page * PAGE);
  const allShown = shown.length > 0 && shown.every((p) => selected.includes(key(p)));
  const count = (k: ProviderKind) => all.filter((p) => p.kind === k).length;
  const attention = all.filter((p) => HEALTH[p.health].rank <= 2).length;

  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Title order={2}>Providers</Title>
          <Group gap={6} mt={2}>
            <Text size="sm" c="dimmed">
              Paid operations <b>{data.paid_operations_enabled ? "on" : "off"}</b>
              {data.public_ip ? " · whitelist IP " : " · set PLATFORM_PUBLIC_IP for API whitelists"}
            </Text>
            {data.public_ip && (
              <CopyButton value={data.public_ip}>
                {({ copied, copy }) => (
                  <Tooltip label={copied ? "Copied" : "Copy the IP to whitelist at Namecheap, Vultr…"}>
                    <Badge variant="light" radius="sm" style={{ cursor: "pointer" }} onClick={copy} rightSection={copied ? <IconCheck size={11} /> : <IconCopy size={11} />}>
                      {data.public_ip}
                    </Badge>
                  </Tooltip>
                )}
              </CopyButton>
            )}
          </Group>
        </div>
        <Group gap="xs">
          <Button variant="light" leftSection={<IconRefresh size={16} />} loading={checking.length > 0} onClick={() => runChecks(all.filter((p) => p.is_active))}>
            Check all ({all.filter((p) => p.is_active).length})
          </Button>
          {data.can_edit && <Button onClick={() => setAdding(true)}>Add provider</Button>}
        </Group>
      </Group>

      <style>{VIZ_CSS}</style>
      <SimpleGrid cols={{ base: 1, md: 3 }}>
        {SECTIONS.map((s) => (
          <KindTile
            key={s.kind}
            kind={s.kind}
            items={all.filter((p) => p.kind === s.kind)}
            active={kind === s.kind}
            onClick={() => (setKind(kind === s.kind ? "all" : s.kind), setPage(1))}
          />
        ))}
      </SimpleGrid>

      <Group gap="sm" align="center" wrap="wrap">
        <SegmentedControl
          value={kind}
          onChange={(v) => (setKind(v as typeof kind), setPage(1))}
          data={[
            { value: "all", label: `All ${all.length}` },
            { value: "registrar", label: `Registrars ${count("registrar")}` },
            { value: "dns", label: `DNS ${count("dns")}` },
            { value: "hosting", label: `Hosting ${count("hosting")}` },
          ]}
        />
        <SegmentedControl
          value={health}
          onChange={(v) => (setHealth(v as typeof health), setPage(1))}
          data={[
            { value: "all", label: "Any state" },
            { value: "attention", label: `Needs attention ${attention}` },
            { value: "ok", label: "Working" },
            { value: "inactive", label: "Off" },
          ]}
        />
        <TextInput placeholder="Search name or service" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={220} leftSection={<IconSearch size={14} />} />
        <Select
          w={190}
          value={sort}
          onChange={(v) => setSort(v ?? "problems")}
          allowDeselect={false}
          data={[
            { value: "problems", label: "Problems first" },
            { value: "name", label: "Name" },
            { value: "usage", label: "Most used" },
            { value: "checked", label: "Least recently checked" },
          ]}
        />
      </Group>

      {selected.length > 0 && (
        <Card withBorder padding="sm" bg="var(--mantine-primary-color-light)">
          <Group>
            <Text size="sm" fw={600}>
              {selected.length} selected
            </Text>
            <Button size="xs" onClick={() => runChecks(all.filter((p) => selected.includes(key(p))))} loading={checking.length > 0}>
              Check selected
            </Button>
            <Button size="xs" variant="subtle" onClick={() => setSelected([])}>
              Clear
            </Button>
          </Group>
        </Card>
      )}

      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={860}>
          <Table highlightOnHover verticalSpacing="sm" horizontalSpacing="md">
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={36}>
                  <Checkbox
                    checked={allShown}
                    onChange={() => setSelected(allShown ? selected.filter((k) => !shown.some((p) => key(p) === k)) : [...new Set([...selected, ...shown.map(key)])])}
                    aria-label="Select page"
                  />
                </Table.Th>
                <Table.Th>Provider</Table.Th>
                <Table.Th>State</Table.Th>
                <Table.Th>Usage</Table.Th>
                <Table.Th>Checked</Table.Th>
                <Table.Th w={110} />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {shown.map((p) => {
                const Icon = KIND_ICON[p.kind];
                return (
                  <Table.Tr key={key(p)} style={{ opacity: p.is_active ? 1 : 0.6 }}>
                    <Table.Td>
                      <Checkbox
                        checked={selected.includes(key(p))}
                        onChange={() => setSelected(selected.includes(key(p)) ? selected.filter((k) => k !== key(p)) : [...selected, key(p)])}
                        aria-label={`Select ${p.name}`}
                      />
                    </Table.Td>
                    <Table.Td>
                      <Group gap={10} wrap="nowrap">
                        <Tooltip label={KIND_LABEL[p.kind]}>
                          <Icon size={18} color="var(--mantine-color-dimmed)" />
                        </Tooltip>
                        <div style={{ minWidth: 0 }}>
                          <Anchor component="button" fw={600} size="sm" onClick={() => setDetails(p)}>
                            {p.name}
                          </Anchor>
                          <Text size="xs" c="dimmed">
                            {labelOf(data.types[p.kind], p.api_type)}
                            {p.paid_operations_enabled ? " · paid on" : ""}
                            {p.auto_provision ? " · orders servers" : ""}
                          </Text>
                        </div>
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      <HealthBadge p={p} />
                    </Table.Td>
                    <Table.Td miw={220}>
                      <Usage p={p} />
                    </Table.Td>
                    <Table.Td>
                      <Tooltip label={p.last_check?.checked_at ? fmtDate(p.last_check.checked_at) : "never"}>
                        <Text size="sm" c="dimmed">
                          {ago(p.last_check?.checked_at)}
                        </Text>
                      </Tooltip>
                    </Table.Td>
                    <Table.Td>
                      <Group gap={4} wrap="nowrap" justify="flex-end">
                        <Tooltip label="Check now (free, read-only)">
                          <ActionIcon variant="subtle" onClick={() => runChecks([p])} loading={checking.includes(key(p))} aria-label={`Check ${p.name}`}>
                            <IconRefresh size={16} />
                          </ActionIcon>
                        </Tooltip>
                        {data.can_edit && (
                          <Tooltip label="Settings">
                            <ActionIcon variant="subtle" onClick={() => setEditing(p)} aria-label={`Settings of ${p.name}`}>
                              <IconSettings size={16} />
                            </ActionIcon>
                          </Tooltip>
                        )}
                      </Group>
                    </Table.Td>
                  </Table.Tr>
                );
              })}
              {shown.length === 0 && (
                <Table.Tr>
                  <Table.Td colSpan={6}>
                    <Text size="sm" c="dimmed" ta="center" py="md">
                      {all.length ? "Nothing matches these filters" : "No providers yet: add a registrar, a DNS account and a hosting provider"}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              )}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </Card>
      {rows.length > PAGE && <Pager count={rows.length} page={page} onChange={setPage} size={PAGE} />}

      <Modal opened={!!details} onClose={() => setDetails(null)} title={details?.name} size="lg">
        {details && (
          <Stack>
            <Group gap="lg">
              <HealthBadge p={details} />
              <Text size="sm" c="dimmed">
                {KIND_LABEL[details.kind]} · {labelOf(data.types[details.kind], details.api_type)}
              </Text>
            </Group>
            {details.health_reason && (
              <Alert color={details.health === "failing" ? "red" : "yellow"} variant="light">
                {details.health_reason}
              </Alert>
            )}
            <Usage p={details} />
            <CheckResult check={details.last_check} />
            <Group justify="end">
              <Button variant="light" leftSection={<IconRefresh size={16} />} onClick={() => runChecks([details])} loading={checking.includes(key(details))}>
                Check now
              </Button>
              {data.can_edit && (
                <Button onClick={() => (setEditing(details), setDetails(null))} leftSection={<IconSettings size={16} />}>
                  Settings
                </Button>
              )}
            </Group>
          </Stack>
        )}
      </Modal>
      {editing && <EditModal provider={editing} onClose={() => setEditing(null)} />}
      {adding && <AddModal data={data} onClose={() => setAdding(false)} />}
    </Stack>
  );
}
