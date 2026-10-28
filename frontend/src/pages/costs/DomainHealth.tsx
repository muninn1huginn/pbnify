/**
 * Domain Health & Renewal, as parts of the Domains tab (apps/domains/health.py, renewal.py): the registry's view
 * of a domain, and renewing it or switching its auto-renew at the registrar.
 */
import { ActionIcon, Alert, Badge, Button, Group, List, Menu, Modal, Select, Stack, Table, Text, Tooltip } from "@mantine/core";
import { IconDots, IconRefresh, IconRepeat, IconRepeatOff, IconShieldCheck } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { post } from "../../api";
import { ago } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { plural, usd, type DomainRow } from "./shared";

const HEALTH = {
  ok: { label: "ok", color: "teal" },
  warning: { label: "warning", color: "yellow" },
  critical: { label: "at risk", color: "red" },
  unknown: { label: "unknown", color: "gray" },
} as const;

export function HealthBadge({ d }: { d: DomainRow }) {
  if (!d.registered) return <Text size="sm">—</Text>;
  if (!d.health)
    return (
      <Text size="xs" c="dimmed">
        not checked
      </Text>
    );
  const h = HEALTH[d.health];
  const badge = (
    <Badge size="sm" variant="light" color={h.color}>
      {h.label}
    </Badge>
  );
  return (
    <Tooltip
      multiline
      w={340}
      label={
        <Stack gap={2}>
          {d.health_problems.length ? d.health_problems.map((p) => <Text key={p.code} size="xs">• {p.message}</Text>) : <Text size="xs">Nothing wrong at the registry</Text>}
          {d.registry_statuses.length > 0 && <Text size="xs" c="dimmed">Registry: {d.registry_statuses.join(", ")}</Text>}
          <Text size="xs" c="dimmed">Checked {ago(d.health_checked_at)}</Text>
        </Stack>
      }
    >
      {badge}
    </Tooltip>
  );
}

/** What renewing costs: the registrar's renewal price per year, else the purchase price (as the server prices it). */
export function renewalPrice(d: DomainRow, years: number): number | null {
  if (d.renewal_price != null && d.renewal_years) return (Number(d.renewal_price) / d.renewal_years) * years;
  return d.purchase_price != null ? Number(d.purchase_price) * years : null;
}

export function RenewModal({ domains, onClose }: { domains: DomainRow[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [years, setYears] = useState("1");
  const n = Number(years);
  const renewable = domains.filter((d) => d.can_renew);
  const skipped = domains.filter((d) => !d.can_renew);
  const total = renewable.reduce((a, d) => a + (renewalPrice(d, n) ?? 0), 0);
  const renew = useMutation({
    mutationFn: () =>
      renewable.length === 1
        ? post<{ job: number }>(`/costs/domains/${renewable[0].id}/renew/`, { years: n }).then((r) => ({ jobs: { [renewable[0].name]: r.job }, refused: {} as Record<string, string> }))
        : post<{ jobs: Record<string, number>; refused: Record<string, string> }>("/costs/domains/renew/", { ids: renewable.map((d) => d.id), years: n }),
    onSuccess: (r) => {
      const refused = Object.entries(r.refused);
      if (Object.keys(r.jobs).length) notifyOk(`Renewing ${plural(Object.keys(r.jobs).length, "domain")}: see Jobs for the result`);
      if (refused.length) notifyError(new Error(refused.map(([name, why]) => `${name}: ${why}`).join("; ")));
      qc.invalidateQueries({ queryKey: ["costs"] });
      if (!refused.length) onClose();
    },
    onError: notifyError,
  });
  return (
    <Modal opened onClose={onClose} title={renewable.length === 1 ? `Renew ${renewable[0].name}` : `Renew ${plural(renewable.length, "domain")}`} size="lg">
      <Stack>
        <Select label="For" w={160} allowDeselect={false} value={years} onChange={(v) => setYears(v ?? "1")} data={[1, 2, 3, 5].map((y) => ({ value: String(y), label: plural(y, "year") }))} />
        <Table verticalSpacing={4} fz="sm">
          <Table.Tbody>
            {renewable.slice(0, 12).map((d) => (
              <Table.Tr key={d.id}>
                <Table.Td>{d.name}</Table.Td>
                <Table.Td c="dimmed">expires {d.expires_at ?? "—"}</Table.Td>
                <Table.Td ta="right">{usd(renewalPrice(d, n))}</Table.Td>
              </Table.Tr>
            ))}
            {renewable.length > 12 && (
              <Table.Tr>
                <Table.Td colSpan={3} c="dimmed">
                  and {renewable.length - 12} more
                </Table.Td>
              </Table.Tr>
            )}
          </Table.Tbody>
        </Table>
        <Group justify="space-between">
          <Text fw={600}>Total {usd(total)}</Text>
          <Text size="xs" c="dimmed">
            charged to the “domains” budget
          </Text>
        </Group>
        {skipped.length > 0 && (
          <Alert color="gray" variant="light" p="xs">
            <Text size="xs">
              Not renewable from here (the registrar's API cannot, e.g. Hostinger: renew in its panel): {skipped.map((d) => d.name).join(", ")}
            </Text>
          </Alert>
        )}
        <Text size="xs" c="dimmed">
          A real renewal needs paid operations on for the platform and for the registrar. Each domain is a job at the registrar; the new expiry comes back from it.
        </Text>
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button color="teal" disabled={!renewable.length} loading={renew.isPending} onClick={() => renew.mutate()}>
            Renew for {usd(total)}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export function RowActions({ d, onRenew }: { d: DomainRow; onRenew: (d: DomainRow) => void }) {
  const qc = useQueryClient();
  const done = () => qc.invalidateQueries({ queryKey: ["costs"] });
  const autoRenew = useMutation({
    mutationFn: (on: boolean) => post<{ auto_renew: boolean }>(`/costs/domains/${d.id}/auto-renew/`, { on }),
    onSuccess: (r) => (notifyOk(`${d.name}: auto-renew ${r.auto_renew ? "on" : "off"} at the registrar`), done()),
    onError: notifyError,
  });
  const check = useMutation({
    mutationFn: () => post<{ health: Record<string, { state: string }> }>("/costs/domains/check/", { ids: [d.id] }),
    onSuccess: (r) => (notifyOk(`${d.name}: ${r.health[d.name]?.state ?? "checked"}`), done()),
    onError: notifyError,
  });
  if (!d.registered) return null;
  return (
    <Menu position="bottom-end" withinPortal>
      <Menu.Target>
        <ActionIcon variant="subtle" size="sm" loading={autoRenew.isPending || check.isPending} aria-label={`Actions for ${d.name}`}>
          <IconDots size={14} />
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown>
        <Menu.Item leftSection={<IconRefresh size={14} />} disabled={!d.can_renew} onClick={() => onRenew(d)}>
          Renew…{!d.can_renew && " (in the registrar's panel)"}
        </Menu.Item>
        <Menu.Item
          leftSection={d.auto_renew ? <IconRepeatOff size={14} /> : <IconRepeat size={14} />}
          disabled={!d.can_set_auto_renew}
          onClick={() => autoRenew.mutate(!d.auto_renew)}
        >
          {d.auto_renew ? "Turn auto-renew off" : "Turn auto-renew on"}
          {!d.can_set_auto_renew && " (in the registrar's panel)"}
        </Menu.Item>
        <Menu.Item leftSection={<IconShieldCheck size={14} />} onClick={() => check.mutate()}>
          Check with the registry
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}

export function CheckAllButton() {
  const check = useMutation({
    mutationFn: () => post("/costs/domains/check/", {}),
    onSuccess: () => notifyOk("Checking every domain with its registry: the list updates as results come in"),
    onError: notifyError,
  });
  return (
    <Tooltip label="Ask the registries (RDAP): holds, redemption, delegation, transfer lock, expiry">
      <Button size="xs" variant="light" leftSection={<IconShieldCheck size={14} />} loading={check.isPending} onClick={() => check.mutate()} mb={2}>
        Check health
      </Button>
    </Tooltip>
  );
}

/** The domains at risk: the first few of them (`rows`) and how many there are in all. */
export function ProblemsList({ rows: atRisk, total }: { rows: Pick<DomainRow, "id" | "name" | "health_problems">[]; total: number }) {
  if (!total) return null;
  return (
    <Alert color="red" variant="light" mb="sm" title={`${plural(total, "domain")} at risk`}>
      <List size="sm" spacing={2}>
        {atRisk.slice(0, 8).map((d) => (
          <List.Item key={d.id}>
            <b>{d.name}</b>: {d.health_problems.filter((p) => p.severity === "critical").map((p) => p.message).join("; ")}
          </List.Item>
        ))}
      </List>
    </Alert>
  );
}
