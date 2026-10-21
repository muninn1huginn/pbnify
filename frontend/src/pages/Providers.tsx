import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Card,
  CopyButton,
  Group,
  Modal,
  NumberInput,
  PasswordInput,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  Text,
  TextInput,
  Title,
  Tooltip,
} from "@mantine/core";
import { IconCheck, IconCopy, IconInfoCircle } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, patch, post, type Provider, type ProviderKind, type ProvidersResponse } from "../api";
import { Loading, fmtDate, labelOf } from "../components/common";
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
    default_capacity: provider.default_capacity ?? 6,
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

function ProviderCard({ provider, data, onEdit }: { provider: Provider; data: ProvidersResponse; onEdit: () => void }) {
  const qc = useQueryClient();
  const check = useMutation({
    mutationFn: () => post<Provider>(`/providers/${provider.kind}/${provider.id}/check/`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["providers"] }),
  });
  return (
    <Card withBorder>
      <Group justify="space-between" mb={6}>
        <div>
          <Text fw={600}>{provider.name}</Text>
          <Text size="xs" c="dimmed">
            {labelOf(data.types[provider.kind], provider.api_type)}
          </Text>
        </div>
        <Group gap={6}>
          {!provider.is_active && (
            <Badge color="gray" variant="light" radius="sm">
              inactive
            </Badge>
          )}
          {provider.paid_operations_enabled && (
            <Badge color="orange" variant="light" radius="sm">
              paid on
            </Badge>
          )}
          <Badge color={provider.complete ? "teal" : "yellow"} variant="light" radius="sm">
            {provider.complete ? "credentials set" : "credentials missing"}
          </Badge>
        </Group>
      </Group>
      <CheckResult check={provider.last_check} />
      <Group mt="sm" gap="xs">
        <Button size="xs" variant="light" onClick={() => check.mutate()} loading={check.isPending}>
          Check
        </Button>
        {data.can_edit && (
          <Button size="xs" variant="subtle" onClick={onEdit}>
            Settings
          </Button>
        )}
      </Group>
    </Card>
  );
}

export default function ProvidersPage() {
  const { data, isLoading } = useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersResponse>("/providers/") });
  const [editing, setEditing] = useState<Provider | null>(null);
  const [adding, setAdding] = useState(false);
  if (isLoading || !data) return <Loading />;
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Providers</Title>
        {data.can_edit && <Button onClick={() => setAdding(true)}>Add provider</Button>}
      </Group>
      <Alert variant="light" icon={<IconInfoCircle size={18} />}>
        <Stack gap={4}>
          {data.public_ip ? (
            <Group gap={6}>
              <Text size="sm">
                Platform public IP for API whitelists (Namecheap, Vultr): <b>{data.public_ip}</b>
              </Text>
              <CopyButton value={data.public_ip}>
                {({ copied, copy }) => (
                  <Tooltip label={copied ? "Copied" : "Copy"}>
                    <ActionIcon variant="subtle" size="sm" onClick={copy} aria-label="Copy IP">
                      {copied ? <IconCheck size={14} /> : <IconCopy size={14} />}
                    </ActionIcon>
                  </Tooltip>
                )}
              </CopyButton>
            </Group>
          ) : (
            <Text size="sm">Set PLATFORM_PUBLIC_IP to show the IP to whitelist at Namecheap and Vultr.</Text>
          )}
          <Text size="sm">
            Paid operations on the platform: <b>{data.paid_operations_enabled ? "enabled" : "disabled"}</b>. Check only
            makes free, read-only calls. Secrets are never shown again after saving.
          </Text>
        </Stack>
      </Alert>
      {SECTIONS.map((s) => {
        const items = data.providers.filter((p) => p.kind === s.kind);
        return (
          <Stack key={s.kind} gap="xs">
            <div>
              <Title order={4}>{s.title}</Title>
              <Text size="sm" c="dimmed">
                {s.hint}
              </Text>
            </div>
            {items.length ? (
              <SimpleGrid cols={{ base: 1, md: 2, xl: 3 }}>
                {items.map((p) => (
                  <ProviderCard key={`${p.kind}-${p.id}`} provider={p} data={data} onEdit={() => setEditing(p)} />
                ))}
              </SimpleGrid>
            ) : (
              <Text size="sm" c="dimmed">
                None yet.
              </Text>
            )}
          </Stack>
        );
      })}
      {editing && <EditModal provider={editing} onClose={() => setEditing(null)} />}
      {adding && <AddModal data={data} onClose={() => setAdding(false)} />}
    </Stack>
  );
}
