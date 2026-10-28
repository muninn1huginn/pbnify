import {
  Alert,
  Anchor,
  Badge,
  Box,
  Button,
  Card,
  Checkbox,
  Code,
  ColorInput,
  Grid,
  Group,
  List,
  Modal,
  Progress,
  ScrollArea,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  Textarea,
  TextInput,
  Title,
  Tooltip,
} from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconChevronRight, IconCircleDashed, IconEdit, IconExternalLink, IconFolder, IconLayoutBoard, IconRefresh, IconSparkles, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import {
  api,
  filesLink,
  patch,
  post,
  put,
  type BrandProfile,
  type Job,
  type Page,
  type ProvidersResponse,
  type Server,
  type Placement,
  type SiteDetail,
  type SiteOverview,
  type WaybackPlan,
} from "../api";
import { AiGeneratorTab } from "./aigen";
import { Loading, StatusBadge, fmtDate, fmtTs, labelOf, useMe, useMeta } from "../components/common";
import CrawlerCard from "../components/CrawlerCard";
import { TagEditor } from "../components/tags";
import { SiteTraffic } from "./traffic/SiteTraffic";
import { MigrationTab } from "./migration/MigrationTab";
import { notifyOk } from "../components/notify";
import { SiteInterlinking } from "./interlinking";
import { SiteRedirects } from "./redirects";

const ACTIVE = ["pending", "running", "waiting"];

function useSite(id: string, live = false) {
  return useQuery({
    queryKey: ["site", id],
    queryFn: () => api<SiteDetail>(`/sites/${id}/`),
    refetchInterval: live ? 3000 : false,
  });
}

function useSiteJobs(id: string) {
  return useQuery({
    queryKey: ["site-jobs", id],
    queryFn: () => api<Job[]>(`/sites/${id}/jobs/`),
    refetchInterval: (q) => (q.state.data?.some((j) => ACTIVE.includes(j.status)) ? 3000 : false),
  });
}

function JobsTable({ jobs }: { jobs: Job[] }) {
  if (!jobs.length)
    return (
      <Text size="sm" c="dimmed">
        No jobs yet
      </Text>
    );
  return (
    <Table verticalSpacing={4}>
      <Table.Tbody>
        {jobs.map((j) => (
          <Table.Tr key={j.id}>
            <Table.Td>
              <Anchor component={Link} to={`/jobs/${j.id}`} size="sm">
                #{j.id} {j.job_type}
              </Anchor>
            </Table.Td>
            <Table.Td>
              <StatusBadge value={j.status} />
            </Table.Td>
            <Table.Td>
              <Text size="xs" c="dimmed">
                {fmtDate(j.created_at)}
              </Text>
            </Table.Td>
            <Table.Td>
              <Text size="xs" c="red" lineClamp={1}>
                {j.error}
              </Text>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
}

const STAGE_ICON = { done: IconCheck, failed: IconX, pending: IconCircleDashed };
const STAGE_COLOR = { done: "teal", failed: "red", pending: "gray" };

function LaunchPath({ path }: { path: SiteOverview["launch_path"] }) {
  const failed = path.find((p) => p.state === "failed");
  return (
    <Stack gap={4}>
      <Group gap={4} wrap="wrap">
        {path.map((p, i) => {
          const Icon = STAGE_ICON[p.state];
          return (
            <Group key={p.key} gap={4} wrap="nowrap">
              {i > 0 && <IconChevronRight size={14} color="var(--mantine-color-dimmed)" />}
              <Badge variant="light" color={STAGE_COLOR[p.state]} radius="sm" leftSection={<Icon size={12} />}>
                {p.label}
              </Badge>
            </Group>
          );
        })}
      </Group>
      {failed && (
        <Text size="xs" c="red" style={{ wordBreak: "break-word" }}>
          {failed.label} failed
          {failed.job && (
            <>
              {" "}
              (
              <Anchor component={Link} to={`/jobs/${failed.job}`} size="xs">
                job #{failed.job}
              </Anchor>
              )
            </>
          )}
          : {failed.error}
        </Text>
      )}
    </Stack>
  );
}

function Rows({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <SimpleGrid cols={{ base: 1, xs: 2, sm: Math.min(rows.length, 4), lg: Math.min(rows.length, 7) }} spacing="md" verticalSpacing="sm">
      {rows.map(([k, v], i) => (
        <div key={k || i}>
          <Text size="xs" c="dimmed" fw={500}>
            {k || "\u00a0"}
          </Text>
          <Text component="div" size="sm" style={{ wordBreak: "break-word" }}>
            {v ?? "—"}
          </Text>
        </div>
      ))}
    </SimpleGrid>
  );
}

function ProviderLink({ p }: { p: { name: string; api_type: string; is_active: boolean } | null }) {
  const isAdmin = useMe().data?.role === "admin";
  if (!p) return <Text span c="dimmed">not set</Text>;
  return (
    <>
      {isAdmin ? (
        <Anchor component={Link} to="/providers">
          {p.name}
        </Anchor>
      ) : (
        <Text span>{p.name}</Text>
      )}{" "}
      <Text span size="xs" c="dimmed">
        {p.api_type}
        {p.is_active ? "" : " · inactive"}
      </Text>
    </>
  );
}

const yesNo = (v: boolean) => (v ? "yes" : "no");

function DomainCard({ d }: { d: SiteOverview["domain"] }) {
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

function DnsCard({ siteId, dns }: { siteId: number; dns: SiteOverview["dns"] }) {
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

function ServerCard({ siteId, deployed, server, filesPath }: { siteId: number; deployed: boolean; server: SiteOverview["server"]; filesPath: string }) {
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

function HttpsCard({ siteId, placed, up }: { siteId: number; placed: boolean; up: SiteOverview["uptime"] }) {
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

function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 ** 2).toFixed(1)} MB`;
}

function ReleasesCard({ siteId, releases }: { siteId: number; releases: SiteOverview["releases"] }) {
  const qc = useQueryClient();
  const rollback = useMutation({
    mutationFn: (release: string) => post<{ release: string }>(`/sites/${siteId}/rollback/`, { release }),
    onSuccess: (r) => {
      notifyOk(`Now serving ${r.release}`);
      qc.invalidateQueries({ queryKey: ["site", String(siteId)] });
    },
  });
  return (
    <Card withBorder>
      <Text fw={600} mb="xs">
        Releases
      </Text>
      {releases.length ? (
        <Table verticalSpacing={4} fz="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Release</Table.Th>
              <Table.Th>Built</Table.Th>
              <Table.Th>Files</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {releases.map((r) => (
              <Table.Tr key={r.name}>
                <Table.Td>
                  <Code>{r.name.slice(0, 14)}</Code>{" "}
                  {r.current && <Badge size="xs" color="teal" variant="light">current</Badge>}
                  {r.previous && <Badge size="xs" variant="light">previous</Badge>}
                </Table.Td>
                <Table.Td>{fmtDate(r.created_at)}</Table.Td>
                <Table.Td>{r.files ? `${r.files} · ${fmtBytes(r.size_bytes)}` : "—"}</Table.Td>
                <Table.Td>
                  {r.current ? null : r.on_server ? (
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      color="orange"
                      onClick={() => rollback.mutate(r.name)}
                      loading={rollback.isPending && rollback.variables === r.name}
                    >
                      Switch to
                    </Button>
                  ) : (
                    <Text span size="xs" c="dimmed">
                      removed from server
                    </Text>
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      ) : (
        <Text size="sm" c="dimmed">
          No releases yet: Launch builds and uploads the first one.
        </Text>
      )}
    </Card>
  );
}

/** A site from before the AI Generator: its starter pages still come from the brand profile. An AI site keeps its
 * name, facts, contacts and legal text in the generator. */
const legacyBrand = (site: SiteDetail) => site.kind === "generated" && !site.has_ai && !!site.brand;

function ContentCard({ site, onOpen }: { site: SiteDetail; onOpen: (tab: string) => void }) {
  const plan = site.wayback_plan;
  const q = plan?.quality_report.summary;
  return (
    <Card withBorder>
      <Text fw={600} mb="xs">
        Content
      </Text>
      {site.kind === "wayback" ? (
        <Rows
          rows={[
            ["Snapshot", plan?.target_timestamp ? fmtTs(plan.target_timestamp) : "not chosen yet"],
            ["Pages", q ? `${q.pages_restored} / ${q.pages_total}` : "—"],
            ["Resources", q ? `${q.assets_restored ?? q.assets_total - q.assets_missing} / ${q.assets_total}` : "—"],
            ["Quality", q ? <StatusBadge value={plan!.review_status} label={`${plan!.review_status} · score ${q.score}`} /> : "—"],
            ["", <Anchor component="button" size="sm" onClick={() => onOpen("wayback")}>Open Wayback tab</Anchor>],
          ]}
        />
      ) : legacyBrand(site) ? (
        <Rows
          rows={[
            ["Brand", site.brand?.brand_name ?? "no brand profile yet"],
            ["", <Anchor component="button" size="sm" onClick={() => onOpen("brand")}>Open brand profile</Anchor>],
          ]}
        />
      ) : (
        <Rows
          rows={[
            ["Site", site.brand_name ?? "not set up yet"],
            ["", <Anchor component="button" size="sm" onClick={() => onOpen("ai")}>Open the AI Generator</Anchor>],
          ]}
        />
      )}
    </Card>
  );
}

function DeleteSite({ site }: { site: SiteDetail }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState("");
  const [everything, setEverything] = useState(true);
  const registrar = site.overview.domain.registrar?.name;
  const dns = site.overview.dns.provider?.name;
  const remove = useMutation({
    mutationFn: () =>
      api(`/sites/${site.id}/?confirm=${encodeURIComponent(typed.trim())}${everything ? "&everything=1" : ""}`, { method: "DELETE" }),
    onSuccess: () => {
      notifyOk(everything ? `${site.domain_name}: site, DNS zone and domain removed` : `${site.domain_name} deleted`);
      qc.removeQueries({ queryKey: ["site", String(site.id)] });
      qc.invalidateQueries({ queryKey: ["sites"] });
      qc.invalidateQueries({ queryKey: ["domains"] });
      navigate("/sites");
    },
  });
  return (
    <Card withBorder style={{ borderColor: "var(--mantine-color-red-4)" }}>
      <Text fw={600} c="red" mb={4}>
        Delete site
      </Text>
      <Text size="sm" c="dimmed" mb="sm">
        Removes the site from its server ({site.server_name ?? "not deployed"}), its releases, restored archive,
        uptime history and settings — and, unless you choose to keep them, its DNS zone and the domain on the platform
        (name servers go back to the registrar; the domain stays registered to you).
      </Text>
      <Button color="red" variant="light" onClick={() => setOpen(true)}>
        Delete {site.domain_name}
      </Button>
      <Modal opened={open} onClose={() => setOpen(false)} title={`Delete ${site.domain_name}?`}>
        <Stack>
          <Text size="sm">
            This cannot be undone. {site.server_name ? "The site stops being served right away." : ""}
          </Text>
          <Checkbox
            checked={everything}
            onChange={(e) => setEverything(e.currentTarget.checked)}
            label="Remove everything"
            description={
              `Also delete the DNS zone${dns ? ` at ${dns}` : ""}, point the name servers back to ${registrar ?? "the registrar"}'s ` +
              "and remove the domain from the platform. The domain stays registered to you. Untick to keep the domain and DNS for a new site."
            }
          />
          <TextInput
            label={`Type ${site.domain_name} to confirm`}
            value={typed}
            onChange={(e) => setTyped(e.currentTarget.value)}
            data-autofocus
          />
          <Group justify="end">
            <Button variant="default" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button
              color="red"
              onClick={() => remove.mutate()}
              loading={remove.isPending}
              disabled={typed.trim().toLowerCase() !== site.domain_name}
            >
              Delete
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Card>
  );
}

/** Before the first deploy: where the site will go and which DNS it will use, why, and a way to choose. */
function PlacementCard({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const placement = useQuery({ queryKey: ["placement", siteId], queryFn: () => api<Placement>(`/sites/${siteId}/placement/`) });
  const set = useMutation({
    mutationFn: (body: Record<string, number | null>) => post<Placement>(`/sites/${siteId}/placement/`, body),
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

function Overview({ site, onOpen }: { site: SiteDetail; onOpen: (tab: string) => void }) {
  const meta = useMeta();
  const isAdmin = useMe().data?.role === "admin";
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
    qc.invalidateQueries({ queryKey: ["site-jobs", String(site.id)] });
  };
  const run = useMutation({
    mutationFn: (what: "launch" | "redeploy") => post<Job[]>(`/sites/${what}/`, { ids: [site.id] }),
    onSuccess: (j) => (notifyOk(`Job #${j[0]?.id}: ${j[0]?.status}`), refresh()),
  });
  const rollback = useMutation({
    mutationFn: () => post<{ release: string }>(`/sites/${site.id}/rollback/`),
    onSuccess: (r) => (notifyOk(`Rolled back to ${r.release}`), refresh()),
  });
  const newLook = useMutation({
    mutationFn: () => post<SiteDetail>(`/sites/${site.id}/new_look/`),
    onSuccess: () => (notifyOk("New look: rebuild & redeploy to publish it"), refresh()),
  });
  const health = site.last_health;
  return (
    <Stack>
      <Card withBorder>
        <Group justify="space-between" mb="xs">
          <Text fw={600}>Site</Text>
          <Group gap="xs">
            <Tooltip label={site.launch_blocker} disabled={!site.launch_blocker} withArrow multiline w={320}>
              <span>
                <Button size="xs" onClick={() => run.mutate("launch")} disabled={!!site.launch_blocker} loading={run.isPending && run.variables === "launch"}>
                  Launch
                </Button>
              </span>
            </Tooltip>
            <Tooltip label={site.build_blocker} disabled={!site.build_blocker} withArrow multiline w={320}>
              <span>
                <Button size="xs" variant="light" onClick={() => run.mutate("redeploy")} disabled={!site.server || !!site.build_blocker} loading={run.isPending && run.variables === "redeploy"}>
                  Rebuild & redeploy
                </Button>
              </span>
            </Tooltip>
            <Tooltip label="Other markup, paths, colours, robots.txt, sitemap and headers from the next build" withArrow>
              <Button size="xs" variant="subtle" onClick={() => newLook.mutate()} loading={newLook.isPending}>
                New look
              </Button>
            </Tooltip>
            <Button size="xs" variant="subtle" color="orange" onClick={() => rollback.mutate()} disabled={!site.previous_release} loading={rollback.isPending}>
              Roll back
            </Button>
          </Group>
        </Group>
        {site.launch_blocker && (
          <Alert color="yellow" variant="light" mb="xs" p="xs">
            <Text size="sm">
              Launch waits: {site.launch_blocker}.{" "}
              {site.kind === "migrated" && (
                <Anchor component="button" size="sm" onClick={() => onOpen("migration")}>
                  Open the Migration tab
                </Anchor>
              )}
            </Text>
          </Alert>
        )}
        <Rows
          rows={[
            ["Status", <StatusBadge value={site.status} label={labelOf(meta.data?.site_statuses, site.status)} />],
            ["Type", labelOf(meta.data?.site_kinds, site.kind)],
            ["Server", site.server_name ?? "not placed yet"],
            [
              "Release",
              <>
                {site.current_release || "—"}
                {site.previous_release && (
                  <Text span size="xs" c="dimmed">
                    {" "}
                    (previous {site.previous_release})
                  </Text>
                )}
              </>,
            ],
            [
              "Health",
              health?.checked_at ? (
                <>
                  <StatusBadge value={health.ok ? "passed" : "failed"} label={health.ok ? "OK" : "failing"} />{" "}
                  <Text span size="xs" c="dimmed">
                    {fmtDate(health.checked_at)}
                  </Text>
                  {health.problems?.map((p) => (
                    <Text key={p} size="xs" c="red">
                      {p}
                    </Text>
                  ))}
                </>
              ) : (
                "—"
              ),
            ],
            ["Live since", fmtDate(site.went_live_at)],
          ]}
        />
      </Card>
      {!site.current_release && <PlacementCard siteId={site.id} />}
      <DomainCard d={site.overview.domain} />
      <DnsCard siteId={site.id} dns={site.overview.dns} />
      <ServerCard siteId={site.id} deployed={Boolean(site.server && site.current_release)} server={site.overview.server} filesPath={site.remote_path} />
      <HttpsCard siteId={site.id} placed={Boolean(site.server)} up={site.overview.uptime} />
      <ContentCard site={site} onOpen={onOpen} />
      <ReleasesCard siteId={site.id} releases={site.overview.releases} />
      <CrawlerCard siteId={site.id} isAdmin={isAdmin} />
      <DeleteSite site={site} />
    </Stack>
  );
}

const EMPTY_BRAND: BrandProfile = {
  brand_name: "",
  tagline: "",
  cosmetic_niche: "skincare",
  market: "",
  locale: "en",
  target_audience: "",
  positioning: "",
  tone_of_voice: "",
  primary_color: "#7a4b5c",
  secondary_color: "#f6efe9",
  accent_color: "#c58b6b",
  font_heading: "Playfair Display",
  font_body: "Inter",
  content_constraints: "",
  contacts: {},
  verified_business_facts: {},
  legal_disclosures: "",
};

function kvToText(o: Record<string, string>) {
  return Object.entries(o)
    .map(([k, v]) => `${k}: ${v}`)
    .join("\n");
}

function textToKv(t: string): Record<string, string> {
  return Object.fromEntries(
    t
      .split("\n")
      .map((l) => l.split(/:(.*)/s).map((x) => x.trim()))
      .filter(([k, v]) => k && v)
      .map(([k, v]) => [k, v]),
  );
}

function BrandTab({ site }: { site: SiteDetail }) {
  const meta = useMeta();
  const qc = useQueryClient();
  const [form, setForm] = useState<BrandProfile>(site.brand ?? { ...EMPTY_BRAND, locale: site.locale, cosmetic_niche: site.has_ai ? "" : "skincare" });
  const [contacts, setContacts] = useState(kvToText(site.brand?.contacts ?? {}));
  const [facts, setFacts] = useState(kvToText(site.brand?.verified_business_facts ?? {}));
  const set = (k: keyof BrandProfile) => (v: string) => setForm({ ...form, [k]: v });
  const ev = (k: keyof BrandProfile) => (e: { currentTarget: { value: string } }) => set(k)(e.currentTarget.value);
  const invalidate = () => qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
  const save = useMutation({
    mutationFn: () => put<BrandProfile>(`/sites/${site.id}/brand/`, { ...form, contacts: textToKv(contacts), verified_business_facts: textToKv(facts) }),
    onSuccess: (b) => (setForm(b), notifyOk("Brand profile saved"), invalidate()),
  });
  const approve = useMutation({
    mutationFn: () => post<BrandProfile>(`/sites/${site.id}/approve_brand/`),
    onSuccess: (b) => (setForm(b), notifyOk("Brand profile approved"), invalidate()),
  });
  return (
    <Stack>
      <Group>
        {form.approval_status && <StatusBadge value={form.approval_status} />}
        {form.approved_at && (
          <Text size="xs" c="dimmed">
            approved {fmtDate(form.approved_at)}
          </Text>
        )}
      </Group>
      <SimpleGrid cols={{ base: 1, sm: 2, md: site.has_ai ? 3 : 4 }}>
        <TextInput label="Brand name" required value={form.brand_name} onChange={ev("brand_name")} />
        {!site.has_ai && <Select label="Cosmetic niche" data={meta.data?.niches ?? []} value={form.cosmetic_niche} onChange={(v) => set("cosmetic_niche")(v ?? "")} />}
        <TextInput label="Market (ISO)" required value={form.market} onChange={ev("market")} placeholder="UA, PL, DE…" />
        <TextInput label="Locale" required value={form.locale} onChange={ev("locale")} />
      </SimpleGrid>
      <TextInput label="Tagline" value={form.tagline} onChange={ev("tagline")} />
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Textarea label="Target audience" autosize minRows={2} value={form.target_audience} onChange={ev("target_audience")} />
        <Textarea label="Positioning" autosize minRows={2} value={form.positioning} onChange={ev("positioning")} />
      </SimpleGrid>
      <TextInput label="Tone of voice" value={form.tone_of_voice} onChange={ev("tone_of_voice")} />
      <SimpleGrid cols={{ base: 1, sm: 3, md: 5 }}>
        <ColorInput label="Primary" value={form.primary_color} onChange={set("primary_color")} />
        <ColorInput label="Secondary" value={form.secondary_color} onChange={set("secondary_color")} />
        <ColorInput label="Accent" value={form.accent_color} onChange={set("accent_color")} />
        <TextInput label="Heading font" value={form.font_heading} onChange={ev("font_heading")} />
        <TextInput label="Body font" value={form.font_body} onChange={ev("font_body")} />
      </SimpleGrid>
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Textarea
          label="Contacts"
          description="Real contacts only, one per line as “Label: value”. Empty = no contacts page."
          autosize
          minRows={3}
          value={contacts}
          onChange={(e) => setContacts(e.currentTarget.value)}
        />
        <Textarea
          label="Verified business facts"
          description="“Fact: source” per line. Only these facts are ever published."
          autosize
          minRows={3}
          value={facts}
          onChange={(e) => setFacts(e.currentTarget.value)}
        />
      </SimpleGrid>
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Textarea label="Content constraints" autosize minRows={2} value={form.content_constraints} onChange={ev("content_constraints")} />
        <Textarea label="Legal disclosures" autosize minRows={2} value={form.legal_disclosures} onChange={ev("legal_disclosures")} />
      </SimpleGrid>
      <Group>
        <Button onClick={() => save.mutate()} loading={save.isPending}>
          Save
        </Button>
        <Button variant="light" color="teal" onClick={() => approve.mutate()} disabled={!form.id || form.approval_status === "approved"} loading={approve.isPending}>
          Approve
        </Button>
        <Text size="xs" c="dimmed">
          Editing an approved profile returns it to “proposed”; launch requires approval.
        </Text>
      </Group>
    </Stack>
  );
}

function SnapshotCard({ site, plan }: { site: SiteDetail; plan: WaybackPlan }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState(plan.timestamp_set_manually ? "manual" : "auto");
  const [ts, setTs] = useState(plan.timestamp_set_manually ? plan.target_timestamp : "");
  const [host, setHost] = useState(plan.source_host);
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
    qc.invalidateQueries({ queryKey: ["site-jobs", String(site.id)] });
  };
  const save = useMutation({
    mutationFn: () =>
      patch<WaybackPlan>(`/sites/${site.id}/wayback/`, {
        source_host: host,
        timestamp_set_manually: mode === "manual",
        ...(mode === "manual" ? { target_timestamp: ts.replace(/\D/g, "") } : {}),
      }),
    onSuccess: () => (notifyOk("Snapshot settings saved"), invalidate()),
  });
  const analyze = useMutation({
    mutationFn: () => post<Job>(`/sites/${site.id}/wayback/analyze/`),
    onSuccess: (j) => (notifyOk(`Analysis job #${j.id}: ${j.status}`), invalidate()),
  });
  const samples = plan.selection_report.samples ?? [];
  return (
    <Card withBorder>
      <Text fw={600}>1. Snapshot</Text>
      <Text size="xs" c="dimmed" mb="sm">
        Metadata only — lists the archive and picks the snapshot, nothing is downloaded.
      </Text>
      <Stack gap="sm">
        <TextInput label="Host in the archive" value={host} onChange={(e) => setHost(e.currentTarget.value)} />
        <SegmentedControl
          value={mode}
          onChange={setMode}
          data={[
            { value: "auto", label: "Detect automatically" },
            { value: "manual", label: "Set date manually" },
          ]}
        />
        {mode === "manual" && (
          <TextInput
            label="Snapshot date"
            description="YYYYMMDD or YYYYMMDDhhmmss. Each file is taken at its newest version up to the end of this date."
            placeholder="20160301"
            value={ts}
            onChange={(e) => setTs(e.currentTarget.value)}
          />
        )}
        <Group>
          <Button variant="light" onClick={() => save.mutate()} loading={save.isPending}>
            Save
          </Button>
          <Button variant="outline" onClick={() => analyze.mutate()} loading={analyze.isPending}>
            Analyze archive
          </Button>
        </Group>
        <SimpleGrid cols={{ base: 2, sm: 4 }}>
          <div>
            <Text size="xs" c="dimmed">
              Chosen snapshot
            </Text>
            <Text fw={600}>{fmtTs(plan.target_timestamp)}</Text>
          </div>
          <div>
            <Text size="xs" c="dimmed">
              Drop / change detected
            </Text>
            <Text fw={600}>{plan.cutoff_timestamp ? fmtTs(plan.cutoff_timestamp) : "none"}</Text>
          </div>
          <div>
            <Text size="xs" c="dimmed">
              Earlier era left out (up to)
            </Text>
            <Text fw={600}>{!plan.timestamp_set_manually && plan.selection_report.floor ? fmtTs(plan.selection_report.floor) : "none"}</Text>
          </div>
          <div>
            <Text size="xs" c="dimmed">
              Captures / unique URLs
            </Text>
            <Text fw={600}>
              {plan.cdx_stats.captures ?? "—"} / {plan.cdx_stats.unique_urls ?? "—"}
            </Text>
          </div>
        </SimpleGrid>
        {samples.length > 0 && (
          <Table verticalSpacing={2} fz="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Homepage sample</Table.Th>
                <Table.Th>Title</Table.Th>
                <Table.Th>Lang</Table.Th>
                <Table.Th>Verdict</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {samples.map((s) => (
                <Table.Tr key={s.timestamp}>
                  <Table.Td>
                    <Anchor href={`https://web.archive.org/web/${s.timestamp}/${plan.source_host}`} target="_blank" size="xs">
                      {fmtTs(s.timestamp)}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>
                    <Text size="xs" lineClamp={1}>
                      {s.title}
                    </Text>
                  </Table.Td>
                  <Table.Td>{s.lang}</Table.Td>
                  <Table.Td>{s.rejected.length ? <Text size="xs" c="red">{s.rejected.join("; ")}</Text> : <Badge color="teal" size="xs">ok</Badge>}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </Stack>
    </Card>
  );
}

function ScopeCard({ site, plan }: { site: SiteDetail; plan: WaybackPlan }) {
  const qc = useQueryClient();
  const [from, setFrom] = useState(plan.from_timestamp);
  const [include, setInclude] = useState(plan.include_patterns);
  const [exclude, setExclude] = useState(plan.exclude_patterns);
  const [subs, setSubs] = useState<string[]>(plan.subdomains);
  const [docs, setDocs] = useState(plan.include_documents);
  const [noJs, setNoJs] = useState(plan.strip_scripts);
  const [outbound, setOutbound] = useState<string>(plan.outbound_links);
  const candidates = [...new Set([...plan.subdomains, ...Object.keys(plan.discovered_subdomains)])].sort();
  const save = useMutation({
    mutationFn: () =>
      patch<WaybackPlan>(`/sites/${site.id}/wayback/`, {
        from_timestamp: from.replace(/\D/g, ""),
        include_patterns: include,
        exclude_patterns: exclude,
        include_documents: docs,
        strip_scripts: noJs,
        outbound_links: outbound,
        subdomains: subs,
      }),
    onSuccess: () => {
      notifyOk("Scope saved — run Restore to apply");
      qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
    },
  });
  return (
    <Card withBorder>
      <Text fw={600}>Scope</Text>
      <Text size="xs" c="dimmed" mb="sm">
        What to restore. Changes apply on the next Restore; already downloaded files are reused.
      </Text>
      <Stack gap="sm">
        <TextInput
          label="Ignore captures before"
          description="YYYY, YYYYMMDD or YYYYMMDDhhmmss (optional)"
          placeholder="2012"
          value={from}
          onChange={(e) => setFrom(e.currentTarget.value)}
          maw={260}
        />
        <Checkbox
          label="Remove all JavaScript"
          description="Scripts, event handlers and javascript: links are removed and the site is served with scripts forbidden. Safest for old sites: they rarely use JS for more than image rollovers, and old libraries carry known XSS."
          checked={noJs}
          onChange={(e) => setNoJs(e.currentTarget.checked)}
        />
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <Textarea
            label="Only URLs matching"
            description="One per line, any line may match. Empty = everything."
            placeholder={"/articles/\n/\\.html$/i"}
            autosize
            minRows={3}
            value={include}
            onChange={(e) => setInclude(e.currentTarget.value)}
          />
          <Textarea
            label="Skip URLs matching"
            description="One per line. Typical: tag/, /feed, ?replytocom, /wp-json"
            placeholder={"tag/\nfeed\n/\\?replytocom=/"}
            autosize
            minRows={3}
            value={exclude}
            onChange={(e) => setExclude(e.currentTarget.value)}
          />
        </SimpleGrid>
        <Text size="xs" c="dimmed">
          Plain text matches anywhere in the URL, case-insensitive. Text wrapped in slashes is a regular expression
          (add <Code>i</Code> after the closing slash to ignore case): <Code>/tag/</Code> is the regex “tag”, not the
          folder — for the folder write <Code>tag/</Code>. The homepage is always kept.
        </Text>
        <Select
          label="Links to other sites"
          description="Analytics, trackers, ads, embeds and third-party resources are always removed; this is about plain hyperlinks inherited from the old site. Add the ones you want back via editorial links."
          data={[
            { value: "remove", label: "Remove the links, keep the text (recommended)" },
            { value: "nofollow", label: "Keep them with rel=nofollow" },
            { value: "keep", label: "Keep them as they were" },
          ]}
          value={outbound}
          onChange={(v) => setOutbound(v ?? "remove")}
          maw={420}
        />
        <Checkbox
          label="Also download documents (PDF, Word, Excel…) linked from pages"
          description="Pages, styles, scripts, images and fonts are always restored. Video, audio, archives and executables never are; anything over the size limit is skipped."
          checked={docs}
          onChange={(e) => setDocs(e.currentTarget.checked)}
        />
        <div>
          <Text size="sm" fw={500}>
            Subdomains
          </Text>
          {candidates.length === 0 ? (
            <Text size="xs" c="dimmed">
              None found yet. After a restore, subdomains linked from the pages show up here.
            </Text>
          ) : (
            <Stack gap={4} mt={4}>
              {candidates.map((h) => (
                <Group key={h} gap="xs">
                  <Checkbox
                    label={h}
                    checked={subs.includes(h)}
                    onChange={(e) => setSubs(e.currentTarget.checked ? [...subs, h] : subs.filter((x) => x !== h))}
                  />
                  {plan.discovered_subdomains[h] !== undefined && (
                    <Text size="xs" c="dimmed">
                      linked {plan.discovered_subdomains[h]}×
                    </Text>
                  )}
                  {plan.subdomain_prefixes[h] && (
                    <Text size="xs" c="dimmed">
                      → /{plan.subdomain_prefixes[h]}
                    </Text>
                  )}
                </Group>
              ))}
            </Stack>
          )}
        </div>
        <Button variant="light" onClick={() => save.mutate()} loading={save.isPending} w="fit-content">
          Save scope
        </Button>
      </Stack>
    </Card>
  );
}

function CleanupSummary({ post }: { post?: WaybackPlan["quality_report"]["postprocess"] }) {
  if (!post) return null;
  const rows: [string, number | undefined][] = [
    ["Trackers & analytics removed", (post.trackers_removed ?? 0) + (post.tracking_attributes_removed ?? 0)],
    ["Tracking JS files neutralized", post.tracking_js_files_neutralized],
    ["Third-party resources removed", post.external_resources_removed],
    ["Embeds removed (iframes, Flash)", post.embeds_removed],
    ["Old owner verification tags removed", post.verification_meta_removed],
    ["Forms removed", post.forms_removed],
    ["Outbound links removed", post.outbound_links_removed],
    ["Outbound links set to nofollow", post.outbound_links_nofollowed],
    ["Library files served locally (CDN)", post.localized_cdn_files],
  ];
  const domains = Object.entries(post.outbound_domains ?? {});
  const leftovers = post.external_leftovers ?? [];
  const dead = post.dead_pages_removed ?? [];
  return (
    <Stack gap={6}>
      <Text size="sm" fw={600}>
        Third-party cleanup
      </Text>
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing={4}>
        {rows
          .filter(([, v]) => v)
          .map(([label, v]) => (
            <Group key={label} justify="space-between" pr="md">
              <Text size="xs">{label}</Text>
              <Text size="xs" fw={600}>
                {v}
              </Text>
            </Group>
          ))}
      </SimpleGrid>
      {dead.length > 0 && (
        <Tooltip label={<Text size="xs" style={{ whiteSpace: "pre-line" }}>{dead.slice(0, 30).join("\n")}{dead.length > 30 ? `\n… and ${dead.length - 30} more` : ""}</Text>} multiline w={420}>
          <Text size="xs">
            Pages that were not pages removed (not found, server errors, parking): <b>{dead.length}</b>, with the links to them
          </Text>
        </Tooltip>
      )}
      {leftovers.length === 0 ? (
        <Text size="xs" c="teal">
          Audit: the site loads nothing from other hosts.
        </Text>
      ) : (
        <Alert color="red" title={`Audit: ${leftovers.length} references to other hosts remain`}>
          <ScrollArea.Autosize mah={160}>
            <Code block>{leftovers.join("\n")}</Code>
          </ScrollArea.Autosize>
        </Alert>
      )}
      {domains.length > 0 && (
        <Text size="xs" c="dimmed">
          The old site linked to: {domains.slice(0, 15).map(([d, n]) => `${d} (${n})`).join(", ")}
          {domains.length > 15 ? ` and ${domains.length - 15} more` : ""}
        </Text>
      )}
    </Stack>
  );
}

function SecuritySummary({ security }: { security?: NonNullable<WaybackPlan["quality_report"]["summary"]>["security"] }) {
  if (!security) return null;
  const groups: [string, string[]][] = [
    ["Malicious code or redirects to other sites removed", security.malware_removed],
    ["Hidden SEO spam links removed", security.hidden_link_blocks_removed],
    ["Pages with spam topics (kept — check them)", security.spam_pages],
    ["Dumps, backups, configs and dotfiles removed", security.sensitive_files_removed],
    ["Old libraries with known problems (consider “Remove all JavaScript” in Scope)", security.outdated_libraries ?? []],
  ];
  const found = groups.filter(([, items]) => items.length);
  const removed = found.length - (security.outdated_libraries?.length ? 1 : 0);
  return (
    <Alert
      color={found.length ? "orange" : "teal"}
      variant="light"
      icon={found.length ? <IconAlertTriangle size={18} /> : <IconCheck size={18} />}
      title={
        removed ? "Security: removed from the old site — check the preview" : found.length ? "Security: old libraries in use" : "Security: nothing malicious found"
      }
    >
      {found.map(([label, items]) => (
        <div key={label}>
          <Text size="sm" fw={500}>
            {label}: {items.length}
          </Text>
          <List size="xs" mb={4}>
            {items.slice(0, 10).map((item) => (
              <List.Item key={item} style={{ wordBreak: "break-all" }}>
                {item}
              </List.Item>
            ))}
            {items.length > 10 && <List.Item>… and {items.length - 10} more</List.Item>}
          </List>
        </div>
      ))}
      <Text size="xs" c="dimmed">
        {security.scripts_removed ? `JavaScript removed: ${security.scripts_removed} scripts, handlers and files. ` : ""}
        ClamAV: {security.clamav}. Published sites may load only their own files (Content-Security-Policy), so a missed script cannot pull in code or send data anywhere.
      </Text>
    </Alert>
  );
}

function RestoreCard({ site, plan }: { site: SiteDetail; plan: WaybackPlan }) {
  const qc = useQueryClient();
  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
    qc.invalidateQueries({ queryKey: ["site-jobs", String(site.id)] });
  };
  const restore = useMutation({
    mutationFn: () => post<Job>(`/sites/${site.id}/wayback/restore/`),
    onSuccess: (j) => (notifyOk(`Restore job #${j.id}: ${j.status}`), invalidate()),
  });
  const [confirmReset, setConfirmReset] = useState(false);
  const [resetSettings, setResetSettings] = useState(false);
  const [reanalyze, setReanalyze] = useState(true);
  const reset = useMutation({
    mutationFn: () => post<{ job: number | null }>(`/sites/${site.id}/wayback/reset/`, { settings: resetSettings, analyze: reanalyze }),
    onSuccess: (r) => {
      setConfirmReset(false);
      notifyOk(`Archive copy deleted${resetSettings ? ", date and scope back to automatic" : ""}${r.job ? ` — analysis job #${r.job} started` : ""}`);
      invalidate();
    },
  });
  const approve = useMutation({
    mutationFn: () => post<WaybackPlan>(`/sites/${site.id}/wayback/approve_quality/`),
    onSuccess: () => (notifyOk("Quality approved — retry the quality step or launch the site"), invalidate()),
  });
  const q = plan.quality_report.summary;
  const files = plan.files_summary;
  return (
    <Card withBorder>
      <Group justify="space-between">
        <Text fw={600}>2. Restore & quality</Text>
        <StatusBadge value={plan.review_status} />
      </Group>
      <Text size="xs" c="dimmed" mb="sm">
        Downloads the snapshot, strips archive leftovers, trackers, forms and dead scripts, fixes links, scores the result.
      </Text>
      <Group mb="sm">
        <Button onClick={() => restore.mutate()} loading={restore.isPending}>
          Restore
        </Button>
        {Object.keys(files).length > 0 && (
          <Text size="sm" c="dimmed">
            files: {Object.entries(files).map(([k, v]) => `${v} ${k}`).join(", ")}
          </Text>
        )}
        <Button variant="light" color="red" size="xs" ml="auto" leftSection={<IconRefresh size={14} />} onClick={() => setConfirmReset(true)}>
          Start over archive
        </Button>
      </Group>
      <Modal opened={confirmReset} onClose={() => setConfirmReset(false)} title="Delete this archive copy and start over?">
        <Stack gap="sm">
          <Text size="sm">
            Removes the cached archive listing, all downloaded files, the processed site and the reports for this domain.
            The next Restore fetches everything from archive.org again. A live site keeps serving its current release
            until you launch again.
          </Text>
          <Checkbox
            checked={resetSettings}
            onChange={(e) => setResetSettings(e.currentTarget.checked)}
            label="Also reset snapshot date and scope"
            description="Back to automatic: date picked by the analysis, no URL filters, no 'ignore before', subdomains, documents and JavaScript at their defaults."
          />
          <Checkbox
            checked={reanalyze}
            onChange={(e) => setReanalyze(e.currentTarget.checked)}
            label="Analyze the archive again right away"
            description="Lists the archive and picks the snapshot (no downloads), so you can check the date before Restore."
          />
        </Stack>
        <Group justify="end" mt="md">
          <Button variant="default" onClick={() => setConfirmReset(false)}>
            Cancel
          </Button>
          <Button color="red" onClick={() => reset.mutate()} loading={reset.isPending}>
            Start over
          </Button>
        </Group>
      </Modal>
      {q && (
        <Stack gap="xs">
          <SimpleGrid cols={{ base: 2, sm: 4 }}>
            <div>
              <Text size="xs" c="dimmed">
                Pages
              </Text>
              <Text fw={600}>
                {q.pages_restored}/{q.pages_total}
              </Text>
            </div>
            <div>
              <Text size="xs" c="dimmed">
                Resources restored
              </Text>
              <Text fw={600} c={q.assets_missing > 0 ? "orange" : undefined}>
                {q.assets_restored ?? q.assets_total - q.assets_missing}/{q.assets_total}
              </Text>
              {q.assets_missing > 0 && (
                <Text size="xs" c="dimmed">
                  {q.assets_missing} missing
                  {q.assets_not_archived ? `, ${q.assets_not_archived} not in the archive` : ""}
                </Text>
              )}
            </div>
            <div>
              <Text size="xs" c="dimmed">
                Broken links
              </Text>
              <Text fw={600}>{q.broken_links_pct}%</Text>
            </div>
            <div>
              <Text size="xs" c="dimmed">
                Score
              </Text>
              <Text fw={600} c={q.score >= q.threshold ? "teal" : "red"}>
                {q.score} / {q.threshold}
              </Text>
            </div>
          </SimpleGrid>
          <CleanupSummary post={plan.quality_report.postprocess} />
          <SecuritySummary security={q.security} />
          {q.review_reasons.length > 0 && (
            <Alert color="orange" icon={<IconAlertTriangle size={18} />} title="Needs manual review">
              <List size="sm">
                {q.review_reasons.map((r) => (
                  <List.Item key={r}>{r}</List.Item>
                ))}
              </List>
              <Button size="xs" mt="sm" variant="light" onClick={() => approve.mutate()} loading={approve.isPending} disabled={plan.review_status === "approved"}>
                Approve after reviewing the preview
              </Button>
            </Alert>
          )}
        </Stack>
      )}
    </Card>
  );
}

const PHASE_ORDER = ["cdx_index", "select_snapshot", "plan_files", "download", "postprocess", "quality"];

function ProgressPanel({ plan, running }: { plan: WaybackPlan; running: boolean }) {
  const p = plan.progress ?? {};
  if (!p.phase || (p.phase === "done" && !running)) return null;
  const step = PHASE_ORDER.indexOf(p.phase) + 1;
  const isDownload = p.phase === "download" && p.files_total;
  const pct = isDownload ? (100 * (p.files_done ?? 0)) / Math.max(1, p.files_total ?? 1) : (100 * step) / PHASE_ORDER.length;
  const stale = p.updated_at ? Date.now() - new Date(p.updated_at).getTime() > 3 * 60_000 : false;
  if (!running && p.phase !== "done")
    return (
      <Alert color="red" icon={<IconAlertTriangle size={18} />} title={`Restore stopped at step ${step} of ${PHASE_ORDER.length}: ${p.label ?? p.phase}`}>
        {p.error && (
          <Text size="sm" mb={6} style={{ wordBreak: "break-word" }}>
            {p.error}
          </Text>
        )}
        <Text size="sm">
          {isDownload ? `${p.files_done} / ${p.files_total} files done. ` : ""}
          Press Restore to continue: downloaded files are kept.{" "}
          {p.job && (
            <Anchor component={Link} to={`/jobs/${p.job}`} size="sm">
              Job #{p.job}
            </Anchor>
          )}
        </Text>
      </Alert>
    );
  return (
    <Card withBorder>
      <Group justify="space-between" mb={6}>
        <Group gap="xs">
          <Text fw={600}>{p.label ?? p.phase}</Text>
          {step > 0 && (
            <Text size="xs" c="dimmed">
              step {step} of {PHASE_ORDER.length}
            </Text>
          )}
          {p.job && (
            <Anchor component={Link} to={`/jobs/${p.job}`} size="xs">
              job #{p.job}
            </Anchor>
          )}
        </Group>
        <Badge variant="dot" color={stale ? "orange" : "teal"}>
          {stale ? "no update for 3+ min" : "running"}
        </Badge>
      </Group>
      <Progress value={pct} animated={running && !stale} size="lg" />
      <Group justify="space-between" mt={6}>
        <Text size="sm">
          {isDownload
            ? `${p.files_done} / ${p.files_total} files`
            : p.phase === "cdx_index" && p.captures
              ? `${p.captures.toLocaleString()} captures listed`
              : ""}
        </Text>
        <Text size="sm" c="dimmed">
          {isDownload && p.rate_per_min ? `${Math.round(p.rate_per_min)} files/min` : ""}
          {isDownload && p.eta_min != null ? ` · ~${Math.max(1, Math.round(p.eta_min))} min left` : ""}
        </Text>
      </Group>
      {isDownload && p.by_status && (
        <Group gap={6} mt={6}>
          {Object.entries(p.by_status).map(([k, v]) => (
            <StatusBadge key={k} value={k} label={`${v} ${k}`} />
          ))}
        </Group>
      )}
    </Card>
  );
}

function WaybackTab({ site, running }: { site: SiteDetail; running: boolean }) {
  const plan = site.wayback_plan;
  if (!plan) return <Loading />;
  return (
    <Stack>
    <ProgressPanel plan={plan} running={running} />
    <Grid>
      <Grid.Col span={{ base: 12, lg: 6 }}>
        <Stack>
          <SnapshotCard site={site} plan={plan} />
          <ScopeCard key={plan.updated_at} site={site} plan={plan} />
        </Stack>
      </Grid.Col>
      <Grid.Col span={{ base: 12, lg: 6 }}>
        <Stack>
          <RestoreCard site={site} plan={plan} />
        </Stack>
      </Grid.Col>
    </Grid>
    </Stack>
  );
}

function PreviewTab({ site }: { site: SiteDetail }) {
  const hasRestore = Boolean(site.wayback_plan?.output_dir);
  const [source, setSource] = useState(hasRestore ? "wayback" : "build");
  const [nonce, setNonce] = useState(0);
  const urlFor = (s: string) => (s === "wayback" ? site.preview_urls.wayback : site.preview_urls.build);
  // The site is polled while a job runs and every response carries a freshly signed URL: keep the one the
  // iframe loaded until the operator switches the source or presses Reload, or the preview reloads every 3 s.
  const [src, setSrc] = useState(() => urlFor(source));
  return (
    <Stack>
      <Group justify="space-between">
        <SegmentedControl
          value={source}
          onChange={(value) => (setSource(value), setSrc(urlFor(value)))}
          data={[
            { value: "wayback", label: "Restored archive", disabled: !hasRestore },
            { value: "build", label: "Latest build" },
          ]}
        />
        <Group>
          <Button variant="subtle" size="xs" onClick={() => (setSrc(urlFor(source)), setNonce(nonce + 1))}>
            Reload
          </Button>
          <Button component="a" href={src} target="_blank" variant="subtle" size="xs" rightSection={<IconExternalLink size={14} />}>
            Open in new tab
          </Button>
        </Group>
      </Group>
      <Text size="xs" c="dimmed">
        Sandboxed: scripts from the page run in an isolated origin and cannot access your session.
      </Text>
      <iframe
        key={`${source}-${nonce}`}
        title="Site preview"
        src={src}
        sandbox="allow-scripts allow-popups"
        style={{ width: "100%", height: "75vh", border: "1px solid var(--mantine-color-default-border)", borderRadius: 8, background: "white" }}
      />
    </Stack>
  );
}

export default function SiteDetailPage() {
  const { id = "" } = useParams();
  const jobs = useSiteJobs(id);
  const busy = Boolean(jobs.data?.some((j) => ACTIVE.includes(j.status)));
  const site = useSite(id, busy);
  const qc = useQueryClient();
  const [tab, setTab] = useState<string | null>(() => new URLSearchParams(location.search).get("tab"));

  // Refresh the site while one of its jobs is running.
  useEffect(() => {
    if (!busy) qc.invalidateQueries({ queryKey: ["site", id] });
  }, [busy, id, qc]);

  if (site.isLoading || !site.data) return <Loading />;
  const s = site.data;
  const defaultTab = "overview";
  return (
    <Stack>
      <Group justify="space-between">
        <div>
          <Group gap="xs">
            <Title order={2}>{s.domain_name}</Title>
            <StatusBadge value={s.status} />
            {busy && <Badge variant="dot">job running</Badge>}
          </Group>
          <Text c="dimmed" size="sm" mb={6}>
            {s.brand_name ?? (s.kind === "wayback" ? "Archive migration" : "Set up in the AI Generator")}
          </Text>
          <Box mb={6}>
            <TagEditor domainId={s.domain} tags={s.tags} />
          </Box>
          <LaunchPath path={s.overview.launch_path} />
        </div>
        <Group gap="sm">
          {s.has_content && (
            <>
              <Button component={Link} to={`/sites/${s.id}/content`} variant="light" leftSection={<IconEdit size={16} />}>
                Content
              </Button>
              {s.has_ai && (
                <Tooltip label="Pages on a canvas: blocks, styles per screen size, drafts and history" withArrow>
                  <Button component={Link} to={`/sites/${s.id}/visual`} variant="light" color="indigo" leftSection={<IconLayoutBoard size={16} />}>
                    Visual Editor
                  </Button>
                </Tooltip>
              )}
              <Tooltip label="Change a page by asking in words: Claude proposes, you review and apply" withArrow>
                <Button component={Link} to={`/sites/${s.id}/content?ai=1`} variant="light" color="violet" leftSection={<IconSparkles size={16} />}>
                  AI Editor
                </Button>
              </Tooltip>
            </>
          )}
          <Anchor href={`https://${s.domain_name}`} target="_blank" size="sm">
            https://{s.domain_name}
          </Anchor>
        </Group>
      </Group>
      <Tabs value={tab ?? defaultTab} onChange={setTab} keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="overview">Overview</Tabs.Tab>
          {legacyBrand(s) && <Tabs.Tab value="brand">Brand profile</Tabs.Tab>}
          {s.kind === "wayback" && <Tabs.Tab value="wayback">Wayback</Tabs.Tab>}
          {s.kind === "migrated" && <Tabs.Tab value="migration">Migration</Tabs.Tab>}
          {s.kind === "generated" && <Tabs.Tab value="ai">AI Generator</Tabs.Tab>}
          <Tabs.Tab value="preview">Preview</Tabs.Tab>
          <Tabs.Tab value="traffic">Traffic</Tabs.Tab>
          <Tabs.Tab value="redirects">Redirects</Tabs.Tab>
          <Tabs.Tab value="interlinking">Internal links</Tabs.Tab>
          <Tabs.Tab value="jobs">Jobs</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="overview" pt="md">
          <Overview site={s} onOpen={setTab} />
        </Tabs.Panel>
        <Tabs.Panel value="brand" pt="md">
          <BrandTab site={s} />
        </Tabs.Panel>
        <Tabs.Panel value="wayback" pt="md">
          <WaybackTab site={s} running={busy} />
        </Tabs.Panel>
        <Tabs.Panel value="ai" pt="md">
          <AiGeneratorTab siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="migration" pt="md">
          <MigrationTab siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="traffic" pt="md">
          <SiteTraffic siteId={s.id} domain={s.domain_name} />
        </Tabs.Panel>
        <Tabs.Panel value="redirects" pt="md">
          <SiteRedirects siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="interlinking" pt="md">
          <SiteInterlinking siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="preview" pt="md">
          <PreviewTab site={s} />
        </Tabs.Panel>
        <Tabs.Panel value="jobs" pt="md">
          {jobs.data ? <JobsTable jobs={jobs.data} /> : <Loading />}
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
