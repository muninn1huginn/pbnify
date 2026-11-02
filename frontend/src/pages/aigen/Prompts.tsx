import { Alert, Badge, Button, Card, Group, Stack, Tabs, Text, Textarea, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, put, type AiPrompt } from "../../api";
import { Loading, fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";

const LABELS: Record<string, string> = {
  blueprint: "Site plan",
  content: "Page text",
  translation: "Translation",
  design: "Design",
  structure: "Page headings (SEO)",
  seo_brief: "SEO brief",
  site_edit: "Site edit",
  site_css_edit: "Site CSS edit",
  design_edit: "Design edit",
  visual_edit: "Visual editor",
  link_homepage: "Home page",
  link_existing_page: "Existing page",
  link_new_page: "New page",
  migration_rewrite: "Rewrite",
  migration_translate: "Translate",
  publishing_ideas: "Ideas",
  publishing_article: "Article",
};

/** The modules the prompts belong to, a tab each; a prompt not listed goes to Other. */
const MODULES: { value: string; label: string; purposes: string[] }[] = [
  { value: "generator", label: "AI Generator", purposes: ["blueprint", "structure", "content", "seo_brief", "design", "translation"] },
  { value: "editors", label: "AI editors", purposes: ["site_edit", "site_css_edit", "design_edit", "visual_edit"] },
  { value: "publishing", label: "Publishing", purposes: ["publishing_ideas", "publishing_article"] },
  { value: "link_placement", label: "Link Placement", purposes: ["link_homepage", "link_existing_page", "link_new_page"] },
  { value: "migration", label: "Migration", purposes: ["migration_rewrite", "migration_translate"] },
];

function moduleOf(purpose: string): string {
  return MODULES.find((m) => m.purposes.includes(purpose))?.value ?? "other";
}

/** What each of the two texts is, per prompt; the SEO brief uses them for its two kinds of page. */
const FIELDS: Record<string, [string, string, string, string]> = {
  seo_brief: [
    "Page with keywords",
    "The SEO part of the prompt of a page that has keywords of its own",
    "Page without keywords",
    "For an article written to the site's terms (no keywords of its own)",
  ],
};
const DEFAULT_FIELDS: [string, string, string, string] = [
  "Instructions",
  "Who Claude is and the rules it follows at this step",
  "Message",
  "What Claude gets for each site or page; the {names} are filled in from the site's settings",
];

/** Admin: the prompts Claude gets, edited in place. A run keeps the text it started with. */
export default function PromptsPage() {
  const prompts = useQuery({ queryKey: ["ai-prompts"], queryFn: () => api<AiPrompt[]>("/ai-generator/prompts/") });
  const [params, setParams] = useSearchParams();
  if (!prompts.data) return <Loading />;
  // the module tabs that have prompts, in MODULES' order, then Other; the prompts of each in the order listed there
  const groups = [...MODULES, { value: "other", label: "Other", purposes: [] as string[] }]
    .map((m) => ({ ...m, prompts: prompts.data.filter((p) => moduleOf(p.purpose) === m.value).sort((a, b) => m.purposes.indexOf(a.purpose) - m.purposes.indexOf(b.purpose)) }))
    .filter((m) => m.prompts.length);
  const asked = prompts.data.find((p) => p.purpose === params.get("prompt"));
  const group = groups.find((g) => g.value === params.get("module")) ?? groups.find((g) => asked && g.value === moduleOf(asked.purpose)) ?? groups[0];
  const selected = (asked && moduleOf(asked.purpose) === group?.value ? asked : group?.prompts[0]) ?? null;
  const go = (module: string, prompt?: string) => setParams(prompt ? { module, prompt } : { module }, { replace: true });
  return (
    <Stack>
      <Title order={2}>AI prompts</Title>
      <Text size="sm" c="dimmed">
        What Claude is told at each step. A saved change is used from the next generation on; a draft already being written keeps the text it started with.
      </Text>
      <Tabs value={group?.value ?? null} onChange={(v) => v && go(v)}>
        <Tabs.List>
          {groups.map((g) => (
            <Tabs.Tab key={g.value} value={g.value} rightSection={<Badge size="xs" variant="light" color="gray">{g.prompts.length}</Badge>}>
              {g.label}
            </Tabs.Tab>
          ))}
        </Tabs.List>
      </Tabs>
      {group && group.prompts.length > 1 && (
        <Tabs variant="pills" value={selected?.purpose ?? null} onChange={(v) => v && go(group.value, v)}>
          <Tabs.List>
            {group.prompts.map((p) => (
              <Tabs.Tab key={p.id} value={p.purpose}>
                {LABELS[p.purpose] ?? p.slug}
              </Tabs.Tab>
            ))}
          </Tabs.List>
        </Tabs>
      )}
      {selected && <PromptEditor key={`${selected.id}-${selected.updated_at}`} prompt={selected} />}
    </Stack>
  );
}

function PromptEditor({ prompt }: { prompt: AiPrompt }) {
  const qc = useQueryClient();
  const [system, setSystem] = useState(prompt.system);
  const [template, setTemplate] = useState(prompt.template);
  const save = useMutation({
    mutationFn: () => put<AiPrompt>(`/ai-generator/prompts/${prompt.id}/`, { system, template }),
    onSuccess: () => {
      notifyOk("Saved: the next generation uses it");
      qc.invalidateQueries({ queryKey: ["ai-prompts"] });
    },
    onError: notifyError,
  });
  const dirty = system !== prompt.system || template !== prompt.template;
  const isDefault = system.trim() === prompt.default_system.trim() && template.trim() === prompt.default_template.trim();
  const missing = [
    ...prompt.placeholders_system.filter((name) => !system.includes(`{${name}}`)),
    ...prompt.placeholders.filter((name) => !template.includes(`{${name}}`)),
  ];
  const names = [...new Set([...prompt.placeholders_system, ...prompt.placeholders])];
  const [systemLabel, systemHint, templateLabel, templateHint] = FIELDS[prompt.purpose] ?? DEFAULT_FIELDS;

  return (
    <Stack>
      <Card withBorder padding="lg">
        <Group justify="space-between" mb={4}>
          <Title order={4}>{LABELS[prompt.purpose] ?? prompt.slug}</Title>
          {prompt.updated_at && (
            <Text size="xs" c="dimmed">
              Changed {fmtDate(prompt.updated_at)}
              {prompt.updated_by ? ` by ${prompt.updated_by}` : ""}
            </Text>
          )}
        </Group>
        <Text size="sm" c="dimmed" mb="md">
          {prompt.description}
        </Text>
        <Stack>
          <Textarea
            label={systemLabel}
            description={systemHint}
            autosize
            minRows={6}
            maxRows={24}
            styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }}
            value={system}
            onChange={(e) => setSystem(e.currentTarget.value)}
          />
          <Textarea
            label={templateLabel}
            description={templateHint}
            autosize
            minRows={6}
            maxRows={24}
            styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }}
            value={template}
            onChange={(e) => setTemplate(e.currentTarget.value)}
          />
          {prompt.purpose === "seo_brief" && (
            <Text size="xs" c="dimmed">
              A blank line separates the blocks; a block whose {"{name}"} has nothing to fill in (no approved structure, no FAQ…) is left out.
            </Text>
          )}
          {names.length > 0 && (
            <Group gap={6}>
              <Text size="xs" c="dimmed">
                Filled in:
              </Text>
              {names.map((name) => (
                <Badge key={name} size="sm" variant="light" color={missing.includes(name) ? "red" : "gray"} tt="none">
                  {`{${name}}`}
                </Badge>
              ))}
            </Group>
          )}
          {missing.length > 0 && (
            <Alert color="yellow" variant="light">
              Claude will no longer get {missing.map((m) => `{${m}}`).join(", ")}: keep them in the message unless you mean to drop that information.
            </Alert>
          )}
        </Stack>
      </Card>
      <Group justify="space-between">
        <Button
          variant="subtle"
          color="gray"
          disabled={isDefault}
          onClick={() => {
            setSystem(prompt.default_system);
            setTemplate(prompt.default_template);
          }}
        >
          Restore the built-in text
        </Button>
        <Group gap="xs">
          {dirty && (
            <Button
              variant="default"
              onClick={() => {
                setSystem(prompt.system);
                setTemplate(prompt.template);
              }}
            >
              Discard changes
            </Button>
          )}
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!dirty || !system.trim() || !template.trim()}>
            {dirty ? "Save" : "Saved"}
          </Button>
        </Group>
      </Group>
    </Stack>
  );
}
