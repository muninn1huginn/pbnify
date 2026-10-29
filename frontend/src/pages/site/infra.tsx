/** The site's infrastructure cards on its Overview: domain, DNS, server, HTTPS, placement. */
import { Alert, Anchor, Button, Card, Code, Group, Modal, Progress, Select, SimpleGrid, Stack, Table, Text } from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconExternalLink, IconFolder, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { api, filesLink, post, type Job, type Page, type ProvidersResponse, type Server, type SitePlacement, type SiteDetail, type SiteOverview } from "../../api";
import { StatusBadge, fmtDate, useMe } from "../../components/common";
import { notifyOk } from "../../components/notify";
import { ProviderLink, Rows, yesNo } from "./shared";

export function DomainCard({ d }: { d: SiteOverview["domain"] }) {
  return (
    <Card withBorder>
      <Text fw={600} mb="xs">
        Domain & registrar
      </Text>
      <Rows
        rows={[
          ["Registrar", <ProviderLink p={d.registrar} />],
          ["Status", <StatusBadge value={d.status} label={`${d.status} · ${d.source}`} />],
          [
            "Expires",
            d.expires_at ? (
              <Text span c={d.expiry_warning ? "red" : undefined} fw={d.expiry_warning ? 600 : undefined}>
                {d.expires_at} ({d.days_left} days)
              </Text>
            ) : (
              "—"
            ),
          ],
          ["Purchased", d.purchased_at ?? "—"],
          ["Auto-renew", yesNo(d.auto_renew)],
          ["WHOIS privacy", yesNo(d.whois_privacy)],
          ["Price", d.purchase_price ? `$${d.purchase_price}` : "—"],
        ]}
      />
    </Card>
  );
}

function LiveDns({ live }: { live: SiteOverview["dns"]["live"] }) {
  if (!live)
    return (
      <Text size="xs" c="dimmed">
        Not checked yet: Check now asks a public resolver what the internet sees.
      </Text>
    );
  const mark = (ok: boolean) => (ok ? <IconCheck size={14} color="var(--mantine-color-teal-6)" /> : <IconX size={14} color="var(--mantine-color-red-6)" />);
  return (
    <Stack gap={4}>
      <Group gap={6}>
        <StatusBadge value={live.ok ? "passed" : "failed"} label={live.ok ? "live DNS OK" : "live DNS problems"} />
        <Text size="xs" c="dimmed">
          {fmtDate(live.checked_at)}
        </Text>
      </Group>
      {live.nameservers && (
        <Group gap={4} wrap="nowrap" align="flex-start">
          {mark(live.nameservers.ok)}
          <Text size="xs">NS live: {live.nameservers.actual.join(", ") || "none"}</Text>
        </Group>
      )}
      {live.a?.map((a) => (
        <Group key={a.name} gap={4} wrap="nowrap" align="flex-start">
          {mark(a.ok)}
          <Text size="xs">
            {a.name} → {a.actual.join(", ") || "nothing"}
          </Text>
        </Group>
      ))}
      {live.problems.map((p) => (
        <Text key={p} size="xs" c="red">
          {p}
        </Text>
      ))}
    </Stack>
  );
}

function MoveModal({
  title,
  label,
  options,
  explain,
  url,
  field,
  onClose,
  siteId,
}: {
  title: string;
  label: string;
  options: { value: string; label: string; disabled?: boolean }[];
  explain: string;
  url: string;
  field: string;
  onClose: () => void;
  siteId: number;
}) {
  const qc = useQueryClient();
  const [target, setTarget] = useState<string | null>(null);
  const start = useMutation({
    mutationFn: () => post<Job>(url, { [field]: Number(target) }),
    onSuccess: (j) => {
      notifyOk(`Job #${j.id}: ${j.status}${j.error ? ` — ${j.error}` : ""}`);
      qc.invalidateQueries({ queryKey: ["site", String(siteId)] });
      qc.invalidateQueries({ queryKey: ["site-jobs", String(siteId)] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={title}>
      <Stack>
        <Select label={label} data={options} value={target} onChange={setTarget} placeholder={options.length ? "Choose" : "Nothing to choose from"} />
        <Text size="sm" c="dimmed">
          {explain}
        </Text>
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => start.mutate()} loading={start.isPending} disabled={!target}>
            Start
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export function DnsCard({ siteId, dns }: { siteId: number; dns: SiteOverview["dns"] }) {
  const qc = useQueryClient();
  const [moving, setMoving] = useState(false);
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersResponse>("/providers/"), enabled: moving });
  const check = useMutation({
    mutationFn: () => post<SiteDetail>(`/sites/${siteId}/dns_check/`),
    onSuccess: (site) => qc.setQueryData(["site", String(siteId)], site),
  });
  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs">
        <Text fw={600}>DNS</Text>
        <Group gap="xs">
          {dns.dashboard_url && (
            <Anchor href={dns.dashboard_url} target="_blank" size="xs">
              Open in Cloudflare <IconExternalLink size={12} />
            </Anchor>
          )}
          <Button size="xs" variant="subtle" onClick={() => setMoving(true)}>
            Change provider
          </Button>
          <Button size="xs" variant="light" onClick={() => check.mutate()} loading={check.isPending}>
            Check now
          </Button>
        </Group>
      </Group>
      {moving && (
        <MoveModal
          siteId={siteId}
          title="Move DNS to another provider"
          label="New DNS provider"
          options={(providers.data?.providers ?? [])
            .filter((p) => p.kind === "dns" && p.is_active)
            .map((p) => ({ value: String(p.id), label: `${p.name} (${p.api_type})`, disabled: p.id === dns.provider?.id }))}
          explain="Creates the zone at the new provider, copies the records and points the registrar's name servers at it. The old zone stays in place, so going back is quick. Name server changes can take hours to spread."
          url={`/sites/${siteId}/change_dns/`}
          field="dns_provider"
          onClose={() => setMoving(false)}
        />
      )}
      <Rows
        rows={[
          ["Provider", <ProviderLink p={dns.provider} />],
          ["Zone", dns.zone_id ? <Code>{dns.zone_id}</Code> : "not created"],
          ["Nameservers", dns.nameservers.length ? dns.nameservers.join(", ") : "—"],
        ]}
      />
      {dns.records.length > 0 ? (
        <Table mt="xs" verticalSpacing={2} fz="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Type</Table.Th>
              <Table.Th>Name</Table.Th>
              <Table.Th>Value</Table.Th>
              <Table.Th>TTL</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {dns.records.map((r) => (
              <Table.Tr key={`${r.type}-${r.name}`}>
                <Table.Td>{r.type}</Table.Td>
                <Table.Td>{r.name}</Table.Td>
                <Table.Td style={{ wordBreak: "break-all" }}>{r.content}</Table.Td>
                <Table.Td>{r.ttl}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      ) : (
        <Text size="sm" c="dimmed" mt="xs">
          No records yet.
        </Text>
      )}
      <Card.Section withBorder inheritPadding py="xs" mt="sm">
        <LiveDns live={dns.live} />
      </Card.Section>
    </Card>
  );
}

export function ServerCard({ siteId, deployed, server, filesPath }: { siteId: number; deployed: boolean; server: SiteOverview["server"]; filesPath: string }) {
  const [moving, setMoving] = useState(false);
  const isAdmin = useMe().data?.role === "admin";
  const servers = useQuery({
    queryKey: ["servers", "active-for-move"],
    queryFn: () => api<Page<Server>>("/servers/?status=active"),
    enabled: moving,
  });
  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs">
        <Text fw={600}>Server</Text>
        {deployed && (
          <Group gap={4}>
            {isAdmin && server && filesPath && (
              <Button size="xs" variant="subtle" leftSection={<IconFolder size={14} />} component={Link} to={filesLink(server.id, filesPath)}>
                Files
              </Button>
            )}
            <Button size="xs" variant="subtle" onClick={() => setMoving(true)}>
              Change server
            </Button>
          </Group>
        )}
      </Group>
      {moving && server && (
        <MoveModal
          siteId={siteId}
          title="Move the site to another server"
          label="New server"
          options={(servers.data?.results ?? []).map((s) => ({
            value: String(s.id),
            label: `${s.name} · ${s.provider_name}${isAdmin ? ` · ${s.ipv4 ?? "no IP"}` : ""} · ${s.site_count}/${s.capacity}`,
            disabled: s.id === server.id || s.site_count >= s.capacity,
          }))}
          explain="Builds and deploys the site on the new server, points DNS at it and waits until it answers there; only then is the site removed from the old server, so visitors see no downtime."
          url={`/sites/${siteId}/move/`}
          field="server"
          onClose={() => setMoving(false)}
        />
      )}
      {server ? (
        <Rows
          rows={[
            ["Name", isAdmin ? <Anchor component={Link} to="/servers">{server.name}</Anchor> : server.name],
            ["Provider", <ProviderLink p={server.provider} />],
            ["Status", <StatusBadge value={server.status} />],
            [
              "Reached via",
              server.ingress === "cloudflare_tunnel"
                ? `Cloudflare Tunnel${server.tunnel_id ? ` ${server.tunnel_id.slice(0, 8)}…` : ""}${isAdmin ? ` (LAN ${server.ssh_address ?? "—"})` : ""}`
                : [server.ipv4, server.ipv6].filter(Boolean).join(" · ") || "—",
            ],
            ["Region / ASN", [server.region, server.asn].filter(Boolean).join(" · ") || "—"],
            [
              "Load",
              <Stack gap={2}>
                <Progress value={(100 * server.site_count) / Math.max(1, server.capacity)} size="sm" />
                <Text size="xs" c="dimmed">
                  {server.site_count} / {server.capacity} sites
                </Text>
              </Stack>,
            ],
            ...(isAdmin ? [["Cost", `$${server.monthly_cost}/month`] as [string, React.ReactNode]] : []),
          ]}
        />
      ) : (
        <Text size="sm" c="dimmed">
          Not placed yet: Launch picks the cheapest server with free capacity.
        </Text>
      )}
    </Card>
  );
}

export function HttpsCard({ siteId, placed, up }: { siteId: number; placed: boolean; up: SiteOverview["uptime"] }) {
  const qc = useQueryClient();
  const check = useMutation({
    mutationFn: () => post<SiteDetail>(`/sites/${siteId}/health_check/`),
    onSuccess: (site) => qc.setQueryData(["site", String(siteId)], site),
  });
  const last = up.last;
  const pct = (w: SiteOverview["uptime"]["windows"]["24h"]) =>
    w.uptime_pct == null ? "—" : `${w.uptime_pct}%`;
  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs">
        <Text fw={600}>HTTPS & uptime</Text>
        <Button size="xs" variant="light" onClick={() => check.mutate()} loading={check.isPending} disabled={!placed}>
          Check now
        </Button>
      </Group>
      <Rows
        rows={[
          [
            "Last check",
            last?.checked_at ? (
              <>
                <StatusBadge value={last.ok ? "passed" : "failed"} label={last.ok ? "OK" : "failing"} />{" "}
                <Text span size="xs" c="dimmed">
                  {fmtDate(last.checked_at)}
                  {last.status_code ? ` · HTTP ${last.status_code}` : ""}
                  {last.response_ms != null ? ` · ${last.response_ms} ms` : ""}
                  {last.mode === "local" ? " · local test node" : ""}
                </Text>
                {last.problems?.map((p) => (
                  <Text key={p} size="xs" c="red">
                    {p}
                  </Text>
                ))}
              </>
            ) : (
              "never"
            ),
          ],
          [
            "SSL certificate",
            up.ssl_days_left == null ? "—" : (
              <Text span c={up.ssl_days_left < 14 ? "red" : undefined}>
                {up.ssl_days_left} days left
              </Text>
            ),
          ],
          ["Uptime", `24h ${pct(up.windows["24h"])} · 7d ${pct(up.windows["7d"])} · 30d ${pct(up.windows["30d"])}`],
          [
            "Avg response",
            up.windows["7d"].avg_response_ms == null ? "—" : `${up.windows["7d"].avg_response_ms} ms (7 days, ${up.windows["7d"].checks} checks)`,
          ],
          [
            "Open alerts",
            up.open_alerts.length ? (
              <Stack gap={2}>
                {up.open_alerts.map((a) => (
                  <Text key={a.message} size="xs" c={a.severity === "critical" ? "red" : "orange"}>
                    {a.message} · since {fmtDate(a.opened_at)}
                  </Text>
                ))}
              </Stack>
            ) : (
              "none"
            ),
          ],
        ]}
      />
      {!placed && (
        <Text size="xs" c="dimmed" mt="xs">
          Checks start once the site is placed on a server; live sites are probed every hour.
        </Text>
      )}
    </Card>
  );
}

export function PlacementCard({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const placement = useQuery({ queryKey: ["placement", siteId], queryFn: () => api<SitePlacement>(`/sites/${siteId}/placement/`) });
  const set = useMutation({
    mutationFn: (body: Record<string, number | null>) => post<SitePlacement>(`/sites/${siteId}/placement/`, body),
    onSuccess: (p) => {
      qc.setQueryData(["placement", siteId], p);
      qc.invalidateQueries({ queryKey: ["site", String(siteId)] });
    },
  });
  const p = placement.data;
  if (!p) return null;
  const chosen = p.server.options.find((o) => o.id === p.server.id);
  return (
    <Card withBorder>
      <Text fw={600}>Placement</Text>
      <Text size="xs" c="dimmed" mb="sm">
        Where Launch will put this site and which DNS it will use. Automatic unless you pick one; the reason is always shown.
      </Text>
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Stack gap={6}>
          <Select
            label="Server"
            value={p.server.manual ? String(p.server.id) : "auto"}
            onChange={(v) => set.mutate({ server: v === "auto" || !v ? null : Number(v) })}
            allowDeselect={false}
            data={[
              { value: "auto", label: `Automatic${!p.server.manual && p.server.name ? ` → ${p.server.name}` : ""}` },
              ...p.server.options.map((o) => ({
                value: String(o.id),
                label: `${o.name} · ${o.provider} · ${o.sites}/${o.capacity}${o.tunnel ? " · tunnel" : ""}${o.warnings.length ? " ⚠" : ""}`,
              })),
            ]}
          />
          <Text size="xs" c="dimmed">
            {p.server.name ?? "No server"}: {p.server.reason}
          </Text>
          {chosen?.warnings.map((w) => (
            <Text key={w} size="xs" c="orange">
              ⚠ {w}
            </Text>
          ))}
        </Stack>
        <Stack gap={6}>
          <Select
            label="DNS"
            value={p.dns.manual ? String(p.dns.id) : "auto"}
            disabled={p.dns.locked}
            onChange={(v) => set.mutate({ dns_provider: v === "auto" || !v ? null : Number(v) })}
            allowDeselect={false}
            data={[
              { value: "auto", label: `Automatic${!p.dns.manual && p.dns.name ? ` → ${p.dns.name}` : ""}` },
              ...p.dns.options.map((o) => ({
                value: String(o.id),
                label: `${o.name} (${o.api_type}) · ${o.zones}${o.max_zones ? `/${o.max_zones}` : ""} zones · ${o.sites} network sites${o.nameservers ? ` · NS ${o.nameservers}` : ""}`,
              })),
            ]}
          />
          <Text size="xs" c="dimmed">
            {p.dns.name ?? "No DNS"}: {p.dns.reason}
          </Text>
        </Stack>
      </SimpleGrid>
      {p.conflict && (
        <Alert color="red" variant="light" mt="sm" icon={<IconAlertTriangle size={18} />}>
          {p.conflict}
        </Alert>
      )}
    </Card>
  );
}
