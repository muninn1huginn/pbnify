import { ActionIcon, Alert, Badge, Button, Card, Group, List, NumberInput, Paper, ScrollArea, Select, SimpleGrid, Stack, Table, Text, TextInput, Title, Tooltip, UnstyledButton } from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconCheck, IconChevronDown, IconChevronRight, IconHierarchy, IconListNumbers, IconPlus, IconSparkles, IconStar, IconTrash, IconX } from "@tabler/icons-react";
import { useEffect, useState } from "react";

import type { AiKeyword, PageSeo, SeoHeading, SeoQa } from "../../api";
import { notifyOk } from "../../components/notify";
import { BriefFlow, useBrief, useBriefActions, type BriefTarget } from "./Brief";
import { KeywordsEditor } from "./Keywords";

/** The page's SEO: the same brief as the site's (Source → URLs → Analysis → Keywords → FAQ) plus its Structure,
 * then the text written from all of it and the checks of that text. */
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
      source={
        <Stack gap="xs">
          <KeywordsEditor value={keywords} onChange={setKeywords} primary disabled={s ? s.state !== "idle" : false} />
          <Button size="xs" variant="default" w="fit-content" disabled={!keywordsChanged} onClick={() => save.mutate({ keywords }, { onSuccess: () => notifyOk("Keywords saved") })}>
            Save keywords
          </Button>
        </Stack>
      }
      structure={(r) => (
        <StructureStep
          r={r}
          onSave={(body) => save.mutate(body, { onSuccess: () => notifyOk("Saved") })}
          onGenerate={() => run.mutate({ stage: "structure" })}
          generating={run.isPending && run.variables?.stage === "structure"}
        />
      )}
      after={(r) => ({
        label: "Text",
        description: "Write & check",
        done: !!r.qa,
        content: (
          <Stack>
            <Group align="flex-end">
              <NumberInput
                label="Target length, words"
                description={`0 = the competitors' median (${r.terms_info.median_words ?? "—"})`}
                min={0}
                max={10000}
                value={words}
                onChange={setWords}
                w={240}
              />
              <Button variant="default" disabled={Number(words) === r.target_words} onClick={() => save.mutate({ target_words: Number(words) || 0 })}>
                Save
              </Button>
            </Group>
            <Group>
              <Tooltip label="Approve the structure first" disabled={r.structure_approved}>
                <Button onClick={onRegenerate} loading={regenerating} disabled={!r.structure_approved || r.state !== "idle"}>
                  Generate text
                </Button>
              </Tooltip>
              <Text size="xs" c="dimmed">
                A new revision from all the keywords, the approved structure, the planned terms, {r.target_words_effective} words and the FAQ. Review and approve it as usual.
              </Text>
            </Group>
            {r.qa ? <SeoChecks qa={r.qa} /> : <Text c="dimmed">The SEO checks appear once the page has a text.</Text>}
          </Stack>
        ),
      })}
    />
  );
}

/** As in Seotica: the competitors' structures and the sections they share on the left, yours on the right. */
function StructureStep({ r, onSave, onGenerate, generating }: { r: PageSeo; onSave: (b: Record<string, unknown>) => void; onGenerate: () => void; generating: boolean }) {
  const [structure, setStructure] = useState<SeoHeading[]>(r.structure);
  const [open, setOpen] = useState<string | null>(null);
  const [custom, setCustom] = useState("");
  const [level, setLevel] = useState("2");
  useEffect(() => setStructure(r.structure), [r.structure]);
  const changed = JSON.stringify(structure) !== JSON.stringify(r.structure);
  const add = (h: SeoHeading) => {
    if (!structure.length && h.level !== 1) setStructure([{ level: 1, text: r.primary || h.text }, { ...h, level: Math.max(2, h.level) }]);
    else setStructure([...structure, { ...h, level: structure.length ? Math.max(2, h.level) : 1 }]);
  };
  const ok = r.competitors.filter((c) => !c.error);
  return (
    <Stack>
      <div>
        <Title order={4}>Build the content structure</Title>
        <Text size="sm" c="dimmed">
          From the competitors' headings and Claude's plan; approved, it is what the text is written to
        </Text>
      </div>
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Card withBorder>
          <Group gap="xs" mb="sm">
            <IconHierarchy size={18} color="var(--mantine-color-pink-6)" />
            <Text fw={600}>Competitor structures</Text>
          </Group>
          <ScrollArea.Autosize mah={420}>
            <Stack gap={6}>
              {ok.map((c) => (
                <Paper key={c.url} withBorder p={6}>
                  <UnstyledButton w="100%" onClick={() => setOpen(open === c.url ? null : c.url)}>
                    <Group justify="space-between">
                      <Group gap={4}>
                        {open === c.url ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                        <Text size="sm">{c.domain}</Text>
                      </Group>
                      <Badge variant="light" color="gray">
                        {c.headings.length} headings
                      </Badge>
                    </Group>
                  </UnstyledButton>
                  {open === c.url &&
                    c.headings.map((h, i) => (
                      <Group key={i} gap={4} pl={(h.level - 1) * 12} wrap="nowrap">
                        <Badge size="xs" variant="light" color="yellow">
                          H{h.level}
                        </Badge>
                        <Text size="xs" style={{ flex: 1 }}>
                          {h.text}
                        </Text>
                        <ActionIcon size="xs" variant="subtle" onClick={() => add(h)} aria-label="Add">
                          <IconPlus size={12} />
                        </ActionIcon>
                      </Group>
                    ))}
                </Paper>
              ))}
            </Stack>
          </ScrollArea.Autosize>
          {r.groups.length > 0 && (
            <>
              <Group gap={4} mt="md" mb={6}>
                <IconSparkles size={16} color="var(--mantine-color-violet-6)" />
                <Text size="sm" fw={600} c="dimmed">
                  SUGGESTED STRUCTURE (sections the competitors share)
                </Text>
              </Group>
              <ScrollArea.Autosize mah={360}>
                <Stack gap={6}>
                  {r.groups.map((g) => (
                    <Group key={g.text} wrap="nowrap" align="flex-start" gap="xs">
                      <Badge size="sm" variant="light" color="yellow">
                        H{g.level}
                      </Badge>
                      <div style={{ flex: 1 }}>
                        <Text size="sm">{g.text}</Text>
                        <Text size="xs" c="dimmed">
                          {g.competitors} competitors{g.also.length ? ` · also: ${g.also.join("; ")}` : ""}
                        </Text>
                      </div>
                      <ActionIcon size="sm" variant="subtle" onClick={() => add({ level: g.level, text: g.text })} aria-label="Add">
                        <IconPlus size={14} />
                      </ActionIcon>
                    </Group>
                  ))}
                </Stack>
              </ScrollArea.Autosize>
            </>
          )}
        </Card>
        <Card withBorder>
          <Group justify="space-between" mb="sm">
            <Group gap="xs">
              <IconListNumbers size={18} color="var(--mantine-color-blue-6)" />
              <Text fw={600}>Your content structure</Text>
            </Group>
            <Badge variant="light">{structure.length} sections</Badge>
          </Group>
          {structure.length ? (
            <StructureEditor value={structure} onChange={setStructure} />
          ) : (
            <Paper withBorder p="lg" style={{ borderStyle: "dashed" }}>
              <Text ta="center" c="dimmed" size="sm">
                Add headings with + on the left, write your own below, or let Claude plan it
              </Text>
            </Paper>
          )}
          <Group mt="sm" align="flex-end" gap="xs">
            <Select w={80} data={["1", "2", "3", "4"].map((l) => ({ value: l, label: `H${l}` }))} value={level} onChange={(v) => v && setLevel(v)} allowDeselect={false} />
            <TextInput style={{ flex: 1 }} placeholder="A heading of your own" value={custom} onChange={(e) => setCustom(e.currentTarget.value)} />
            <Button
              leftSection={<IconPlus size={14} />}
              disabled={!custom.trim()}
              onClick={() => {
                add({ level: Number(level), text: custom.trim() });
                setCustom("");
              }}
            >
              Add custom heading
            </Button>
          </Group>
          <Button mt="sm" variant="light" leftSection={<IconSparkles size={14} />} loading={generating} onClick={onGenerate} disabled={!ok.length || r.state !== "idle"}>
            {r.structure.length ? "Plan again with Claude" : "Plan with Claude"}
          </Button>
          {r.missing_sections.length > 0 && (
            <>
              <Group gap={4} mt="md" mb={6}>
                <IconStar size={16} />
                <Text size="sm" fw={600} c="dimmed">
                  RECOMMENDED SECTIONS
                </Text>
              </Group>
              <Stack gap={6}>
                {r.missing_sections.slice(0, 8).map((g) => (
                  <Alert key={g.text} color="yellow" variant="light" p="xs">
                    <Group justify="space-between" wrap="nowrap">
                      <Text size="sm">
                        Missing: <b>{g.text}</b> <Text span size="xs" c="dimmed">({g.competitors} competitors)</Text>
                      </Text>
                      <Button size="xs" variant="white" onClick={() => add({ level: g.level, text: g.text })}>
                        Add
                      </Button>
                    </Group>
                  </Alert>
                ))}
              </Stack>
            </>
          )}
          <Group mt="md">
            <Button variant="default" disabled={!changed} onClick={() => onSave({ structure })}>
              Save
            </Button>
            {r.structure_approved && !changed ? (
              <>
                <Badge color="teal" leftSection={<IconCheck size={12} />}>
                  {r.structure_approved_by ? `approved by ${r.structure_approved_by}` : "approved"}
                </Badge>
                <Button size="xs" variant="subtle" color="orange" onClick={() => onSave({ approve_structure: false })}>
                  Withdraw approval
                </Button>
              </>
            ) : (
              <Button color="teal" disabled={!structure.length} onClick={() => onSave({ structure, approve_structure: true })}>
                {changed ? "Save and approve" : "Approve"}
              </Button>
            )}
          </Group>
        </Card>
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
