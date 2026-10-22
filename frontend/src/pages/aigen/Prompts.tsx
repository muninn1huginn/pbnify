import { Alert, Badge, Button, Card, Code, Group, Loader, Select, Stack, Table, Tabs, Text, Textarea, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Suspense, lazy, useState } from "react";

import { api, post, type AiPromptPreset, type AiPromptVersion } from "../../api";
import { Loading, fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";

const DiffView = lazy(() => import("../../files/editors").then((m) => ({ default: m.DiffView })));

type TestResult = { prompt: string; output: unknown; problems: string[]; usage: { input_tokens: number; output_tokens: number; cost_usd: string } };

/** Admin: prompt presets and their immutable versions. A rollback is a new version with an older text. */
export default function PromptsPage() {
  const presets = useQuery({ queryKey: ["ai-prompts"], queryFn: () => api<AiPromptPreset[]>("/ai-generator/prompts/") });
  const [current, setCurrent] = useState<string | null>(null);
  if (!presets.data) return <Loading />;
  const selected = current ?? String(presets.data[0]?.id ?? "");
  return (
    <Stack>
      <Title order={2}>AI prompts</Title>
      <Text size="sm" c="dimmed">
        Every run records the published version of each prompt when it starts and keeps it to the end. Versions never change: edit by creating a new one, roll back by copying
        an old one.
      </Text>
      <Tabs value={selected} onChange={setCurrent}>
        <Tabs.List>
          {presets.data.map((p) => (
            <Tabs.Tab key={p.id} value={String(p.id)}>
              {p.slug} <Badge size="xs">v{p.published ?? "—"}</Badge>
            </Tabs.Tab>
          ))}
        </Tabs.List>
        {presets.data.map((p) => (
          <Tabs.Panel key={p.id} value={String(p.id)} pt="md">
            {selected === String(p.id) && <PresetPanel preset={p} />}
          </Tabs.Panel>
        ))}
      </Tabs>
    </Stack>
  );
}

function PresetPanel({ preset }: { preset: AiPromptPreset }) {
  const qc = useQueryClient();
  const data = useQuery({
    queryKey: ["ai-prompt", preset.id],
    queryFn: () => api<{ versions: AiPromptVersion[] }>(`/ai-generator/prompts/${preset.id}/versions/`),
  });
  const [open, setOpen] = useState<number | null>(null);
  const [draft, setDraft] = useState<{ from: number; system: string; template: string; changelog: string } | null>(null);
  const [compare, setCompare] = useState<string | null>(null);
  const [test, setTest] = useState<TestResult | null>(null);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["ai-prompt", preset.id] });
    qc.invalidateQueries({ queryKey: ["ai-prompts"] });
  };
  const create = useMutation({
    mutationFn: () => post<AiPromptVersion>(`/ai-generator/prompts/${preset.id}/versions/`, { from_version: draft!.from, system: draft!.system, template: draft!.template, changelog: draft!.changelog }),
    onSuccess: (v) => {
      notifyOk(`Version ${v.number} saved as a draft`);
      setDraft(null);
      setOpen(v.id);
      refresh();
    },
    onError: notifyError,
  });
  const publish = useMutation({
    mutationFn: (id: number) => post<AiPromptVersion>(`/ai-generator/prompts/${preset.id}/versions/${id}/publish/`),
    onSuccess: (v) => {
      notifyOk(`Version ${v.number} published: new runs use it`);
      refresh();
    },
    onError: notifyError,
  });
  const runTest = useMutation({
    mutationFn: (id: number) => post<TestResult>(`/ai-generator/prompts/${preset.id}/test/`, { version: id }),
    onSuccess: setTest,
    onError: notifyError,
  });
  if (!data.data) return <Loading />;
  const versions = data.data.versions;
  const shown = versions.find((v) => v.id === open) ?? versions.find((v) => v.status === "published") ?? versions[0];
  const other = versions.find((v) => String(v.id) === compare);

  return (
    <Stack>
      <Table striped fz="sm">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Version</Table.Th>
            <Table.Th>Status</Table.Th>
            <Table.Th>Changelog</Table.Th>
            <Table.Th>Created</Table.Th>
            <Table.Th>Runs</Table.Th>
            <Table.Th />
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {versions.map((v) => (
            <Table.Tr key={v.id} bg={v.id === shown?.id ? "var(--mantine-color-default-hover)" : undefined}>
              <Table.Td>v{v.number}</Table.Td>
              <Table.Td>
                <Badge color={{ published: "teal", draft: "yellow", retired: "gray" }[v.status]}>{v.status}</Badge>
              </Table.Td>
              <Table.Td>{v.changelog || "—"}</Table.Td>
              <Table.Td>
                {v.created_by ?? "seed"} · {fmtDate(v.created_at)}
              </Table.Td>
              <Table.Td>{v.runs}</Table.Td>
              <Table.Td>
                <Group gap={4} justify="flex-end">
                  <Button size="compact-xs" variant="subtle" onClick={() => setOpen(v.id)}>
                    View
                  </Button>
                  <Button size="compact-xs" variant="subtle" onClick={() => setDraft({ from: v.id, system: v.system, template: v.template, changelog: v.status === "published" ? "" : `Rollback to v${v.number}` })}>
                    New version from this
                  </Button>
                  <Button size="compact-xs" variant="subtle" onClick={() => runTest.mutate(v.id)} loading={runTest.isPending && runTest.variables === v.id}>
                    Test
                  </Button>
                  {v.status !== "published" && (
                    <Button size="compact-xs" variant="light" onClick={() => confirm(`Publish v${v.number}? New runs will use it.`) && publish.mutate(v.id)}>
                      Publish
                    </Button>
                  )}
                </Group>
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>

      {test && (
        <Card withBorder>
          <Group justify="space-between">
            <Title order={6}>Test result</Title>
            <Text size="xs" c="dimmed">
              {test.usage.input_tokens} in / {test.usage.output_tokens} out · ${test.usage.cost_usd} (estimate)
            </Text>
          </Group>
          {test.problems.length > 0 && <Alert color="red">{test.problems.join("; ")}</Alert>}
          <Code block mah={320} style={{ overflow: "auto" }}>
            {JSON.stringify(test.output, null, 2)}
          </Code>
        </Card>
      )}

      {draft ? (
        <Card withBorder>
          <Stack>
            <Title order={6}>New version (from v{versions.find((v) => v.id === draft.from)?.number})</Title>
            <Textarea label="System prompt" autosize minRows={6} maxRows={20} value={draft.system} onChange={(e) => setDraft({ ...draft, system: e.currentTarget.value })} ff="monospace" />
            <Textarea label="Template ({placeholders})" autosize minRows={6} maxRows={20} value={draft.template} onChange={(e) => setDraft({ ...draft, template: e.currentTarget.value })} ff="monospace" />
            <TextInput label="Changelog" value={draft.changelog} onChange={(e) => setDraft({ ...draft, changelog: e.currentTarget.value })} />
            <Group>
              <Button onClick={() => create.mutate()} loading={create.isPending}>
                Save as a draft
              </Button>
              <Button variant="default" onClick={() => setDraft(null)}>
                Discard
              </Button>
            </Group>
          </Stack>
        </Card>
      ) : (
        shown && (
          <Card withBorder>
            <Group justify="space-between">
              <Title order={6}>
                v{shown.number} · <Code>{shown.checksum.slice(0, 12)}</Code>
              </Title>
              <Select
                size="xs"
                w={220}
                placeholder="Compare with…"
                clearable
                data={versions.filter((v) => v.id !== shown.id).map((v) => ({ value: String(v.id), label: `v${v.number} (${v.status})` }))}
                value={compare}
                onChange={setCompare}
              />
            </Group>
            {other ? (
              <Suspense fallback={<Loader />}>
                <DiffView a={`${other.system}\n\n---\n\n${other.template}`} b={`${shown.system}\n\n---\n\n${shown.template}`} language="text" />
              </Suspense>
            ) : (
              <Stack gap="xs" mt="xs">
                <Text size="xs" c="dimmed">
                  System
                </Text>
                <Code block>{shown.system}</Code>
                <Text size="xs" c="dimmed">
                  Template
                </Text>
                <Code block>{shown.template}</Code>
              </Stack>
            )}
          </Card>
        )
      )}
    </Stack>
  );
}
