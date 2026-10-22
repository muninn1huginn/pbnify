import { ActionIcon, Badge, Button, Group, List, NumberInput, Paper, Select, SimpleGrid, Stack, Table, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconCheck, IconPlus, IconSparkles, IconTrash, IconX } from "@tabler/icons-react";
import { useEffect, useState } from "react";

import type { AiKeyword, PageSeo, SeoHeading, SeoQa } from "../../api";
import { notifyOk } from "../../components/notify";
import { BriefFlow, useBrief, useBriefActions, type BriefTarget } from "./Brief";
import { KeywordsEditor } from "./Keywords";

/** The page's SEO: its brief (keywords → Analyze → competitors → structure → terms → FAQ), then its text. */
export function SeoPanel({ pageId, onRegenerate, regenerating, hasContent }: { pageId: number; onRegenerate: () => void; regenerating: boolean; hasContent: boolean }) {
  const target: BriefTarget = { kind: "page", pageId };
  const { data: s } = useBrief<PageSeo>(target);
  const { save, run } = useBriefActions<PageSeo>(target);
  const [keywords, setKeywords] = useState<AiKeyword[]>([]);
  const [words, setWords] = useState<string | number>(0);
  useEffect(() => setKeywords(s?.keywords ?? []), [s?.keywords]);
  useEffect(() => setWords(s?.target_words ?? 0), [s?.target_words]);
  const keywordsChanged = !!s && JSON.stringify(keywords) !== JSON.stringify(s.keywords);

  return (
    <BriefFlow<PageSeo>
      target={target}
      hasText={hasContent}
      ready={keywords.length > 0}
      beforeAnalyze={keywordsChanged ? () => new Promise((ok, fail) => save.mutate({ keywords }, { onSuccess: ok, onError: fail })) : undefined}
      source={<KeywordsEditor value={keywords} onChange={setKeywords} primary disabled={s ? s.state !== "idle" : false} />}
      structure={(r) => (
        <StructureStep
          r={r}
          onSave={(body) => save.mutate(body, { onSuccess: () => notifyOk("Saved") })}
          onGenerate={() => run.mutate({ stage: "structure" })}
          generating={r.state === "structure" || (run.isPending && run.variables?.stage === "structure")}
        />
      )}
      after={(r) => ({
        label: "Text",
        content: (
          <Stack>
            <Group align="flex-end">
              <NumberInput
                label="Length, words"
                description={`0 = the competitors' median (${r.terms_info.median_words ?? "—"})`}
                min={0}
                max={10000}
                value={words}
                onChange={setWords}
                onBlur={() => Number(words) !== r.target_words && save.mutate({ target_words: Number(words) || 0 })}
                w={220}
              />
              <Tooltip label="Approve the structure first" disabled={r.structure_approved}>
                <Button onClick={onRegenerate} loading={regenerating} disabled={!r.structure_approved || r.state !== "idle"}>
                  Generate text
                </Button>
              </Tooltip>
            </Group>
            {r.qa ? <SeoChecks qa={r.qa} /> : <Text c="dimmed">The SEO checks appear once the page has a text.</Text>}
          </Stack>
        ),
      })}
    />
  );
}

/** Generate it with Claude, or build it from the sections the competitors share; approve it before the text. */
function StructureStep({ r, onSave, onGenerate, generating }: { r: PageSeo; onSave: (b: Record<string, unknown>) => void; onGenerate: () => void; generating: boolean }) {
  const [structure, setStructure] = useState<SeoHeading[]>(r.structure);
  const [custom, setCustom] = useState("");
  const [level, setLevel] = useState("2");
  useEffect(() => setStructure(r.structure), [r.structure]);
  const changed = JSON.stringify(structure) !== JSON.stringify(r.structure);
  const missing = new Set(r.missing_sections.map((g) => g.text));
  const add = (h: SeoHeading) =>
    setStructure(structure.length ? [...structure, { ...h, level: Math.max(2, h.level) }] : [{ level: 1, text: r.primary || h.text }, { ...h, level: Math.max(2, h.level) }]);
  return (
    <Stack>
      <Group>
        <Button size="md" leftSection={<IconSparkles size={18} />} loading={generating} onClick={onGenerate} disabled={r.state !== "idle"}>
          {r.structure.length ? "Generate the structure again" : "Generate structure"}
        </Button>
        <Text size="sm" c="dimmed">
          Claude plans the H1–H4 from all the keywords and the competitors' headings. Edit it below, then approve it.
        </Text>
      </Group>
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <div>
          <Text size="sm" fw={600} mb={6}>
            Your structure
          </Text>
          {structure.length ? (
            <StructureEditor value={structure} onChange={setStructure} />
          ) : (
            <Paper withBorder p="md" style={{ borderStyle: "dashed" }}>
              <Text ta="center" size="sm" c="dimmed">
                Generate it, or add sections with + on the right
              </Text>
            </Paper>
          )}
          <Group mt="xs" gap="xs" align="flex-end">
            <Select w={74} data={["2", "3", "4"].map((l) => ({ value: l, label: `H${l}` }))} value={level} onChange={(v) => v && setLevel(v)} allowDeselect={false} />
            <TextInput style={{ flex: 1 }} placeholder="A heading of your own" value={custom} onChange={(e) => setCustom(e.currentTarget.value)} />
            <ActionIcon
              size="lg"
              variant="light"
              disabled={!custom.trim()}
              onClick={() => {
                add({ level: Number(level), text: custom.trim() });
                setCustom("");
              }}
              aria-label="Add the heading"
            >
              <IconPlus size={16} />
            </ActionIcon>
          </Group>
          <Group mt="md">
            {r.structure_approved && !changed ? (
              <>
                <Badge color="teal" size="lg" leftSection={<IconCheck size={12} />}>
                  approved{r.structure_approved_by ? ` by ${r.structure_approved_by}` : ""}
                </Badge>
                <Button size="xs" variant="subtle" color="orange" onClick={() => onSave({ approve_structure: false })}>
                  Withdraw
                </Button>
              </>
            ) : (
              <Button color="teal" disabled={!structure.length} onClick={() => onSave({ structure, approve_structure: true })}>
                {changed ? "Save and approve" : "Approve"}
              </Button>
            )}
          </Group>
        </div>
        <div>
          <Text size="sm" fw={600} mb={6}>
            Sections the competitors share
          </Text>
          <Stack gap={4}>
            {r.groups.slice(0, 15).map((g) => (
              <Group key={g.text} gap="xs" wrap="nowrap" align="flex-start">
                <Badge size="sm" variant="light" color={missing.has(g.text) ? "orange" : "gray"}>
                  H{g.level}
                </Badge>
                <Text size="sm" style={{ flex: 1 }}>
                  {g.text}{" "}
                  <Text span size="xs" c="dimmed">
                    · {g.competitors} competitors{missing.has(g.text) ? " · missing in yours" : ""}
                  </Text>
                </Text>
                <ActionIcon size="sm" variant="subtle" onClick={() => add({ level: g.level, text: g.text })} aria-label="Add">
                  <IconPlus size={14} />
                </ActionIcon>
              </Group>
            ))}
          </Stack>
        </div>
      </SimpleGrid>
    </Stack>
  );
}

function StructureEditor({ value, onChange }: { value: SeoHeading[]; onChange: (s: SeoHeading[]) => void }) {
  const set = (i: number, h: Partial<SeoHeading>) => onChange(value.map((x, n) => (n === i ? { ...x, ...h } : x)));
  const move = (i: number, d: number) => {
    const copy = [...value];
    const [h] = copy.splice(i, 1);
    copy.splice(i + d, 0, h);
    onChange(copy);
  };
  return (
    <Stack gap={4}>
      {value.map((h, i) => (
        <Group key={i} gap={4} wrap="nowrap" pl={(h.level - 1) * 20}>
          <Select size="xs" w={70} data={["1", "2", "3", "4"].map((l) => ({ value: l, label: `H${l}` }))} value={String(h.level)} onChange={(v) => v && set(i, { level: Number(v) })} allowDeselect={false} />
          <TextInput size="xs" value={h.text} onChange={(e) => set(i, { text: e.currentTarget.value })} style={{ flex: 1 }} fw={h.level === 1 ? 700 : undefined} />
          <ActionIcon variant="subtle" size="sm" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Up">
            <IconArrowUp size={14} />
          </ActionIcon>
          <ActionIcon variant="subtle" size="sm" disabled={i === value.length - 1} onClick={() => move(i, 1)} aria-label="Down">
            <IconArrowDown size={14} />
          </ActionIcon>
          <ActionIcon variant="subtle" size="sm" onClick={() => onChange([...value.slice(0, i + 1), { level: Math.max(2, h.level), text: "" }, ...value.slice(i + 1)])} aria-label="Add below">
            <IconPlus size={14} />
          </ActionIcon>
          <ActionIcon variant="subtle" color="red" size="sm" onClick={() => onChange(value.filter((_, n) => n !== i))} aria-label="Remove">
            <IconTrash size={14} />
          </ActionIcon>
        </Group>
      ))}
      <Text size="xs" c="dimmed">
        One H1, first; no level skipped. Empty headings are dropped when saved.
      </Text>
    </Stack>
  );
}

export function SeoChecks({ qa }: { qa: SeoQa }) {
  return (
    <Paper withBorder p="sm">
      <Group justify="space-between" mb="xs">
        <Title order={5}>SEO checks</Title>
        <Badge size="lg" color={qa.score >= 80 ? "teal" : qa.score >= 60 ? "yellow" : "red"}>
          SEO {qa.score}
        </Badge>
      </Group>
      <List size="sm" spacing={2} mb="sm">
        {qa.checks.map((c) => (
          <List.Item key={c.code + c.message} icon={c.ok ? <IconCheck size={14} color="var(--mantine-color-teal-6)" /> : <IconX size={14} color={`var(--mantine-color-${c.level === "error" ? "red" : c.level === "warning" ? "orange" : "gray"}-6)`} />}>
            {c.message}
          </List.Item>
        ))}
      </List>
      <Table striped withTableBorder verticalSpacing={2} fz="xs">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Keyword</Table.Th>
            <Table.Th>Title/H1</Table.Th>
            <Table.Th>Meta</Table.Th>
            <Table.Th>First 100</Table.Th>
            <Table.Th>Headings</Table.Th>
            <Table.Th>URL</Table.Th>
            <Table.Th>Count</Table.Th>
            <Table.Th>Density</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {qa.keywords.map((k) => (
            <Table.Tr key={k.keyword}>
              <Table.Td>
                {k.keyword} {k.primary && <Badge size="xs">primary</Badge>}
              </Table.Td>
              <Table.Td>{yes(k.title)}</Table.Td>
              <Table.Td>{yes(k.meta)}</Table.Td>
              <Table.Td>{yes(k.first_100)}</Table.Td>
              <Table.Td>{k.headings}</Table.Td>
              <Table.Td>{k.slug === null ? "—" : yes(k.slug)}</Table.Td>
              <Table.Td>
                <Badge size="xs" color={k.status === "ok" ? "teal" : k.status === "missing" ? "gray" : "grape"} variant="light">
                  {k.count}
                </Badge>
              </Table.Td>
              <Table.Td>{k.density}%</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      <Text size="xs" c="dimmed" mt={4}>
        {qa.words} words of {qa.target_words} targeted. Advice only: SEO checks never block an approval.
      </Text>
    </Paper>
  );
}

const yes = (v: boolean) => (v ? <IconCheck size={14} color="var(--mantine-color-teal-6)" /> : <IconX size={14} color="var(--mantine-color-gray-5)" />);
