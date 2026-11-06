/** A restored site's Wayback tab: the snapshot, what to restore, the restore and its report. */
import { Alert, Anchor, Badge, Button, Card, Checkbox, Code, Grid, Group, List, Modal, Progress, ScrollArea, SegmentedControl, Select, SimpleGrid, Stack, Table, Text, Textarea, TextInput, Tooltip } from "@mantine/core";
import { IconAlertTriangle, IconArchive, IconCheck, IconExternalLink, IconRefresh } from "@tabler/icons-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { patch, post, type Job, type SiteDetail, type WaybackPlan } from "../../api";
import { Loading, StatusBadge, fmtTs } from "../../components/common";
import { notifyOk } from "../../components/notify";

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

/** The host in the Web Archive itself, a click away: the chosen snapshot as the archive shows it, every capture on
 * its calendar, and the list of the URLs it holds. */
function ArchiveLinks({ plan }: { plan: WaybackPlan }) {
  const host = plan.source_host;
  const link = (href: string, label: string) => (
    <Button component="a" href={href} target="_blank" rel="noopener noreferrer" size="xs" variant="light" rightSection={<IconExternalLink size={14} />}>
      {label}
    </Button>
  );
  return (
    <Card withBorder py="xs">
      <Group justify="space-between" gap="xs">
        <Group gap="xs">
          <IconArchive size={18} />
          <Text size="sm">
            Web Archive: <Code>{host}</Code>
          </Text>
        </Group>
        <Group gap="xs">
          {plan.target_timestamp && link(`https://web.archive.org/web/${plan.target_timestamp}/http://${host}/`, `Chosen snapshot · ${fmtTs(plan.target_timestamp)}`)}
          {link(`https://web.archive.org/web/*/${host}`, "All captures")}
          {link(`https://web.archive.org/web/*/${host}/*`, "Archived URLs")}
        </Group>
      </Group>
    </Card>
  );
}

export function WaybackTab({ site, running }: { site: SiteDetail; running: boolean }) {
  const plan = site.wayback_plan;
  if (!plan) return <Loading />;
  return (
    <Stack>
    <ArchiveLinks plan={plan} />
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
