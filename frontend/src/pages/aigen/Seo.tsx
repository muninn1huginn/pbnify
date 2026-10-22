import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  List,
  Loader,
  NumberInput,
  Paper,
  Progress,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
  Tooltip,
} from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconCheck, IconPlus, IconTrash, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useState, type ReactNode } from "react";

import { api, post, put, type AiKeyword, type PageSeo, type SeoHeading, type SeoQa, type SeoTerm } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";
import { KeywordsEditor } from "./Keywords";
import { money } from "./shared";

const BUSY: Record<string, string> = { serp: "Reading Google's results…", pages: "Reading the competitors' pages…", structure: "Claude is writing the structure…" };
const STATUS_COLOR: Record<string, string> = { missing: "red", too_few: "orange", in_range: "teal", too_many: "grape" };
const IMPORTANCE_COLOR: Record<string, string> = { must: "red", should: "orange", lsi: "blue" };

export function usePageSeo(pageId: number) {
  return useQuery({
    queryKey: ["ai-seo", pageId],
    queryFn: () => api<PageSeo>(`/ai-generator/pages/${pageId}/seo/`),
    refetchInterval: (q) => (q.state.data && q.state.data.state !== "idle" ? 2500 : false),
  });
}

function Step({ n, title, done, children, right }: { n: number; title: string; done?: boolean; children: ReactNode; right?: ReactNode }) {
  return (
    <Paper withBorder p="sm">
      <Group justify="space-between" mb="xs">
        <Group gap="xs">
          <Badge circle color={done ? "teal" : "gray"}>
            {n}
          </Badge>
          <Title order={5}>{title}</Title>
        </Group>
        {right}
      </Group>
      {children}
    </Paper>
  );
}

/** The page's SEO, in the order it is done: keywords → competitors → terms → structure → FAQ → text → checks. */
export function SeoPanel({ pageId, onRegenerate, regenerating, hasContent }: { pageId: number; onRegenerate: () => void; regenerating: boolean; hasContent: boolean }) {
  const qc = useQueryClient();
  const seo = usePageSeo(pageId);
  const s = seo.data;
  const [keywords, setKeywords] = useState<AiKeyword[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [structure, setStructure] = useState<SeoHeading[]>([]);
  const [questions, setQuestions] = useState<string[]>([]);
  const [target, setTarget] = useState<string | number>(0);
  useEffect(() => {
    if (!s) return;
    setKeywords(s.keywords);
    setSelected(s.selected_urls);
    setStructure(s.structure);
    setQuestions(s.selected_questions);
    setTarget(s.target_words);
  }, [s?.keywords, s?.selected_urls, s?.structure, s?.selected_questions, s?.target_words]); // eslint-disable-line react-hooks/exhaustive-deps

  const store = (d: PageSeo) => qc.setQueryData(["ai-seo", pageId], d);
  const update = useMutation({
    mutationFn: (body: Record<string, unknown>) => put<PageSeo>(`/ai-generator/pages/${pageId}/seo/`, body),
    onSuccess: (d) => (store(d), notifyOk("Saved")),
    onError: notifyError,
  });
  const run = useMutation({
    mutationFn: async ({ stage, before }: { stage: "analyze" | "competitors" | "structure"; before?: Record<string, unknown> }) => {
      if (before) await put<PageSeo>(`/ai-generator/pages/${pageId}/seo/`, before);
      return post<PageSeo>(`/ai-generator/pages/${pageId}/seo/${stage}/`);
    },
    onSuccess: (d) => {
      store(d);
      if (d.error) notifyError(new Error(d.error));
    },
    onError: notifyError,
  });

  if (!s) return <Loader />;
  const busy = s.state !== "idle";
  const keywordsChanged = JSON.stringify(keywords) !== JSON.stringify(s.keywords);
  const structureChanged = JSON.stringify(structure) !== JSON.stringify(s.structure);

  return (
    <Stack>
      {busy && (
        <Alert color="blue" variant="light" icon={<Loader size="xs" />}>
          {BUSY[s.state]}
        </Alert>
      )}
      {s.error && <Alert color="red">{s.error}</Alert>}
      {!s.dataforseo && (
        <Alert color="yellow" variant="light">
          DataForSEO is not set up: an admin adds the API login in Settings → DataForSEO. Keywords, the structure and the checks work without it.
        </Alert>
      )}

      <Step n={1} title="Keywords" done={s.keywords.length > 0}>
        <KeywordsEditor value={keywords} onChange={setKeywords} primary disabled={busy} />
        <Group mt="xs">
          <Button size="xs" onClick={() => update.mutate({ keywords })} disabled={!keywordsChanged || busy} loading={update.isPending}>
            Save keywords
          </Button>
          <Button
            size="xs"
            variant="light"
            disabled={busy || !keywords.length || !s.dataforseo}
            loading={run.isPending && run.variables?.stage === "analyze"}
            onClick={() => run.mutate({ stage: "analyze", before: keywordsChanged ? { keywords } : undefined })}
          >
            Analyze competitors
          </Button>
          <Text size="xs" c="dimmed">
            Google's top 10 for every keyword, merged; DataForSEO spent on this page: {money(s.cost_usd)}
          </Text>
        </Group>
      </Step>

      {s.serp.length > 0 && (
        <Step
          n={2}
          title={`Competitors (${selected.length} of up to ${s.max_competitors} selected)`}
          done={s.competitors.length > 0}
          right={
            <Button
              size="xs"
              disabled={busy || !selected.length}
              loading={run.isPending && run.variables?.stage === "competitors"}
              onClick={() => run.mutate({ stage: "competitors", before: { selected_urls: selected } })}
            >
              Analyze the selected
            </Button>
          }
        >
          <CompetitorTable seo={s} selected={selected} onSelect={setSelected} />
        </Step>
      )}

      {s.terms.length > 0 && (
        <Step n={3} title="Terms (TF-IDF of the selected competitors)" done>
          <Group align="end" mb="xs">
            <NumberInput
              size="xs"
              label="Target length, words"
              description={`0 = the competitors' median (${s.terms_info.median_words ?? "—"})`}
              min={0}
              max={10000}
              value={target}
              onChange={setTarget}
              w={220}
            />
            <Button size="xs" variant="light" disabled={Number(target) === s.target_words} onClick={() => update.mutate({ target_words: Number(target) || 0 })}>
              Save
            </Button>
            {s.term_score !== null && <Badge size="lg" color={s.term_score >= 60 ? "teal" : "orange"}>terms in range {s.term_score}%</Badge>}
          </Group>
          <TermsTable terms={s.terms} hasContent={hasContent} />
          <Text size="xs" c="dimmed" mt={4}>
            {s.terms_info.competitors} competitors; ranges are for {s.target_words_effective} words. MUST: used by 60%+ of them, SHOULD: 35%+. Background IDF over{" "}
            {s.terms_info.background || 0} other pages{(s.terms_info.background ?? 0) < 25 ? " (too few yet: not used)" : ""}. Claude gets them as suggestions, never as a quota.
          </Text>
        </Step>
      )}

      {s.competitors.length > 0 && (
        <Step
          n={4}
          title="Structure H1–H4"
          done={s.structure_approved}
          right={
            <Button size="xs" variant="light" disabled={busy} loading={run.isPending && run.variables?.stage === "structure"} onClick={() => run.mutate({ stage: "structure" })}>
              {s.structure.length ? "Generate again" : "Generate structure"}
            </Button>
          }
        >
          {structure.length ? (
            <>
              <StructureEditor value={structure} onChange={setStructure} />
              <Group mt="xs">
                <Button size="xs" variant="default" disabled={!structureChanged || busy} onClick={() => update.mutate({ structure })}>
                  Save
                </Button>
                {s.structure_approved && !structureChanged ? (
                  <>
                    <Badge color="teal" leftSection={<IconCheck size={12} />}>
                      {s.structure_approved_by ? `approved by ${s.structure_approved_by}` : "approved automatically for the first draft"}
                    </Badge>
                    <Button size="xs" variant="subtle" color="orange" onClick={() => update.mutate({ approve_structure: false })}>
                      Withdraw approval
                    </Button>
                  </>
                ) : (
                  <Button size="xs" color="teal" disabled={busy} onClick={() => update.mutate({ structure, approve_structure: true })}>
                    {structureChanged ? "Save and approve" : "Approve"}
                  </Button>
                )}
              </Group>
            </>
          ) : (
            <Text size="sm" c="dimmed">
              Claude plans one H1–H4 structure from all the keywords and the selected competitors' headings. Then edit it and approve it.
            </Text>
          )}
        </Step>
      )}

      {s.questions.length > 0 && (
        <Step n={5} title="FAQ: People also ask" done={s.selected_questions.length > 0}>
          <Stack gap={4}>
            {s.questions.map((q) => (
              <Checkbox
                key={q.question}
                label={
                  <Group gap={4}>
                    {q.question}
                    {q.keywords.map((k) => (
                      <Badge key={k} size="xs" variant="outline">
                        {k}
                      </Badge>
                    ))}
                  </Group>
                }
                checked={questions.includes(q.question)}
                onChange={(e) => setQuestions(e.currentTarget.checked ? [...questions, q.question] : questions.filter((x) => x !== q.question))}
              />
            ))}
          </Stack>
          <Button mt="xs" size="xs" variant="default" disabled={JSON.stringify(questions) === JSON.stringify(s.selected_questions)} onClick={() => update.mutate({ selected_questions: questions })}>
            Save the questions
          </Button>
        </Step>
      )}

      <Step n={6} title="Text" done={!!s.qa}>
        <Group>
          <Tooltip label="Approve the structure first" disabled={s.structure_approved}>
            <Button onClick={onRegenerate} loading={regenerating} disabled={!s.structure_approved || busy || structureChanged}>
              Generate text
            </Button>
          </Tooltip>
          <Text size="xs" c="dimmed">
            A new revision with all the keywords, the approved structure, the terms, the target length and the FAQ. Review, edit and approve it as usual.
          </Text>
        </Group>
      </Step>

      {s.qa && <SeoChecks qa={s.qa} />}
    </Stack>
  );
}

type SerpView = Pick<PageSeo, "serp" | "competitors" | "max_competitors">;

export function CompetitorTable({ seo, selected, onSelect }: { seo: SerpView; selected: string[]; onSelect: (u: string[]) => void }) {
  const read = Object.fromEntries(seo.competitors.map((c) => [c.url, c]));
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Table striped withTableBorder verticalSpacing={4} fz="sm">
      <Table.Thead>
        <Table.Tr>
          <Table.Th w={30} />
          <Table.Th>Page</Table.Th>
          <Table.Th w={60}>Best</Table.Th>
          <Table.Th>Found for</Table.Th>
          <Table.Th w={90}>Words</Table.Th>
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {seo.serp.map((c) => {
          const page = read[c.url];
          const checked = selected.includes(c.url);
          return (
            <Fragment key={c.url}>
              <Table.Tr>
                <Table.Td>
                  <Checkbox
                    size="xs"
                    checked={checked}
                    disabled={!checked && selected.length >= seo.max_competitors}
                    onChange={(e) => onSelect(e.currentTarget.checked ? [...selected, c.url] : selected.filter((u) => u !== c.url))}
                  />
                </Table.Td>
                <Table.Td>
                  <Anchor href={c.url} target="_blank" rel="noreferrer noopener" size="sm">
                    {c.domain}
                  </Anchor>
                  <Text size="xs" c="dimmed" lineClamp={1}>
                    {c.title}
                  </Text>
                  {page?.h1 && (
                    <Anchor component="button" size="xs" onClick={() => setOpen(open === c.url ? null : c.url)}>
                      H1: {page.h1} · {page.headings.length} headings
                    </Anchor>
                  )}
                </Table.Td>
                <Table.Td>#{c.position}</Table.Td>
                <Table.Td>
                  <Group gap={4}>
                    {c.keywords.map((k) => (
                      <Badge key={k.keyword} size="xs" variant="light">
                        {k.keyword} #{k.position}
                      </Badge>
                    ))}
                  </Group>
                </Table.Td>
                <Table.Td>{page ? page.error ? <Badge color="red" size="xs" title={page.error}>failed</Badge> : page.words : "—"}</Table.Td>
              </Table.Tr>
              {open === c.url && page && (
                <Table.Tr>
                  <Table.Td colSpan={5}>
                    {page.headings.map((h, i) => (
                      <Text key={i} size="xs" pl={(h.level - 1) * 16}>
                        <b>H{h.level}</b> {h.text}
                      </Text>
                    ))}
                  </Table.Td>
                </Table.Tr>
              )}
            </Fragment>
          );
        })}
      </Table.Tbody>
    </Table>
  );
}

export function TermsTable({ terms, hasContent }: { terms: SeoTerm[]; hasContent: boolean }) {
  const [all, setAll] = useState(false);
  const shown = all ? terms : terms.slice(0, 25);
  return (
    <>
      <Table striped withTableBorder verticalSpacing={2} fz="sm">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Term</Table.Th>
            <Table.Th w={80}>Type</Table.Th>
            <Table.Th w={120}>Competitors</Table.Th>
            <Table.Th w={90}>Range</Table.Th>
            <Table.Th w={110}>In our text</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {shown.map((t) => (
            <Table.Tr key={t.key}>
              <Table.Td>{t.term}</Table.Td>
              <Table.Td>
                <Badge size="xs" color={IMPORTANCE_COLOR[t.importance]} variant="light">
                  {t.importance}
                </Badge>
              </Table.Td>
              <Table.Td>
                <Tooltip label={`Used by ${t.df}; ${t.avg} times on average where used`}>
                  <Progress value={t.coverage * 100} size="sm" />
                </Tooltip>
              </Table.Td>
              <Table.Td>
                {t.range[0]}–{t.range[1]}
              </Table.Td>
              <Table.Td>
                {hasContent ? (
                  <Badge size="sm" color={STATUS_COLOR[t.status]} variant="light">
                    {t.count} · {t.status.replace("_", " ")}
                  </Badge>
                ) : (
                  "—"
                )}
              </Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      {terms.length > 25 && (
        <Anchor component="button" size="xs" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${terms.length}`}
        </Anchor>
      )}
    </>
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
