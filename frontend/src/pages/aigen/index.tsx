import { Alert, Badge, Button, Card, Group, Stack, Tabs, Text, Title } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { IconAdjustments, IconArrowRight, IconFileText, IconListDetails, IconPalette, IconPhoto, IconRocket, IconSearch } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";

import type { AiKeyword, AiRunDetail, AiSiteSpec, AiSpec } from "../../api";
import { Loading } from "../../components/common";
import { BriefFlow } from "./Brief";
import { ContentSection, PublishSection } from "./Content";
import { DesignSection } from "./Design";
import { KeywordsEditor } from "./Keywords";
import { MediaLibrary } from "./Media";
import { SettingsSection, useSaveSpec } from "./Settings";
import { RUN_ACTIVE, human, useAiMeta, useRun, useSiteSpec } from "./shared";

type Section = "settings" | "seo" | "outline" | "content" | "design" | "media" | "publish";
type Next = { text: string; section: Section; action?: string };

/** What the operator does next, from where the site is. */
function nextStep(data: AiSiteSpec, run: AiRunDetail | null): Next {
  if (!data.spec) return { text: "Describe the site", section: "settings", action: "Open settings" };
  if (!run) return { text: "Everything is set: generate the site", section: "content", action: "Generate" };
  if (RUN_ACTIVE.includes(run.status)) {
    const done = run.pages.filter((p) => p.current_revision).length;
    return { text: `Claude is writing the site: ${done} of ${run.pages_total || "…"} pages`, section: "content" };
  }
  if (run.status === "awaiting_blueprint_review") return { text: "Check the site plan", section: "content", action: "Open the plan" };
  if (run.status === "awaiting_structure_review") return { text: "Check the page structures", section: "content", action: "Open" };
  if (["paused", "paused_budget", "failed"].includes(run.status)) return { text: `The draft is ${human(run.status)}`, section: "content", action: "Open" };
  if (run.pages.some((p) => p.current_revision && !p.is_approved)) return { text: "Check and approve the pages", section: "content", action: "Open the pages" };
  const latest = run.releases[0];
  if (!latest || latest.status === "superseded") return { text: "Build a preview of the site", section: "publish", action: "Publish" };
  if (latest.status === "built") return { text: "Check the preview and approve it", section: "publish", action: "Open the preview" };
  if (latest.status === "approved") return { text: "Deploy the approved site", section: "publish", action: "Deploy" };
  return { text: "The site is published", section: "publish" };
}

/** The AI Generator tab of a site: one place per part of the work, each doing only its own part. */
export function AiGeneratorTab({ siteId }: { siteId: number }) {
  const meta = useAiMeta();
  const spec = useSiteSpec(siteId);
  const [params, setParams] = useSearchParams();
  const [picked, setPicked] = useState<number | null>(null);
  const wide = useMediaQuery("(min-width: 62em)");
  const runs = spec.data?.runs ?? [];
  const runId = picked ?? runs[0]?.id ?? null;
  const run = useRun(runId);

  if (!meta.data || !spec.data || (runId !== null && !run.data)) return <Loading />;
  if (spec.data.site_kind !== "generated") return <Alert color="gray">The AI Generator makes generated sites; this is an archive site.</Alert>;
  const data = spec.data;
  const current = run.data ?? null;
  const next = nextStep(data, current);
  const section = (params.get("step") as Section) || (data.spec ? next.section : "settings");
  const go = (s: Section) =>
    setParams(
      (p) => {
        p.set("step", s);
        return p;
      },
      { replace: true },
    );
  const s = data.spec;
  const status: Record<Section, ReactNode> = {
    settings: s ? <Dot color="teal" /> : <Dot color="blue" />,
    seo: s?.keywords.length ? <Count n={s.keywords.length} /> : null,
    outline: null,
    content: current ? <Badge size="xs" variant="light">{human(current.status)}</Badge> : null,
    design: current?.design.revision ? <Badge size="xs" variant="light">v{current.design.revision}</Badge> : null,
    media: null,
    publish: ["live", "deployed"].includes(data.site_status) ? <Badge size="xs" color="green" variant="light">live</Badge> : null,
  };
  const items: { value: Section; label: string; icon: ReactNode; needsSpec?: boolean }[] = [
    { value: "settings", label: "Settings", icon: <IconAdjustments size={18} /> },
    { value: "seo", label: "Keywords", icon: <IconSearch size={18} />, needsSpec: true },
    { value: "outline", label: "Structure & terms", icon: <IconListDetails size={18} />, needsSpec: true },
    { value: "content", label: "Content", icon: <IconFileText size={18} />, needsSpec: true },
    { value: "design", label: "Design", icon: <IconPalette size={18} />, needsSpec: true },
    { value: "media", label: "Images", icon: <IconPhoto size={18} />, needsSpec: true },
    { value: "publish", label: "Publish", icon: <IconRocket size={18} />, needsSpec: true },
  ];

  return (
    <Stack>
      {meta.data.provider === "fake" && (
        <Alert color="grape" variant="light">
          Test mode: texts come from the built-in fake provider, not from Claude.
        </Alert>
      )}
      <Card withBorder padding="md" bg="var(--mantine-color-blue-light)">
        <Group justify="space-between">
          <Group gap="sm">
            <Text size="xs" tt="uppercase" fw={700} c="dimmed">
              Next
            </Text>
            <Text fw={600}>{next.text}</Text>
          </Group>
          {next.action && section !== next.section && (
            <Button size="xs" rightSection={<IconArrowRight size={14} />} onClick={() => go(next.section)}>
              {next.action}
            </Button>
          )}
        </Group>
      </Card>
      <Tabs value={section} onChange={(v) => v && go(v as Section)} orientation={wide ? "vertical" : "horizontal"} variant="pills" keepMounted={false}>
        <Tabs.List miw={wide ? 190 : undefined} mr={wide ? "lg" : undefined} mb={wide ? undefined : "md"}>
          {items.map((i) => (
            <Tabs.Tab key={i.value} value={i.value} leftSection={i.icon} rightSection={status[i.value]} disabled={i.needsSpec && !s}>
              {i.label}
            </Tabs.Tab>
          ))}
        </Tabs.List>
        <div style={{ flex: 1, minWidth: 0 }}>
          <Tabs.Panel value="settings">
            <SettingsSection key={s?.updated_at ?? "new"} siteId={siteId} spec={s} defaultMix={data.default_mix} meta={meta.data} onSaved={() => !s && go("seo")} />
          </Tabs.Panel>
          {s && (
            <>
              <Tabs.Panel value="seo">
                <KeywordsSection siteId={siteId} spec={s} />
              </Tabs.Panel>
              <Tabs.Panel value="outline">
                <Card withBorder padding="lg">
                  <Title order={4}>Structure & terms</Title>
                  <Text size="sm" c="dimmed" mb="md">
                    What the competitors' pages are built of and the phrases they use. Every page is written to these, and checked against them once written.
                  </Text>
                  <BriefFlow target={{ kind: "site", siteId }} ready source={null} only="outline" />
                </Card>
              </Tabs.Panel>
              <Tabs.Panel value="content">
                <ContentSection siteId={siteId} runs={runs} run={current} canApprove={meta.data.can_approve} onPickRun={setPicked} />
              </Tabs.Panel>
              <Tabs.Panel value="design">
                <DesignSection key={`${s.updated_at}-${current?.id}`} siteId={siteId} spec={s} run={current} />
              </Tabs.Panel>
              <Tabs.Panel value="media">
                <MediaLibrary siteId={siteId} meta={meta.data} />
              </Tabs.Panel>
              <Tabs.Panel value="publish">
                <PublishSection run={current} domain={data.domain} siteStatus={data.site_status} canApprove={meta.data.can_approve} />
              </Tabs.Panel>
            </>
          )}
        </div>
      </Tabs>
    </Stack>
  );
}

/** The site's keywords and the research of Google's results for them: every page is written against it. */
function KeywordsSection({ siteId, spec }: { siteId: number; spec: AiSpec }) {
  const [keywords, setKeywords] = useState<AiKeyword[]>(spec.keywords);
  const save = useSaveSpec(siteId);
  const persist = () => save.mutateAsync({ keywords });
  return (
    <Stack>
      <Card withBorder padding="lg">
        <Title order={4}>Keywords</Title>
        <Text size="sm" c="dimmed" mb="md">
          Optional but recommended. Claude reads Google's top results for them, picks the competitors and the FAQ, and gives every page its own keywords; the competitors' structure and terms are in Structure & terms.
        </Text>
        <BriefFlow
          target={{ kind: "site", siteId }}
          ready={keywords.length > 0}
          beforeAnalyze={persist}
          ensure={persist}
          source={<KeywordsEditor value={keywords} onChange={setKeywords} />}
          only="research"
        />
      </Card>
    </Stack>
  );
}

function Dot({ color }: { color: string }) {
  return <span style={{ width: 8, height: 8, borderRadius: 4, background: `var(--mantine-color-${color}-6)`, display: "inline-block" }} />;
}

function Count({ n }: { n: number }) {
  return (
    <Badge size="xs" variant="light" color="gray">
      {n}
    </Badge>
  );
}
