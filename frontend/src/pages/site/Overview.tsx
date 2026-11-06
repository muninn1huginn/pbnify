/** A site's Overview tab: how far its launch got, its infrastructure, releases, content, deletion. */
import { Alert, Anchor, Badge, Button, Card, Checkbox, Code, Group, Modal, Stack, Table, Text, TextInput, Tooltip } from "@mantine/core";
import { IconCheck, IconChevronRight, IconCircleDashed, IconX } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, post, type Job, type SiteDetail, type SiteOverview } from "../../api";
import { StatusBadge, fmtDate, fmtTs, labelOf, useMe, useMeta } from "../../components/common";
import CrawlerCard from "../../components/CrawlerCard";
import { notifyOk } from "../../components/notify";
import { HreflangCard } from "./Hreflang";
import { DnsCard, DomainCard, HttpsCard, PlacementCard, ServerCard } from "./infra";
import { Rows, fmtBytes } from "./shared";

const STAGE_ICON = { done: IconCheck, failed: IconX, pending: IconCircleDashed };
const STAGE_COLOR = { done: "teal", failed: "red", pending: "gray" };

export function LaunchPath({ path }: { path: SiteOverview["launch_path"] }) {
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
export const legacyBrand = (site: SiteDetail) => site.kind === "generated" && !site.has_ai && !!site.brand;

function ContentCard({ site, onOpen }: { site: SiteDetail; onOpen: (tab: string) => void }) {
  const plan = site.wayback_plan;
  const q = plan?.quality_report.summary;
  return (
    <Card withBorder>
      <Text fw={600} mb="xs">
        Content
      </Text>
      {site.kind === "hreflang" ? (
        <Rows
          rows={[
            ["Pages", <>those of {site.hreflang.main?.domain}, on this domain's addresses</>],
            ["", <Text size="sm" c="dimmed">Edit the main site: every deploy of it redeploys this copy.</Text>],
          ]}
        />
      ) : site.kind === "wayback" ? (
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

export function Overview({ site, onOpen }: { site: SiteDetail; onOpen: (tab: string) => void }) {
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
  const copy = site.kind === "hreflang"; // its look and releases follow its main site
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
            {!copy && (
              <>
                <Tooltip label="Other markup, paths, colours, robots.txt, sitemap and headers from the next build" withArrow>
                  <Button size="xs" variant="subtle" onClick={() => newLook.mutate()} loading={newLook.isPending}>
                    New look
                  </Button>
                </Tooltip>
                <Button size="xs" variant="subtle" color="orange" onClick={() => rollback.mutate()} disabled={!site.previous_release} loading={rollback.isPending}>
                  Roll back
                </Button>
              </>
            )}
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
      <HreflangCard site={site} />
      <ReleasesCard siteId={site.id} releases={site.overview.releases} />
      <CrawlerCard siteId={site.id} isAdmin={isAdmin} />
      <DeleteSite site={site} />
    </Stack>
  );
}
