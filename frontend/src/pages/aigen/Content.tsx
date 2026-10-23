import {
  Accordion,
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Checkbox,
  Group,
  JsonInput,
  List,
  Menu,
  Modal,
  NumberInput,
  Progress,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { IconDots, IconExternalLink } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { post, put, type AiBlueprint, type AiEstimate, type AiLocaleEstimate, type AiPage, type AiRelease, type AiRun, type AiRunDetail } from "../../api";
import { fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { PageDrawer } from "./PageDrawer";
import { PageBadge, RUN_ACTIVE, RunBadge, human, money, useAiInvalidate } from "./shared";

type DeployJob = { job: number; job_type: string; status: string; error: string };

/** A run's actions; every one refreshes what the workspace shows. */
function useRunAction(run: AiRunDetail, messages: Record<string, string> = {}) {
  const invalidate = useAiInvalidate();
  return useMutation({
    mutationFn: ({ action, body }: { action: string; body?: unknown }) => post<AiRunDetail & DeployJob>(`/ai-generator/runs/${run.id}/${action}/`, body ?? {}),
    onSuccess: (_, { action }) => {
      if (messages[action]) notifyOk(messages[action]);
      invalidate();
    },
    onError: notifyError,
  });
}

/** Start generating: the cost estimate first, then one click. Used for the first draft and to start over. */
export function GenerateCard({ siteId, again = false, onStarted }: { siteId: number; again?: boolean; onStarted: (run: AiRunDetail) => void }) {
  const invalidate = useAiInvalidate();
  const [estimate, setEstimate] = useState<AiEstimate | null>(null);
  const [key] = useState(() => `start-${Date.now()}-${Math.random().toString(36).slice(2)}`);
  const estimateIt = useMutation({ mutationFn: () => post<AiEstimate>(`/ai-generator/sites/${siteId}/estimate/`), onSuccess: setEstimate, onError: notifyError });
  const start = useMutation({
    mutationFn: () => post<AiRunDetail>(`/ai-generator/sites/${siteId}/runs/`, { idempotency_key: key }),
    onSuccess: (run) => {
      invalidate();
      onStarted(run);
    },
    onError: notifyError,
  });
  return (
    <Stack>
      <Text size="sm" c="dimmed">
        {again
          ? "Claude writes the whole site again from the current settings, as a new draft. The current draft and the live site stay as they are until you publish the new one."
          : "Claude plans the site, researches every page's keywords, writes the pages and designs the site. Nothing is published: you check and approve everything first."}
      </Text>
      {!estimate ? (
        <Group>
          <Button variant="light" onClick={() => estimateIt.mutate()} loading={estimateIt.isPending}>
            Estimate the cost
          </Button>
        </Group>
      ) : (
        <Stack gap="sm">
          <Group gap="xs">
            <Badge size="lg" variant="light">
              {estimate.logical_pages} pages
            </Badge>
            <Badge size="lg" variant="light" color="grape">
              {estimate.localized_urls} URLs · {estimate.locales.join(", ")}
            </Badge>
            <Badge size="lg" variant="light" color={estimate.within_budget ? "teal" : "red"}>
              ≈ {money(estimate.usd)} of {money(estimate.budget_cap_usd)} cap
            </Badge>
          </Group>
          <Accordion variant="contained">
            <Accordion.Item value="steps">
              <Accordion.Control>Cost per step</Accordion.Control>
              <Accordion.Panel>
                <Table fz="sm">
                  <Table.Tbody>
                    {estimate.steps.map((s) => (
                      <Table.Tr key={s.step}>
                        <Table.Td>{human(s.step)}</Table.Td>
                        <Table.Td>{s.calls} calls</Table.Td>
                        <Table.Td ta="right">{money(s.usd)}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
                <Text size="xs" c="dimmed" mt="xs">
                  An estimate ({estimate.model}); the ledger records what each call really costs.
                </Text>
              </Accordion.Panel>
            </Accordion.Item>
          </Accordion>
          {!estimate.within_budget && <Alert color="red">Over the budget cap: raise it in Settings → More settings, or plan fewer pages.</Alert>}
          <Group>
            <Button size="md" onClick={() => start.mutate()} loading={start.isPending} disabled={!estimate.within_budget}>
              {again ? "Generate a new draft" : "Generate the site"}
            </Button>
          </Group>
        </Stack>
      )}
    </Stack>
  );
}

/** The draft: its progress, the plan, the pages to check and approve. */
export function ContentSection({ siteId, runs, run, canApprove, onPickRun }: { siteId: number; runs: AiRun[]; run: AiRunDetail | null; canApprove: boolean; onPickRun: (id: number) => void }) {
  const [openPage, setOpenPage] = useState<{ id: number; tab?: string } | null>(null);
  const [startOver, setStartOver] = useState(false);
  if (!run)
    return (
      <Card withBorder padding="lg">
        <Title order={4} mb="xs">
          Generate the site
        </Title>
        <GenerateCard siteId={siteId} onStarted={(r) => onPickRun(r.id)} />
      </Card>
    );
  return (
    <Stack>
      <RunCard run={run} runs={runs} onPickRun={onPickRun} onStartOver={() => setStartOver(true)} />
      <ContentBody run={run} canApprove={canApprove} onOpen={setOpenPage} />
      {openPage !== null && <PageDrawer key={`${openPage.id}-${openPage.tab}`} pageId={openPage.id} tab={openPage.tab} canApprove={canApprove} onClose={() => setOpenPage(null)} />}
      <Modal opened={startOver} onClose={() => setStartOver(false)} title="Generate a new draft" size="lg">
        <GenerateCard
          siteId={siteId}
          again
          onStarted={(r) => {
            setStartOver(false);
            onPickRun(r.id);
          }}
        />
      </Modal>
    </Stack>
  );
}

/** Statuses in which a written draft takes one more language. */
const TRANSLATABLE = ["draft_ready", "awaiting_approval", "ready_to_deploy", "deployed"];

/** One more language for a written site: the estimate first, then Claude translates every page into it. */
function AddLanguage({ run, onDone }: { run: AiRunDetail; onDone: () => void }) {
  const [locale, setLocale] = useState("");
  const [estimate, setEstimate] = useState<AiLocaleEstimate | null>(null);
  const act = useRunAction(run, { "add-locale": "Translating the pages" });
  const estimateIt = useMutation({
    mutationFn: () => post<AiLocaleEstimate>(`/ai-generator/runs/${run.id}/locale-estimate/`, { locale: locale.trim() }),
    onSuccess: setEstimate,
    onError: notifyError,
  });
  return (
    <Stack>
      <Text size="sm" c="dimmed">
        Claude translates every page, the menu, the descriptions and the images' alt texts into the new language. The site gets /{locale.trim().toLowerCase() || "lang"}/, a language switcher and hreflang. The pages
        already written stay as they are; the new ones are checked and approved like any page, and go live with the next release.
      </Text>
      <Group align="flex-end">
        <TextInput
          label="Language (BCP 47)"
          placeholder="pl-PL"
          description={`The site has ${run.locales.join(", ")}`}
          value={locale}
          onChange={(e) => {
            setLocale(e.currentTarget.value);
            setEstimate(null);
          }}
          w={220}
        />
        <Button variant="light" onClick={() => estimateIt.mutate()} loading={estimateIt.isPending} disabled={!locale.trim()}>
          Estimate the cost
        </Button>
      </Group>
      {estimate && (
        <Stack gap="sm">
          <Group gap="xs">
            <Badge size="lg" variant="light">
              {estimate.pages} pages
            </Badge>
            <Badge size="lg" variant="light" color="grape">
              ≈ {money(estimate.usd)}
            </Badge>
            <Badge size="lg" variant="light" color="gray">
              cap {money(estimate.budget_cap_usd)}
            </Badge>
          </Group>
          {estimate.problems.length > 0 && (
            <Alert color="red" variant="light">
              <List size="sm">
                {estimate.problems.map((p) => (
                  <List.Item key={p}>{p}</List.Item>
                ))}
              </List>
            </Alert>
          )}
          <Group>
            <Button onClick={() => act.mutate({ action: "add-locale", body: { locale: estimate.locale } }, { onSuccess: onDone })} loading={act.isPending} disabled={estimate.problems.length > 0}>
              Add {estimate.locale}
            </Button>
          </Group>
        </Stack>
      )}
    </Stack>
  );
}

function RunCard({ run, runs, onPickRun, onStartOver }: { run: AiRunDetail; runs: AiRun[]; onPickRun: (id: number) => void; onStartOver: () => void }) {
  const act = useRunAction(run, { pause: "Pausing after the current call", resume: "Resumed", cancel: "Cancelled" });
  const [addLanguage, setAddLanguage] = useState(false);
  const [cap, setCap] = useState<number | string>(Number(run.budget_cap_usd) * 2);
  const done = run.pages.filter((p) => p.current_revision).length;
  const approved = run.pages.filter((p) => p.is_approved).length;
  const spent = Number(run.cost_usd);
  const running = RUN_ACTIVE.includes(run.status);
  return (
    <Card withBorder padding="lg">
      <Group justify="space-between" align="flex-start">
        <Stack gap={4}>
          <Group gap="xs">
            <Title order={4}>Draft #{run.id}</Title>
            <RunBadge status={run.status} />
            {run.pause_requested && run.status !== "paused" && <Badge color="orange">pausing…</Badge>}
          </Group>
          <Text size="xs" c="dimmed">
            {run.model} · {run.locales.join(", ")} · {fmtDate(run.created_at)} by {run.started_by ?? "—"}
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
          {runs.length > 1 && (
            <Select size="xs" w={190} data={runs.map((r) => ({ value: String(r.id), label: `Draft #${r.id} · ${human(r.status)}` }))} value={String(run.id)} onChange={(v) => v && onPickRun(Number(v))} allowDeselect={false} />
          )}
          <Menu position="bottom-end" withinPortal>
            <Menu.Target>
              <Button size="xs" variant="default" px={8} aria-label="More">
                <IconDots size={16} />
              </Button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item onClick={() => setAddLanguage(true)} disabled={!TRANSLATABLE.includes(run.status) || runs[0]?.id !== run.id}>
                Add a language…
              </Menu.Item>
              <Menu.Item onClick={onStartOver} disabled={running}>
                Generate a new draft…
              </Menu.Item>
              {!["deployed", "failed", "cancelled"].includes(run.status) && (
                <Menu.Item color="red" onClick={() => confirm("Stop this draft? Pages already written stay.") && act.mutate({ action: "cancel" })}>
                  Stop generating
                </Menu.Item>
              )}
            </Menu.Dropdown>
          </Menu>
        </Group>
      </Group>
      <SimpleGrid cols={{ base: 2, sm: 4 }} mt="md">
        <Stat label="Written" value={`${done} / ${run.pages_total || "—"}`} />
        <Stat label="Approved" value={`${approved} / ${run.pages_total || "—"}`} />
        <Stat label="Spent" value={`${money(run.cost_usd)} of ${money(run.budget_cap_usd)}`} />
        <Stat label="Languages" value={run.locales.join(", ")} />
      </SimpleGrid>
      <Progress mt="sm" value={run.pages_total ? (done / run.pages_total) * 100 : 0} animated={running} />
      {run.error && (
        <Alert mt="sm" color={run.status === "failed" ? "red" : "yellow"} variant="light">
          {run.error}
        </Alert>
      )}
      {run.status === "paused_budget" && (
        <Group mt="sm" align="flex-end">
          <NumberInput label="New budget cap, USD" min={spent} decimalScale={2} value={cap} onChange={setCap} w={200} />
          <Button onClick={() => act.mutate({ action: "resume", body: { budget_cap_usd: cap } })}>Raise and resume</Button>
        </Group>
      )}
      <Modal opened={addLanguage} onClose={() => setAddLanguage(false)} title="Add a language" size="lg">
        <AddLanguage run={run} onDone={() => setAddLanguage(false)} />
      </Modal>
    </Card>
  );
}

function ContentBody({ run, canApprove, onOpen }: { run: AiRunDetail; canApprove: boolean; onOpen: (p: { id: number; tab?: string }) => void }) {
  const act = useRunAction(run, { continue: "Writing the pages", "approve-pages": "Approved" });
  const approvable = run.pages.filter((p) => p.current_revision && !p.is_approved && p.qa.revision === p.current_revision && !(p.qa.issues ?? []).some((i) => i.severity === "blocker"));
  return (
    <>
      {run.status === "awaiting_blueprint_review" && run.blueprint && <BlueprintReview run={run} onContinue={() => act.mutate({ action: "continue" })} />}
      {run.status === "awaiting_structure_review" && (
        <Alert color="yellow" variant="light" title="Check the page structures before the texts are written">
          <Text size="sm" mb="xs">
            Claude planned every page's headings from its keywords and competitors. Open a page's SEO to change one; the rest are taken as they are.
          </Text>
          <Button size="xs" onClick={() => act.mutate({ action: "continue" })} loading={act.isPending}>
            Approve and write the pages
          </Button>
        </Alert>
      )}
      {run.pages.length > 0 && (
        <Card withBorder padding="lg">
          <Group justify="space-between" mb="sm">
            <Stack gap={0}>
              <Title order={4}>Pages</Title>
              {run.blueprint && run.status !== "awaiting_blueprint_review" && (
                <Text size="xs" c="dimmed">
                  {run.blueprint.data.tagline} · menu: {run.blueprint.data.navigation.join(", ") || "—"}
                </Text>
              )}
            </Stack>
            {canApprove && approvable.length > 0 && (
              <Button
                size="xs"
                color="teal"
                onClick={() => confirm(`Approve these ${approvable.length} pages as they are now?`) && act.mutate({ action: "approve-pages", body: { revisions: approvable.map((p) => p.current_revision) } })}
              >
                Approve {approvable.length} ready pages
              </Button>
            )}
          </Group>
          <PagesTable pages={run.pages} locales={run.locales} onOpen={(id) => onOpen({ id })} />
        </Card>
      )}
      {run.pages.some((p) => p.seo) && (
        <Accordion variant="contained">
          <Accordion.Item value="seo">
            <Accordion.Control>SEO of every page</Accordion.Control>
            <Accordion.Panel>
              <SeoOverview pages={run.pages.filter((p) => p.seo)} onOpen={(id) => onOpen({ id, tab: "seo" })} />
            </Accordion.Panel>
          </Accordion.Item>
        </Accordion>
      )}
    </>
  );
}

/** Build → check → approve → deploy, and where the site is live. */
export function PublishSection({ run, domain, siteStatus, canApprove }: { run: AiRunDetail | null; domain: string; siteStatus: string; canApprove: boolean }) {
  const live = ["live", "deployed"].includes(siteStatus);
  return (
    <Stack>
      <Card withBorder padding="lg">
        <Group justify="space-between">
          <Stack gap={0}>
            <Title order={4}>{domain}</Title>
            <Text size="sm" c="dimmed">
              {live ? "The site is live." : "Not published yet."}
            </Text>
          </Stack>
          {live && (
            <Button component="a" href={`https://${domain}/`} target="_blank" variant="light" rightSection={<IconExternalLink size={16} />}>
              Open the site
            </Button>
          )}
        </Group>
      </Card>
      {run ? (
        <ReleaseCard run={run} canApprove={canApprove} />
      ) : (
        <Card withBorder padding="lg">
          <Text c="dimmed">Generate the site in Content first.</Text>
        </Card>
      )}
    </Stack>
  );
}

const READY = ["draft_ready", "awaiting_approval", "approved", "ready_to_deploy", "deployed"];

function ReleaseCard({ run, canApprove }: { run: AiRunDetail; canApprove: boolean }) {
  const [deployJob, setDeployJob] = useState<DeployJob | null>(null);
  const act = useRunAction(run, { "build-preview": "Preview built" });
  const latest = run.releases[0];
  const unapproved = run.pages.filter((p) => p.current_revision && !p.is_approved).length;
  const deploy = () =>
    act.mutate(
      { action: "deploy" },
      {
        onSuccess: (d) => {
          setDeployJob(d);
          if (d.status === "failed") notifyError(new Error(`Deploy job #${d.job} failed: ${d.error}`));
          else notifyOk(`Deploy started (job #${d.job})`);
        },
      },
    );
  const step = !latest || latest.status === "superseded" ? 1 : latest.status === "built" ? 2 : latest.status === "approved" ? 3 : 4;
  return (
    <Card withBorder padding="lg">
      <Title order={4} mb="sm">
        Publish
      </Title>
      <SimpleGrid cols={{ base: 1, sm: 3 }} mb="md">
        <PublishStep n={1} active={step === 1} done={step > 1} title="Build a preview" text="The site exactly as it will go live" />
        <PublishStep n={2} active={step === 2} done={step > 2} title="Check and approve" text="Open the preview, then approve it" />
        <PublishStep n={3} active={step === 3} done={step > 3} title="Deploy" text="Publish the approved preview" />
      </SimpleGrid>
      {unapproved > 0 && (
        <Alert color="yellow" variant="light" mb="sm">
          {unapproved} pages are not approved yet: approve them in Content, or they are left out.
        </Alert>
      )}
      <Group mb="md">
        <Button variant={step === 1 ? "filled" : "light"} onClick={() => act.mutate({ action: "build-preview" })} disabled={!READY.includes(run.status)} loading={act.isPending && act.variables?.action === "build-preview"}>
          {step === 1 ? "Build preview" : "Rebuild preview"}
        </Button>
        <Button color="green" onClick={() => confirm(`Deploy release #${latest?.number} to the live site?`) && deploy()} disabled={latest?.status !== "approved"} loading={act.isPending && act.variables?.action === "deploy"}>
          Deploy
        </Button>
      </Group>
      {latest && latest.status !== "superseded" ? <ReleaseRow release={latest} canApprove={canApprove} /> : <Text c="dimmed">No preview of the current draft yet.</Text>}
      {deployJob && deployJob.status !== "succeeded" && (
        <Alert mt="sm" color={deployJob.status === "failed" ? "red" : "blue"} variant="light" title={`Deploy job #${deployJob.job}: ${deployJob.status}`}>
          {deployJob.error && <Text size="sm">{deployJob.error}</Text>}
          <Anchor component={Link} to={`/jobs/${deployJob.job}`} size="sm">
            Open the job
          </Anchor>
        </Alert>
      )}
    </Card>
  );
}

function PublishStep({ n, active, done, title, text }: { n: number; active: boolean; done: boolean; title: string; text: string }) {
  return (
    <Group gap="sm" wrap="nowrap" align="flex-start" opacity={active || done ? 1 : 0.55}>
      <Badge circle size="lg" color={done ? "teal" : active ? "blue" : "gray"} variant={active ? "filled" : "light"}>
        {done ? "✓" : n}
      </Badge>
      <Stack gap={0}>
        <Text fw={600} size="sm">
          {title}
        </Text>
        <Text size="xs" c="dimmed">
          {text}
        </Text>
      </Stack>
    </Group>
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
