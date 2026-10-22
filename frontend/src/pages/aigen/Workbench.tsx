import {
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Checkbox,
  Group,
  JsonInput,
  List,
  NumberInput,
  Progress,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { useMutation } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { post, put, type AiBlueprint, type AiPage, type AiRelease, type AiRunDetail } from "../../api";
import { fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { PageDrawer } from "./PageDrawer";
import { PageBadge, RUN_ACTIVE, RunBadge, money, useAiInvalidate } from "./shared";

type DeployJob = { job: number; job_type: string; status: string; error: string };

export function Workbench({ run, canApprove }: { run: AiRunDetail; canApprove: boolean }) {
  const invalidate = useAiInvalidate();
  const [openPage, setOpenPage] = useState<{ id: number; tab?: string } | null>(null);
  const [deployJob, setDeployJob] = useState<DeployJob | null>(null);
  const act = useMutation({
    mutationFn: ({ action, body }: { action: string; body?: unknown }) => post<AiRunDetail & DeployJob>(`/ai-generator/runs/${run.id}/${action}/`, body ?? {}),
    onSuccess: (d, { action }) => {
      if (action === "deploy") {
        setDeployJob(d);
        if (d.status === "failed") notifyError(new Error(`Deploy job #${d.job} failed: ${d.error}`));
        else notifyOk(`Deploy job #${d.job}: ${d.status}`);
        invalidate();
        return;
      }
      notifyOk({ pause: "Pausing after the current call", resume: "Resumed", cancel: "Cancelled", continue: "Writing the pages", "build-preview": "Preview built", deploy: "Deploy started", "approve-pages": "Approved" }[action] ?? "Done");
      invalidate();
    },
    onError: notifyError,
  });
  const [cap, setCap] = useState<number | string>(Number(run.budget_cap_usd) * 2);
  const done = run.pages.filter((p) => p.current_revision).length;
  const spent = Number(run.cost_usd);
  const capUsd = Number(run.budget_cap_usd);
  const running = RUN_ACTIVE.includes(run.status);
  const approvable = run.pages.filter((p) => p.current_revision && !p.is_approved && p.qa.revision === p.current_revision && !(p.qa.issues ?? []).some((i) => i.severity === "blocker"));

  return (
    <Stack>
      <Card withBorder>
        <Group justify="space-between" align="flex-start">
          <Stack gap={4}>
            <Group gap="xs">
              <Title order={4}>Run #{run.id}</Title>
              <RunBadge status={run.status} />
              {run.pause_requested && run.status !== "paused" && <Badge color="orange">pausing…</Badge>}
              {run.batch_id && <Badge variant="outline">batch {run.batch_id}</Badge>}
            </Group>
            <Text size="xs" c="dimmed">
              {run.model} · {run.locales.join(", ")} · started {fmtDate(run.created_at)} by {run.started_by ?? "—"}
              {run.job && (
                <>
                  {" · "}
                  <Anchor component={Link} to={`/jobs/${run.job}`} size="xs">
                    job #{run.job}
                  </Anchor>
                </>
              )}
            </Text>
          </Stack>
          <Group gap="xs">
            {running && (
              <Button size="xs" variant="light" color="orange" onClick={() => act.mutate({ action: "pause" })} disabled={run.pause_requested}>
                Pause
              </Button>
            )}
            {(run.status === "paused" || run.status === "failed") && (
              <Button size="xs" variant="light" onClick={() => act.mutate({ action: "resume" })}>
                Resume
              </Button>
            )}
            {!["deployed", "failed", "cancelled"].includes(run.status) && (
              <Button size="xs" variant="subtle" color="red" onClick={() => confirm("Cancel this run? Pages already written stay.") && act.mutate({ action: "cancel" })}>
                Cancel
              </Button>
            )}
          </Group>
        </Group>
        <SimpleGrid cols={{ base: 2, sm: 4 }} mt="md">
          <Stat label="Pages written" value={`${done} / ${run.pages_total || "—"}`} />
          <Stat label="Spent (ledger)" value={`${money(run.cost_usd)} of ${money(run.budget_cap_usd)}`} />
          <Stat label="Tokens in / out" value={`${run.input_tokens.toLocaleString()} / ${run.output_tokens.toLocaleString()}`} />
          <Stat label="Cache read / write" value={`${run.cache_read_tokens.toLocaleString()} / ${run.cache_write_tokens.toLocaleString()}`} />
        </SimpleGrid>
        <Progress mt="sm" value={run.pages_total ? (done / run.pages_total) * 100 : 0} animated={running} />
        <Progress mt={4} size="xs" color={spent > capUsd * 0.8 ? "orange" : "teal"} value={capUsd ? Math.min(100, (spent / capUsd) * 100) : 0} />
        {run.error && (
          <Alert mt="sm" color={run.status === "failed" ? "red" : "yellow"} variant="light">
            {run.error}
          </Alert>
        )}
        {run.status === "paused_budget" && (
          <Group mt="sm" align="flex-end">
            <NumberInput label="New budget cap, USD" min={spent} decimalScale={2} value={cap} onChange={setCap} w={200} />
            <Button onClick={() => act.mutate({ action: "resume", body: { budget_cap_usd: cap } })}>Raise the cap and resume</Button>
          </Group>
        )}
      </Card>

      {run.status === "awaiting_blueprint_review" && run.blueprint && <BlueprintReview run={run} onContinue={() => act.mutate({ action: "continue" })} />}
      {run.blueprint && run.status !== "awaiting_blueprint_review" && <BlueprintSummary data={run.blueprint.data} version={run.blueprint.version} />}

      {run.pages.length > 0 && (
        <Card withBorder>
          <Group justify="space-between" mb="sm">
            <Title order={5}>Pages</Title>
            {canApprove && approvable.length > 0 && (
              <Button
                size="xs"
                variant="light"
                color="teal"
                onClick={() =>
                  confirm(`Approve these ${approvable.length} page revisions as they are now?`) &&
                  act.mutate({ action: "approve-pages", body: { revisions: approvable.map((p) => p.current_revision) } })
                }
              >
                Approve {approvable.length} pages without blockers
              </Button>
            )}
          </Group>
          <PagesTable pages={run.pages} locales={run.locales} onOpen={(id) => setOpenPage({ id })} />
        </Card>
      )}

      {run.status === "awaiting_structure_review" && (
        <Alert color="yellow" variant="light" title="Review the structures before the pages are written">
          <Text size="sm" mb="xs">
            Claude planned the H1–H4 of every page from its keywords and the competitors you picked. Open a page's SEO to edit or approve its structure; the rest are
            approved as they are when you go on.
          </Text>
          <Button size="xs" onClick={() => act.mutate({ action: "continue" })} loading={act.isPending}>
            Approve the structures and write the pages
          </Button>
        </Alert>
      )}
      {run.pages.some((p) => p.seo) && <SeoOverview pages={run.pages.filter((p) => p.seo)} onOpen={(id) => setOpenPage({ id, tab: "seo" })} />}

      <ReleaseCard run={run} canApprove={canApprove} onBuild={() => act.mutate({ action: "build-preview" })} onDeploy={() => act.mutate({ action: "deploy" })} busy={act.isPending} />
      {deployJob && deployJob.status !== "succeeded" && (
        <Alert color={deployJob.status === "failed" ? "red" : "blue"} variant="light" title={`Deploy job #${deployJob.job} (${deployJob.job_type}): ${deployJob.status}`}>
          {deployJob.error && <Text size="sm">{deployJob.error}</Text>}
          <Anchor component={Link} to={`/jobs/${deployJob.job}`} size="sm">
            Open the job
          </Anchor>
        </Alert>
      )}
      {openPage !== null && <PageDrawer key={`${openPage.id}-${openPage.tab}`} pageId={openPage.id} tab={openPage.tab} canApprove={canApprove} onClose={() => setOpenPage(null)} />}
    </Stack>
  );
}

const STRUCTURE_LABEL: Record<string, [string, string]> = {
  approved: ["approved", "teal"],
  auto: ["auto-approved", "blue"],
  draft: ["to approve", "yellow"],
};

/** Every page with keywords: how far its SEO got. Keywords → Google's top 10 → competitors read → TF-IDF →
 * structure → FAQ → text and its SEO score. "Open" goes to the page's SEO tab. */
function SeoOverview({ pages, onOpen }: { pages: AiPage[]; onOpen: (id: number) => void }) {
  const step = (n: number, label: string) => (n ? <Badge size="sm" variant="light" color="teal">{n} {label}</Badge> : <Badge size="sm" variant="light" color="gray">—</Badge>);
  return (
    <Card withBorder>
      <Title order={5} mb={4}>
        SEO
      </Title>
      <Text size="xs" c="dimmed" mb="sm">
        Keywords → Google's top 10 (DataForSEO) → competitors' pages → TF-IDF terms → H1–H4 structure → FAQ → text. Open a page to see and change each step, then write it
        again.
      </Text>
      <Table striped withTableBorder verticalSpacing={4} fz="sm">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Page</Table.Th>
            <Table.Th>Primary keyword</Table.Th>
            <Table.Th>Keywords</Table.Th>
            <Table.Th>SERP</Table.Th>
            <Table.Th>Competitors</Table.Th>
            <Table.Th>TF-IDF</Table.Th>
            <Table.Th>Structure</Table.Th>
            <Table.Th>FAQ</Table.Th>
            <Table.Th>SEO score</Table.Th>
            <Table.Th />
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {pages.map((p) => {
            const s = p.seo!;
            const [label, color] = s.structure ? STRUCTURE_LABEL[s.structure] : ["—", "gray"];
            return (
              <Table.Tr key={p.id}>
                <Table.Td>
                  {p.title}
                  <Text size="xs" c="dimmed">
                    /{p.slug} · {p.locale}
                  </Text>
                  {s.error && (
                    <Text size="xs" c="red" lineClamp={2}>
                      {s.error}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>{s.primary}</Table.Td>
                <Table.Td>{s.keywords}</Table.Td>
                <Table.Td>{step(s.serp, "URLs")}</Table.Td>
                <Table.Td>{step(s.competitors, "read")}</Table.Td>
                <Table.Td>{step(s.terms, "terms")}</Table.Td>
                <Table.Td>
                  <Badge size="sm" variant="light" color={color}>
                    {label}
                  </Badge>
                </Table.Td>
                <Table.Td>{step(s.questions, "Q")}</Table.Td>
                <Table.Td>{s.score === null ? "—" : <Badge color={s.score >= 80 ? "teal" : s.score >= 60 ? "yellow" : "red"}>{s.score}</Badge>}</Table.Td>
                <Table.Td>
                  <Button size="xs" variant="light" onClick={() => onOpen(p.id)}>
                    Open SEO
                  </Button>
                </Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
    </Card>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text fw={600}>{value}</Text>
    </div>
  );
}

function PagesTable({ pages, locales, onOpen }: { pages: AiPage[]; locales: string[]; onOpen: (id: number) => void }) {
  const [q, setQ] = useState("");
  const rows = useMemo(() => {
    const byLogical = new Map<string, AiPage[]>();
    for (const p of pages) byLogical.set(p.logical_id, [...(byLogical.get(p.logical_id) ?? []), p]);
    return [...byLogical.values()].filter((group) => !q || group.some((p) => `${p.title} ${p.slug} ${p.logical_id}`.toLowerCase().includes(q.toLowerCase())));
  }, [pages, q]);
  return (
    <Stack gap="xs">
      <TextInput placeholder="Search pages" value={q} onChange={(e) => setQ(e.currentTarget.value)} w={260} size="xs" />
      <Table.ScrollContainer minWidth={640}>
        <Table striped verticalSpacing={4} fz="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Page</Table.Th>
              <Table.Th>Type</Table.Th>
              {locales.map((l) => (
                <Table.Th key={l}>{l}</Table.Th>
              ))}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((group) => {
              const first = group.find((p) => p.locale === locales[0]) ?? group[0];
              return (
                <Table.Tr key={first.logical_id}>
                  <Table.Td>
                    <Text size="sm" fw={500}>
                      {first.title}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {first.logical_id}
                    </Text>
                  </Table.Td>
                  <Table.Td>{first.page_type}</Table.Td>
                  {locales.map((l) => {
                    const p = group.find((x) => x.locale === l);
                    if (!p) return <Table.Td key={l}>—</Table.Td>;
                    const issues = p.qa.issues ?? [];
                    const blockers = issues.filter((i) => i.severity === "blocker").length;
                    return (
                      <Table.Td key={l}>
                        <Group gap={4} wrap="nowrap">
                          <Anchor component="button" size="sm" onClick={() => onOpen(p.id)} aria-label={`Open ${p.logical_id} ${l}`}>
                            <PageBadge status={p.status} />
                          </Anchor>
                          {p.qa.score !== undefined && (
                            <Badge size="xs" variant="outline" color={blockers ? "red" : issues.length ? "yellow" : "teal"}>
                              {p.qa.score}
                              {blockers ? ` · ${blockers}✕` : ""}
                            </Badge>
                          )}
                        </Group>
                      </Table.Td>
                    );
                  })}
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Stack>
  );
}

function BlueprintSummary({ data, version }: { data: AiBlueprint; version: number }) {
  return (
    <Card withBorder>
      <Title order={5}>Plan v{version}</Title>
      <Text size="sm">{data.tagline}</Text>
      <Text size="xs" c="dimmed">
        {data.categories.length} categories · {data.pages.length} pages · menu: {data.navigation.join(", ") || "—"}
      </Text>
    </Card>
  );
}

function BlueprintReview({ run, onContinue }: { run: AiRunDetail; onContinue: () => void }) {
  const invalidate = useAiInvalidate();
  const bp = run.blueprint!;
  const [text, setText] = useState(() => JSON.stringify(stripProblems(bp.data), null, 2));
  const save = useMutation({
    mutationFn: () => put<{ version: number }>(`/ai-generator/runs/${run.id}/blueprint/`, { data: JSON.parse(text) }),
    onSuccess: (r) => {
      notifyOk(`Plan v${r.version} saved`);
      invalidate();
    },
    onError: notifyError,
  });
  const problems = bp.data._problems ?? [];
  return (
    <Card withBorder>
      <Title order={5}>Review the plan (v{bp.version})</Title>
      {problems.length > 0 && (
        <Alert color="red" variant="light" mt="xs" title="The plan failed validation">
          <List size="sm">
            {problems.map((p, i) => (
              <List.Item key={i}>{p}</List.Item>
            ))}
          </List>
        </Alert>
      )}
      <Table mt="sm" fz="sm" striped>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>id</Table.Th>
            <Table.Th>Type</Table.Th>
            <Table.Th>Title</Table.Th>
            <Table.Th>Slug</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {bp.data.pages.map((p) => (
            <Table.Tr key={p.id}>
              <Table.Td>{p.id}</Table.Td>
              <Table.Td>{p.page_type}</Table.Td>
              <Table.Td>{p.title}</Table.Td>
              <Table.Td>{p.slug}</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      <JsonInput mt="sm" label="Edit the plan (JSON)" autosize minRows={8} maxRows={24} value={text} onChange={setText} validationError="Invalid JSON" formatOnBlur />
      <Group mt="sm">
        <Button variant="light" onClick={() => save.mutate()} loading={save.isPending}>
          Save the plan
        </Button>
        <Button onClick={onContinue} disabled={problems.length > 0}>
          Write the pages
        </Button>
      </Group>
    </Card>
  );
}

function stripProblems(data: AiBlueprint): AiBlueprint {
  const copy = { ...data };
  delete copy._problems;
  return copy;
}

function ReleaseCard({ run, canApprove, onBuild, onDeploy, busy }: { run: AiRunDetail; canApprove: boolean; onBuild: () => void; onDeploy: () => void; busy: boolean }) {
  const ready = ["draft_ready", "awaiting_approval", "approved", "ready_to_deploy", "deployed"].includes(run.status);
  const latest = run.releases[0];
  return (
    <Card withBorder>
      <Group justify="space-between">
        <Title order={5}>Release</Title>
        <Group gap="xs">
          <Button size="xs" variant="light" onClick={onBuild} disabled={!ready} loading={busy}>
            Build preview
          </Button>
          <Button size="xs" onClick={() => confirm("Deploy the approved release with the platform's deploy?") && onDeploy()} disabled={latest?.status !== "approved"}>
            Deploy
          </Button>
        </Group>
      </Group>
      <Text size="xs" c="dimmed" mb="sm">
        A preview is built from the current revisions. Approving it requires every page in it to be approved at that revision; a later edit voids the release. Deploy uses the
        platform's launch/redeploy and publishes exactly the approved files.
      </Text>
      {latest ? <ReleaseRow release={latest} canApprove={canApprove} /> : <Text c="dimmed">No preview built yet.</Text>}
      {run.releases.length > 1 && (
        <Text size="xs" c="dimmed" mt="xs">
          Earlier: {run.releases.slice(1).map((r) => `#${r.number} ${r.status}`).join(" · ")}
        </Text>
      )}
    </Card>
  );
}

function ReleaseRow({ release, canApprove }: { release: AiRelease; canApprove: boolean }) {
  const invalidate = useAiInvalidate();
  const [checked, setChecked] = useState(false);
  const approve = useMutation({
    mutationFn: () => post(`/ai-generator/releases/${release.id}/approve/`, { content_hash: release.content_hash }),
    onSuccess: () => {
      notifyOk("Release approved");
      invalidate();
    },
    onError: notifyError,
  });
  return (
    <Stack gap="xs">
      <Group gap="xs">
        <Badge>#{release.number}</Badge>
        <Badge color={{ built: "yellow", approved: "teal", deployed: "green", superseded: "gray" }[release.status]}>{release.status}</Badge>
        <Text size="sm">
          {release.pages} pages · {release.files} files · {release.locales.join(", ")}
        </Text>
        {release.preview_url && (
          <Anchor href={release.preview_url} target="_blank" size="sm">
            Open preview
          </Anchor>
        )}
      </Group>
      <Text size="xs" c="dimmed" ff="monospace">
        {release.content_hash}
      </Text>
      {release.approved_by && (
        <Text size="xs">
          Approved by {release.approved_by} · {fmtDate(release.approved_at)} {release.deployed_release && `· live as ${release.deployed_release}`}
        </Text>
      )}
      {release.problems.length > 0 && (
        <Alert color="red" variant="light" title="Build problems">
          <List size="sm">
            {release.problems.map((p, i) => (
              <List.Item key={i}>{p}</List.Item>
            ))}
          </List>
        </Alert>
      )}
      {(release.seo_audit?.warnings?.length ?? 0) > 0 && (
        <Alert color="yellow" variant="light" title={`Technical SEO: ${release.seo_audit.warnings!.length} warnings on ${release.seo_audit.pages} pages`}>
          <Text size="sm">{release.seo_audit.warnings!.slice(0, 12).join("; ")}</Text>
        </Alert>
      )}
      {release.excluded.length > 0 && (
        <Alert color="yellow" variant="light" title={`${release.excluded.length} pages left out`}>
          <Text size="sm">{release.excluded.map((e) => `${e.logical_id} [${e.locale}]: ${e.why}`).join("; ")}</Text>
        </Alert>
      )}
      {release.status === "built" && canApprove && (
        <Group>
          <Checkbox label="I opened the preview and checked this exact release" checked={checked} onChange={(e) => setChecked(e.currentTarget.checked)} />
          <Button color="teal" size="xs" disabled={!checked || release.problems.length > 0} onClick={() => approve.mutate()} loading={approve.isPending}>
            Approve release #{release.number}
          </Button>
        </Group>
      )}
    </Stack>
  );
}
