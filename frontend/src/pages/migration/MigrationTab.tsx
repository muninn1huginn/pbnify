/** A migrated site's Migration tab: start (with the declaration), the import's progress, what will not move,
 * the pages to take, the build's report and preview, the admin's approval. */
import { Alert, Anchor, Badge, Button, Card, Checkbox, Code, CopyButton, Group, Modal, SegmentedControl, SimpleGrid, Stack, Table, Text, TextInput } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, patch, post, qs, type Migration, type MigrationPageRow } from "../../api";
import { Loading, Pager, fmtDate, useMe } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { Rules } from "./Rules";
import { RewriteModal } from "./Rewrite";
import { Translation } from "./Translation";

const STATUS: Record<Migration["status"], { color: string; label: string }> = {
  draft: { color: "gray", label: "Scanned: pick the pages" },
  analyzing: { color: "blue", label: "Reading the site…" },
  importing: { color: "blue", label: "Importing…" },
  built: { color: "yellow", label: "Ready for review" },
  approved: { color: "teal", label: "Approved" },
  failed: { color: "red", label: "Failed" },
};
const RUNNING = ["pending", "running", "waiting"];

function Start({ siteId, attestation, renderer, onDone }: { siteId: number; attestation: string; renderer: boolean; onDone: () => void }) {
  const [url, setUrl] = useState("");
  const [mode, setMode] = useState("full");
  const [attested, setAttested] = useState(false);
  const [renderJs, setRenderJs] = useState(false);
  const [noJs, setNoJs] = useState(false);
  const start = useMutation({
    mutationFn: () => post(`/sites/${siteId}/migration/start/`, { source_url: url.trim(), mode, attested, render_js: renderJs, strip_scripts: noJs }),
    onSuccess: () => (notifyOk("Migration started"), onDone()),
    onError: notifyError,
  });
  return (
    <Card withBorder maw={640}>
      <Stack gap="sm">
        <Text fw={600}>Migrate a website</Text>
        <TextInput label="Source website" placeholder="https://old-site.com/" value={url} onChange={(e) => setUrl(e.currentTarget.value)} />
        <SegmentedControl
          value={mode}
          onChange={setMode}
          data={[
            { value: "full", label: "Full website" },
            { value: "selected", label: "Selected pages" },
          ]}
        />
        {renderer && (
          <Checkbox
            checked={renderJs}
            onChange={(e) => setRenderJs(e.currentTarget.checked)}
            label="Render pages written by JavaScript (isolated browser)"
            description="Opened in an isolated browser; the copy keeps what the scripts drew but not the scripts, so menus and widgets they run stay static."
          />
        )}
        <Checkbox checked={noJs} onChange={(e) => setNoJs(e.currentTarget.checked)} label="Remove all JavaScript" description="Trackers and other sites' scripts are always removed. This also removes the site's own scripts (menus, sliders), and the site is served with scripts forbidden." />
        <Checkbox checked={attested} onChange={(e) => setAttested(e.currentTarget.checked)} label={attestation} />
        <Text size="xs" c="dimmed">
          A declaration, kept in the audit log with your name and the time. The copy is made politely (a few requests a second, a page and size limit) and never gets past a
          sign-in, a CAPTCHA or a block.
        </Text>
        <Group justify="end">
          <Button onClick={() => start.mutate()} disabled={!attested || !/^https?:\/\/\S+\.\S+/.test(url.trim())} loading={start.isPending}>
            Start
          </Button>
        </Group>
      </Stack>
    </Card>
  );
}

function Pages({ siteId, editable }: { siteId: number; editable: boolean }) {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [dq] = useDebouncedValue(q, 300);
  const [page, setPage] = useState(1);
  const params = { q: dq, page };
  const rows = useQuery({
    queryKey: ["migration", siteId, "pages", params],
    queryFn: () => api<{ count: number; results: MigrationPageRow[] }>(`/sites/${siteId}/migration/pages/${qs(params)}`),
    placeholderData: keepPreviousData,
  });
  const select = useMutation({
    mutationFn: (body: { ids?: number[]; all?: boolean; selected: boolean }) => post(`/sites/${siteId}/migration/select/`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["migration", siteId] }),
    onError: notifyError,
  });
  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs">
        <Text fw={600}>Pages</Text>
        <Group gap="xs">
          <TextInput size="xs" placeholder="Search a page" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={220} />
          {editable && (
            <>
              <Button size="xs" variant="subtle" onClick={() => select.mutate({ all: true, selected: true })}>
                Take all
              </Button>
              <Button size="xs" variant="subtle" color="gray" onClick={() => select.mutate({ all: true, selected: false })}>
                Take none
              </Button>
            </>
          )}
        </Group>
      </Group>
      <Table.ScrollContainer minWidth={600}>
        <Table verticalSpacing={4} fz="sm">
          <Table.Tbody>
            {(rows.data?.results ?? []).map((p) => (
              <Table.Tr key={p.id}>
                <Table.Td w={36}>
                  <Checkbox
                    checked={p.selected}
                    disabled={!editable || p.status !== "saved"}
                    onChange={(e) => select.mutate({ ids: [p.id], selected: e.currentTarget.checked })}
                    aria-label={`Take ${p.url}`}
                  />
                </Table.Td>
                <Table.Td style={{ wordBreak: "break-all" }}>{p.url}</Table.Td>
                <Table.Td>
                  {p.status === "failed" ? (
                    <Badge size="xs" color="red" variant="light" title={p.error}>
                      {p.http_status ?? "failed"}
                    </Badge>
                  ) : (
                    <Badge size="xs" color={p.status === "saved" ? "teal" : "gray"} variant="light">
                      {p.status}
                    </Badge>
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {rows.data && <Pager count={rows.data.count} page={page} onChange={setPage} size={100} />}
    </Card>
  );
}

/** Where each page of the old site is in the build: the owner sets these redirects on the old domain (the platform
 * does not control it); pages that moved get their 301 on the new domain when the build is approved. */
function UrlMap({ rows, onClose }: { rows: NonNullable<Migration["report"]["url_map"]>; onClose: () => void }) {
  const csv = ["old,new", ...rows.map((r) => `${r.from},${r.to}`)].join("\n");
  return (
    <Modal opened onClose={onClose} title="Old → new addresses" size="70rem">
      <Stack>
        <Text size="sm">
          For redirects on the old domain: the platform does not control it, so its owner sets them (301, each old address to its new one). Pages that moved on the new domain get
          their 301 there when the build is approved.
        </Text>
        <Group>
          <CopyButton value={csv}>
            {({ copied, copy }) => (
              <Button size="xs" variant="light" onClick={copy}>
                {copied ? "Copied" : "Copy as CSV"}
              </Button>
            )}
          </CopyButton>
        </Group>
        <Table>
          <Table.Tbody>
            {rows.map((r) => (
              <Table.Tr key={r.from}>
                <Table.Td>
                  <Text size="sm">{r.from}</Text>
                </Table.Td>
                <Table.Td>
                  <Text size="sm">
                    {r.to} {r.moved && <Badge size="xs">moved</Badge>}
                  </Text>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Stack>
    </Modal>
  );
}

export function MigrationTab({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const isAdmin = useMe().data?.role === "admin";
  const [incomplete, setIncomplete] = useState(false);
  const [rewrite, setRewrite] = useState(false);
  const [urlMap, setUrlMap] = useState(false);
  const q = useQuery({
    queryKey: ["migration", siteId],
    queryFn: () => api<{ migration: Migration | null; attestation: string; renderer: boolean }>(`/sites/${siteId}/migration/`),
    refetchInterval: (query) => (RUNNING.includes(query.state.data?.migration?.task?.status ?? "") ? 3000 : false),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["migration", siteId] });
  const runImport = useMutation({ mutationFn: () => post(`/sites/${siteId}/migration/import/`), onSuccess: () => (notifyOk("Importing"), refresh()), onError: notifyError });
  const noScripts = useMutation({
    mutationFn: (on: boolean) => patch<Migration>(`/sites/${siteId}/migration/settings/`, { strip_scripts: on }),
    onSuccess: () => (notifyOk("Saved: Build again to apply"), refresh()),
    onError: notifyError,
  });
  const approve = useMutation({
    mutationFn: () => post<Migration>(`/sites/${siteId}/migration/approve/`, { accept_incomplete: incomplete }),
    onSuccess: () => (notifyOk("Approved: Launch (or Redeploy) the site to put this build live"), refresh(), qc.invalidateQueries({ queryKey: ["site"] })),
    onError: notifyError,
  });
  if (!q.data) return <Loading />;
  const m = q.data.migration;
  if (!m) return <Start siteId={siteId} attestation={q.data.attestation} renderer={q.data.renderer} onDone={refresh} />;
  const running = RUNNING.includes(m.task?.status ?? "");
  const st = STATUS[m.status];
  const failedPages = m.report.pages_failed?.length ?? m.pages.failed;
  const failedFiles = m.report.assets_failed?.length ?? m.assets.failed;
  return (
    <Stack>
      <Group justify="space-between">
        <div>
          <Group gap="xs">
            <Badge color={st.color} variant="light">
              {st.label}
            </Badge>
            <Text size="sm">
              from{" "}
              <Anchor href={m.source_url} target="_blank" rel="noreferrer" size="sm">
                {m.source_host}
              </Anchor>
            </Text>
          </Group>
          <Text size="xs" c="dimmed">
            Declared by {m.attested_by ?? "—"} {m.attested_at ? fmtDate(m.attested_at) : ""}
            {m.task && (
              <>
                {" · "}
                <Anchor component={Link} to={`/jobs/${m.task.id}`} size="xs">
                  job #{m.task.id} {m.task.status}
                </Anchor>
              </>
            )}
          </Text>
        </div>
        <Group gap="xs">
          {m.pages.saved > 0 && (
            <Button variant="subtle" onClick={() => setRewrite(true)}>
              AI Rewrite
            </Button>
          )}
          {!!m.report.url_map?.length && (
            <Button variant="subtle" onClick={() => setUrlMap(true)}>
              Old → new addresses
            </Button>
          )}
          {m.preview && (
            <Button component="a" href={m.preview} target="_blank" variant="light">
              Preview
            </Button>
          )}
          <Button variant="default" onClick={() => runImport.mutate()} loading={runImport.isPending} disabled={running}>
            {m.artifact_hash ? "Build again" : "Import"}
          </Button>
        </Group>
      </Group>
      <Checkbox
        checked={m.strip_scripts}
        disabled={running || noScripts.isPending}
        onChange={(e) => noScripts.mutate(e.currentTarget.checked)}
        label="Remove all JavaScript"
        description="Trackers and other sites' scripts are always removed. This also removes the site's own scripts and serves the site with scripts forbidden. Applies on the next build."
      />
      {m.error && (
        <Alert color="red" variant="light">
          {m.error}
        </Alert>
      )}
      {(m.analysis.will_not_move?.length ?? 0) > 0 && (
        <Alert color="yellow" variant="light" title="What will not move">
          {m.analysis.will_not_move!.join(", ")}: a static copy shows them, but they do nothing on the new domain.
        </Alert>
      )}
      {m.analysis.render ? (
        <Alert color="blue" variant="light" title="Rendered in an isolated browser">
          {m.analysis.render.rendered} page(s) rendered
          {m.analysis.render.render_failed > 0 && `, ${m.analysis.render.render_failed} kept as fetched (see their errors)`}; {m.analysis.render.scripts_removed} script(s) removed: the
          copy is static.
          {m.analysis.render.blocked.length > 0 && ` ${m.analysis.render.blocked.length} request(s) the pages made were blocked (not public addresses, or too many).`}
        </Alert>
      ) : (
        m.analysis.js_rendered &&
        !m.render_js && (
          <Alert color="orange" variant="light">
            The home page is written by JavaScript: its copy may come thin.{" "}
            {m.renderer_available
              ? "Start the migration again with “Render pages written by JavaScript” on."
              : "Rendering in an isolated browser is not set up on this platform."}
          </Alert>
        )
      )}
      <SimpleGrid cols={{ base: 2, sm: 4 }} spacing="sm">
        <Card withBorder padding="sm">
          <Text size="xs" c="dimmed">
            Pages
          </Text>
          <Text fw={600}>
            {m.pages.selected} taken / {m.pages.saved} saved
          </Text>
          {m.pages.failed > 0 && (
            <Text size="xs" c="red">
              {m.pages.failed} failed
            </Text>
          )}
        </Card>
        <Card withBorder padding="sm">
          <Text size="xs" c="dimmed">
            Files
          </Text>
          <Text fw={600}>{m.assets.saved}</Text>
          {m.assets.failed > 0 && (
            <Text size="xs" c="red">
              {m.assets.failed} failed
            </Text>
          )}
        </Card>
        <Card withBorder padding="sm">
          <Text size="xs" c="dimmed">
            Downloaded
          </Text>
          <Text fw={600}>{(m.bytes_downloaded / 1048576).toFixed(1)} MB</Text>
        </Card>
        <Card withBorder padding="sm">
          <Text size="xs" c="dimmed">
            Build
          </Text>
          <Text fw={600}>{m.artifact_hash ? <Code>{m.artifact_hash.slice(0, 12)}</Code> : "—"}</Text>
          {m.approved_hash && (
            <Text size="xs" c={m.approved_hash === m.artifact_hash ? "teal" : "orange"}>
              {m.approved_hash === m.artifact_hash ? `approved by ${m.approved_by}` : `approved: ${m.approved_hash.slice(0, 12)} (an older build)`}
            </Text>
          )}
        </Card>
      </SimpleGrid>
      {m.status === "built" && (
        <Card withBorder>
          <Stack gap="xs">
            <Text fw={600}>Review and approve</Text>
            <Text size="sm">
              Open the preview: it is this build exactly, and the deploy copies only the approved one.
              {failedPages + failedFiles > 0 && ` ${failedPages} page(s) and ${failedFiles} file(s) could not be copied.`}
            </Text>
            {isAdmin ? (
              <Group>
                {failedPages + failedFiles > 0 && <Checkbox checked={incomplete} onChange={(e) => setIncomplete(e.currentTarget.checked)} label="Approve as incomplete" />}
                <Button onClick={() => approve.mutate()} loading={approve.isPending} disabled={failedPages + failedFiles > 0 && !incomplete}>
                  Approve this build
                </Button>
              </Group>
            ) : (
              <Text size="sm" c="dimmed">
                An admin approves it.
              </Text>
            )}
          </Stack>
        </Card>
      )}
      {rewrite && <RewriteModal m={m} onClose={() => setRewrite(false)} />}
      {urlMap && <UrlMap rows={m.report.url_map ?? []} onClose={() => setUrlMap(false)} />}
      {m.pages.saved > 0 && <Translation key={`${m.translate}:${m.target_langs.join()}`} m={m} running={running} />}
      {m.pages.saved > 0 && <Rules m={m} />}
      <Pages siteId={siteId} editable={!running} />
    </Stack>
  );
}
