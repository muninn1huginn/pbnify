import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Checkbox,
  Group,
  Loader,
  NumberInput,
  Paper,
  Progress,
  Select,
  SimpleGrid,
  Stack,
  Stepper,
  Table,
  Tabs,
  Text,
  TextInput,
  Textarea,
  ThemeIcon,
  Title,
  Tooltip,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import {
  IconBook,
  IconChartBar,
  IconDownload,
  IconExternalLink,
  IconFileText,
  IconListDetails,
  IconMapPin,
  IconMinus,
  IconPlus,
  IconRuler,
  IconSearch,
  IconTarget,
  IconTrophy,
  IconUsers,
  IconX,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";

import { ApiError, api, post, put, type SeoResearchBase, type SeoTerm } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";
import { money } from "./shared";

/** A site's research (the wizard, before generation) or a page's (its SEO tab). */
export type BriefTarget = { kind: "site"; siteId: number } | { kind: "page"; pageId: number };

const baseUrl = (t: BriefTarget) => (t.kind === "site" ? `/ai-generator/sites/${t.siteId}/research/` : `/ai-generator/pages/${t.pageId}/seo/`);
export const briefKey = (t: BriefTarget) => ["ai-brief", t.kind, t.kind === "site" ? t.siteId : t.pageId];

export function useBrief<T extends SeoResearchBase>(target: BriefTarget) {
  return useQuery({
    queryKey: briefKey(target),
    queryFn: async () => {
      try {
        return await api<T>(baseUrl(target));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null; // a site whose spec is not saved yet
        throw e;
      }
    },
    refetchInterval: (q) => (q.state.data && q.state.data.state !== "idle" ? 2000 : false),
  });
}

/** Saving and the analysis stages, shared by every step. */
export function useBriefActions<T extends SeoResearchBase>(target: BriefTarget) {
  const qc = useQueryClient();
  const store = (d: T) => qc.setQueryData(briefKey(target), d);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => put<T>(baseUrl(target), body),
    onSuccess: store,
    onError: notifyError,
  });
  const run = useMutation({
    mutationFn: async ({ stage, before }: { stage: "analyze" | "competitors" | "structure"; before?: () => Promise<unknown> }) => {
      if (before) await before();
      return post<T>(`${baseUrl(target)}${stage}/`);
    },
    onSuccess: (d) => {
      store(d);
      if (d.error) notifyError(new Error(d.error));
    },
    onError: notifyError,
  });
  return { save, run };
}

const BUSY: Record<string, string> = { serp: "Reading Google's results…", pages: "Reading the competitors' pages…", structure: "Claude is writing the structure…" };

type Extra = { label: string; description: string; content: ReactNode; done?: boolean };

/**
 * The brief, step by step as in Seotica: Source (keywords and the search engine) → URLs (pick competitors from
 * Google's top) → Analysis (their texts) → [Structure] → Keywords (TF-IDF) → FAQ → [Text]. The page's own steps
 * come in through `structure` and `after`.
 */
export function BriefFlow<T extends SeoResearchBase>({
  target,
  source,
  ready,
  beforeAnalyze,
  ensure,
  structure,
  after,
  hasText = false,
}: {
  target: BriefTarget;
  source: ReactNode;
  ready: boolean;
  beforeAnalyze?: () => Promise<unknown>;
  /** Creates what the research belongs to (the wizard saves the site's settings) when it does not exist yet. */
  ensure?: () => Promise<unknown>;
  structure?: (r: T) => ReactNode;
  after?: (r: T) => Extra;
  hasText?: boolean;
}) {
  const brief = useBrief<T>(target);
  const { save, run } = useBriefActions<T>(target);
  const r = brief.data;
  const [active, setActive] = useState(0);
  const busy = !!r && r.state !== "idle";
  const [ensureError, setEnsureError] = useState("");
  const [ensuring, setEnsuring] = useState(false);
  const create = async () => {
    if (!ensure) return;
    setEnsuring(true);
    setEnsureError("");
    try {
      await ensure();
      await brief.refetch();
    } catch (e) {
      setEnsureError(e instanceof Error ? e.message : String(e));
    } finally {
      setEnsuring(false);
    }
  };
  useEffect(() => {
    if (brief.data === null && ensure) void create(); // the site's settings are saved once, on opening the brief
  }, [brief.data === null]); // eslint-disable-line react-hooks/exhaustive-deps

  const analyzeBlock = (
    <Group>
      <Button
        leftSection={<IconSearch size={16} />}
        disabled={!ready || busy || !r || !r.dataforseo}
        loading={run.isPending && run.variables?.stage === "analyze"}
        onClick={() => run.mutate({ stage: "analyze", before: beforeAnalyze }, { onSuccess: (d) => !d.error && setActive(1) })}
      >
        {r?.serp.length ? "Analyze competitors again" : "Analyze competitors"}
      </Button>
      <Text size="xs" c="dimmed">
        {!ready ? "Add keywords (and a country in Market, or a location here) first." : `Google's top ${r?.depth ?? 30} for every keyword, merged without repeated pages.`}
      </Text>
    </Group>
  );
  const notReady =
    r === null ? (
      <Alert color={ensureError ? "red" : "blue"} variant="light" title={ensureError ? "The site's settings could not be saved" : "Saving the site's settings…"}>
        {ensureError ? (
          <Stack gap="xs">
            <Text size="sm">{ensureError}</Text>
            <Text size="sm">Fill in the Basics step (name, topic) and the Market step (country), then come back.</Text>
            <Button size="xs" w="fit-content" onClick={create} loading={ensuring}>
              Try again
            </Button>
          </Stack>
        ) : (
          <Loader size="sm" />
        )}
      </Alert>
    ) : null;

  const steps: Extra[] = [
    {
      label: "Source",
      description: "Keywords & search engine",
      done: !!r?.serp.length,
      content: (
        <Stack>
          {source}
          {r && !r.dataforseo && (
            <Alert color="yellow" variant="light">
              DataForSEO is not set up (Settings → DataForSEO): Google's results cannot be read. The texts are written from the keywords alone.
            </Alert>
          )}
          {notReady}
          {r && <SearchEngine r={r} onSave={(body) => save.mutate(body, { onSuccess: () => notifyOk("Search engine saved") })} disabled={busy} />}
          {analyzeBlock}
        </Stack>
      ),
    },
    {
      label: "URLs",
      description: "Select competitors",
      done: !!r?.competitors.length,
      content: !r?.serp.length ? (
        <Stack>
          {notReady}
          <Text c="dimmed">No competitors yet: Google's results are read for the keywords with this search engine.</Text>
          {r && <SearchEngine r={r} onSave={(body) => save.mutate(body, { onSuccess: () => notifyOk("Search engine saved") })} disabled={busy} />}
          {analyzeBlock}
        </Stack>
      ) : r ? (
        <UrlsStep
          r={r}
          busy={busy}
          onSelect={(selected_urls) => save.mutate({ selected_urls })}
          onAdd={(add_urls) => save.mutate({ add_urls })}
          onAnalyze={(selected) =>
            run.mutate(
              { stage: "competitors", before: () => put(baseUrl(target), { selected_urls: selected }) },
              { onSuccess: (d) => !d.error && setActive(2) },
            )
          }
          analyzing={run.isPending && run.variables?.stage === "competitors"}
        />
      ) : null,
    },
    { label: "Analysis", description: "Analyze content", done: !!r?.terms.length, content: r ? <AnalysisStep r={r} /> : null },
    ...(structure && r ? [{ label: "Structure", description: "Content outline", done: false, content: structure(r) }] : []),
    {
      label: "Keywords",
      description: "TF-IDF terms",
      done: !!r && Object.keys(r.term_plan).length > 0,
      content: r ? <KeywordsStep r={r} hasText={hasText} onSave={(body) => save.mutate(body)} /> : null,
    },
    {
      label: "FAQ",
      description: "People also ask",
      done: !!r?.selected_questions.length,
      content: r ? <FaqStep r={r} onSave={(selected_questions) => save.mutate({ selected_questions }, { onSuccess: () => notifyOk("Questions saved") })} /> : null,
    },
    ...(after && r ? [after(r)] : []),
  ];

  return (
    <Paper withBorder radius="md" style={{ overflow: "hidden" }}>
      <Card bg="var(--mantine-color-blue-light)" radius={0} p="md">
        <Group justify="space-between" mb="sm">
          <Group gap="sm">
            <ThemeIcon variant="light" color="teal" size="lg">
              <IconFileText size={18} />
            </ThemeIcon>
            <div>
              <Title order={5}>{target.kind === "site" ? "SEO brief of the site" : "SEO brief of the page"}</Title>
              <Text size="xs" c="dimmed">
                {r?.keywords.length ?? 0} keywords{r?.location_name ? ` · ${r.location_name}` : ""} · DataForSEO spent {money(r?.cost_usd ?? 0)}
              </Text>
            </div>
          </Group>
          {busy && (
            <Badge leftSection={<Loader size={10} />} variant="light">
              {BUSY[r!.state]}
            </Badge>
          )}
        </Group>
        <Stepper active={active} onStepClick={setActive} size="sm" allowNextStepsSelect>
          {steps.map((s, i) => (
            <Stepper.Step key={s.label} label={s.label} description={s.description} color={s.done || i < active ? "blue" : undefined} />
          ))}
        </Stepper>
      </Card>
      <Stack p="md">
        {brief.isLoading ? <Loader /> : steps[active]?.content}
        <Group justify="space-between" pt="xs" style={{ borderTop: "1px solid var(--mantine-color-default-border)" }}>
          <Text size="sm" c="dimmed">
            Step <b>{active + 1}</b> of <b>{steps.length}</b>
          </Text>
          <Group gap="xs">
            <Button variant="default" size="xs" disabled={active === 0} onClick={() => setActive(active - 1)}>
              Back
            </Button>
            <Button size="xs" disabled={active === steps.length - 1} onClick={() => setActive(active + 1)}>
              Next →
            </Button>
          </Group>
        </Group>
      </Stack>
    </Paper>
  );
}

// --- the search engine ------------------------------------------------------------------------------------

/** Where Google is searched, on the page itself: location (country, region or city), language, device and
 * Google domain. Empty location = the site's first country; empty language = the page's language. */
function SearchEngine({ r, onSave, disabled }: { r: SeoResearchBase; onSave: (body: Record<string, unknown>) => void; disabled: boolean }) {
  const [q, setQ] = useState(r.location_name);
  const [debounced] = useDebouncedValue(q, 300);
  const [location, setLocation] = useState<string | null>(r.location_code ? String(r.location_code) : null);
  const [language, setLanguage] = useState<string | null>(r.language_code || null);
  const [device, setDevice] = useState<string>(r.device);
  const [domain, setDomain] = useState(r.se_domain);
  useEffect(() => {
    setLocation(r.location_code ? String(r.location_code) : null);
    setQ(r.location_name);
    setLanguage(r.language_code || null);
    setDevice(r.device);
    setDomain(r.se_domain);
  }, [r.location_code, r.location_name, r.language_code, r.device, r.se_domain]);
  const found = useQuery({
    queryKey: ["seo-locations", debounced],
    queryFn: () => api<{ code: number; name: string; kind: string; country: string }[]>(`/ai-generator/seo/locations/?q=${encodeURIComponent(debounced)}`),
    enabled: debounced.length >= 2 && debounced !== r.location_name,
  });
  const options = [
    ...(r.location_code ? [{ value: String(r.location_code), label: r.location_name }] : []),
    ...(found.data ?? []).filter((l) => l.code !== r.location_code).map((l) => ({ value: String(l.code), label: `${l.name} (${l.kind})` })),
  ];
  const changed =
    (location ?? "") !== (r.location_code ? String(r.location_code) : "") || (language ?? "") !== r.language_code || device !== r.device || domain !== r.se_domain;
  return (
    <Card withBorder padding="md">
      <Group gap="xs" mb="sm">
        <ThemeIcon variant="light">
          <IconMapPin size={16} />
        </ThemeIcon>
        <div>
          <Text fw={600}>Search engine</Text>
          <Text size="xs" c="dimmed">
            Where Google's results are read: now <b>Google</b> · {r.location_name || "the site's first country (Market)"} ·{" "}
            {r.languages[r.language_code] ?? (r.language_code || "the page's language")} · {r.device}
            {r.se_domain ? ` · ${r.se_domain}` : ""}
          </Text>
        </div>
      </Group>
      <SimpleGrid cols={{ base: 1, sm: 2, md: 5 }}>
        <Select label="Search engine" data={["Google"]} value="Google" disabled />
        <Select
          label="Location"
          placeholder="Start typing a country or city"
          leftSection={<IconMapPin size={16} />}
          searchable
          clearable
          data={options}
          value={location}
          onChange={setLocation}
          searchValue={q}
          onSearchChange={setQ}
          filter={({ options: o }) => o}
          nothingFoundMessage={found.isFetching ? "Searching…" : debounced.length < 2 ? "Type two letters or more" : "Nothing found"}
          disabled={disabled}
        />
        <Select
          label="Language"
          placeholder="the page's language"
          searchable
          clearable
          data={Object.entries(r.languages).map(([value, label]) => ({ value, label: `${label} (${value})` }))}
          value={language}
          onChange={setLanguage}
          disabled={disabled}
        />
        <Select
          label="Device type"
          data={[{ value: "desktop", label: "Desktop" }, { value: "mobile", label: "Mobile" }]}
          value={device}
          onChange={(v) => v && setDevice(v)}
          allowDeselect={false}
          disabled={disabled}
        />
        <TextInput label="Google domain (optional)" placeholder="google.com.ua" value={domain} onChange={(e) => setDomain(e.currentTarget.value.trim())} disabled={disabled} />
      </SimpleGrid>
      <Button
        mt="sm"
        size="xs"
        w="fit-content"
        disabled={!changed || disabled}
        onClick={() => onSave({ location_code: location ? Number(location) : null, language_code: language ?? "", device, se_domain: domain })}
      >
        Save the search engine
      </Button>
    </Card>
  );
}

// --- URLs ---------------------------------------------------------------------------------------------

function UrlsStep({
  r,
  busy,
  onSelect,
  onAdd,
  onAnalyze,
  analyzing,
}: {
  r: SeoResearchBase;
  busy: boolean;
  onSelect: (urls: string[]) => void;
  onAdd: (urls: string[]) => void;
  onAnalyze: (urls: string[]) => void;
  analyzing: boolean;
}) {
  const [selected, setSelected] = useState(r.selected_urls);
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState("");
  useEffect(() => setSelected(r.selected_urls), [r.selected_urls]);
  const read = Object.fromEntries(r.competitors.map((c) => [c.url, c]));
  const shown = r.serp.filter((c) => !q || `${c.url} ${c.title} ${c.description}`.toLowerCase().includes(q.toLowerCase()));
  const max = r.max_competitors;
  const toggle = (url: string, on: boolean) => setSelected(on ? [...selected, url].slice(0, max) : selected.filter((u) => u !== url));
  const changed = JSON.stringify(selected) !== JSON.stringify(r.selected_urls);

  return (
    <Stack>
      <div>
        <Title order={4}>Select competitor URLs</Title>
        <Text size="sm" c="dimmed">
          Choose which competitor pages to analyze (top {r.depth} from the SERP of every keyword, up to {max})
        </Text>
      </div>
      <TextInput leftSection={<IconSearch size={16} />} placeholder="Search URLs…" value={q} onChange={(e) => setQ(e.currentTarget.value)} />
      <Group justify="space-between">
        <Group gap="xs">
          <Button size="xs" variant="outline" onClick={() => setSelected(shown.map((c) => c.url).slice(0, max))}>
            Select all
          </Button>
          <Button size="xs" variant="default" onClick={() => setSelected([])}>
            Deselect all
          </Button>
          <Button size="xs" variant="default" leftSection={<IconTrophy size={14} />} onClick={() => setSelected(r.serp.filter((c) => !c.manual).slice(0, 10).map((c) => c.url))}>
            Select top 10
          </Button>
        </Group>
        <Group gap="xs">
          <Badge size="lg" variant="light">
            {selected.length} of {r.serp.length} selected
          </Badge>
          {busy && (
            <Text size="sm" c="dimmed">
              <Loader size={12} /> Analyzing content…
            </Text>
          )}
        </Group>
      </Group>
      <Table withTableBorder verticalSpacing="sm">
        <Table.Thead>
          <Table.Tr>
            <Table.Th w={40} />
            <Table.Th>URL / title</Table.Th>
            <Table.Th w={90} ta="center">
              Position
            </Table.Th>
            <Table.Th w={120} ta="right">
              Word count
            </Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {shown.map((c) => {
            const page = read[c.url];
            const top10 = c.keywords.filter((k) => k.position <= 10).length;
            return (
              <Table.Tr key={c.url} bg={page?.error ? "var(--mantine-color-red-light)" : selected.includes(c.url) ? "var(--mantine-color-blue-light)" : undefined}>
                <Table.Td>
                  <Checkbox checked={selected.includes(c.url)} disabled={!selected.includes(c.url) && selected.length >= max} onChange={(e) => toggle(c.url, e.currentTarget.checked)} />
                </Table.Td>
                <Table.Td>
                  <Text fw={600} size="sm">
                    {c.title || c.domain}
                  </Text>
                  <Group gap={6} wrap="nowrap">
                    {c.manual ? (
                      <Badge size="sm" color="grape" variant="light">
                        added by you
                      </Badge>
                    ) : (
                      <Tooltip label={c.keywords.map((k) => `${k.keyword}: #${k.position}`).join(" · ")}>
                        <Badge size="sm" color="teal" variant="light">
                          {top10} of {r.keywords.length} kw in top 10
                        </Badge>
                      </Tooltip>
                    )}
                    <Anchor href={c.url} target="_blank" rel="noreferrer noopener" size="xs" lineClamp={1}>
                      {c.url} <IconExternalLink size={12} />
                    </Anchor>
                  </Group>
                  {c.description && (
                    <Text size="xs" c="dimmed" lineClamp={2}>
                      {c.description}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td ta="center">{c.position ? <Badge variant="light" color="teal">{c.position}</Badge> : "—"}</Table.Td>
                <Table.Td ta="right">
                  {page ? (
                    page.error ? (
                      <Tooltip label={page.error}>
                        <Text c="red" size="sm">
                          <IconX size={12} /> Failed
                        </Text>
                      </Tooltip>
                    ) : (
                      <Text size="sm">
                        <b>{page.words.toLocaleString()}</b> words
                      </Text>
                    )
                  ) : (
                    "—"
                  )}
                </Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
      <Group align="flex-end">
        <Textarea
          label="Add your own competitor URLs"
          description="One per line; they are always kept in this list"
          autosize
          minRows={1}
          style={{ flex: 1 }}
          value={adding}
          onChange={(e) => setAdding(e.currentTarget.value)}
        />
        <Button
          variant="light"
          disabled={!adding.trim()}
          onClick={() => {
            onAdd(adding.split("\n").map((u) => u.trim()).filter(Boolean));
            setAdding("");
          }}
        >
          Add URLs
        </Button>
      </Group>
      <Group>
        <Button onClick={() => onAnalyze(selected)} loading={analyzing} disabled={busy || !selected.length}>
          Analyze the selected
        </Button>
        <Button variant="default" disabled={!changed} onClick={() => onSelect(selected)}>
          Save the selection
        </Button>
      </Group>
    </Stack>
  );
}

// --- Analysis -----------------------------------------------------------------------------------------------

function StatCard({ icon, color, label, value, hint }: { icon: ReactNode; color: string; label: string; value: ReactNode; hint?: string }) {
  return (
    <Card withBorder padding="md">
      <Group gap="xs" mb={6}>
        <ThemeIcon variant="light" color={color}>
          {icon}
        </ThemeIcon>
        <Text size="sm" c="dimmed">
          {label}
        </Text>
      </Group>
      <Text fz={28} fw={700} lh={1.1}>
        {value}
      </Text>
      {hint && (
        <Text size="xs" c="dimmed">
          {hint}
        </Text>
      )}
    </Card>
  );
}

const avg = (xs: number[]) => (xs.length ? Math.round(xs.reduce((a, b) => a + b, 0) / xs.length) : 0);

function AnalysisStep({ r }: { r: SeoResearchBase }) {
  const ok = r.competitors.filter((c) => !c.error && c.words);
  const p = r.progress;
  const pct = p.total ? Math.round((p.done / p.total) * 100) : 0;
  const running = r.state === "pages";
  if (!r.competitors.length && !running) return <Text c="dimmed">Pick competitors on the URLs step and run “Analyze the selected”.</Text>;
  const readability = ok.map((c) => c.stats.readability).filter((x): x is number => typeof x === "number");
  return (
    <Stack>
      <div>
        <Title order={4}>Competitor content analysis</Title>
        <Text size="sm" c="dimmed">
          The selected pages: length, readability, how they target the keywords, what they are built of
        </Text>
      </div>
      {(running || p.failed > 0) && (
        <Card withBorder bg="var(--mantine-color-blue-light)">
          <Group justify="space-between">
            <Group gap="xs">
              {running && <Loader size="sm" />}
              <div>
                <Text fw={600}>{running ? "Analysis in progress" : "Analysis finished"}</Text>
                <Text size="sm" c="dimmed">
                  Reading the pages, then TF-IDF and the structure targets
                </Text>
              </div>
            </Group>
            <Text fz={28} fw={700} c="blue">
              {pct}%
            </Text>
          </Group>
          <Progress value={pct} mt="sm" animated={running} />
          <Text size="sm" mt={6} c="blue">
            Analyzed: <b>{p.done - p.failed}</b> | Failed: <b>{p.failed}</b>
          </Text>
        </Card>
      )}
      <SimpleGrid cols={{ base: 2, md: 4 }}>
        <StatCard
          icon={<IconListDetails size={16} />}
          color="grape"
          label="Recommended words"
          value={(r.targets.words?.median ?? 0).toLocaleString()}
          hint={r.targets.words ? `${r.targets.words.range[0].toLocaleString()}–${r.targets.words.range[1].toLocaleString()}` : undefined}
        />
        <StatCard icon={<IconBook size={16} />} color="teal" label="Avg. readability" value={readability.length ? avg(readability) : "—"} hint="Flesch, 0–100 (higher = easier)" />
        <StatCard icon={<IconFileText size={16} />} color="pink" label="Pages analyzed" value={ok.length} />
        <StatCard icon={<IconRuler size={16} />} color="orange" label="Avg. words" value={avg(ok.map((c) => c.words)).toLocaleString()} />
      </SimpleGrid>
      <Card withBorder padding={0}>
        <Group p="sm" gap="xs">
          <IconUsers size={18} />
          <Text fw={600}>Detailed competitor analysis</Text>
        </Group>
        <Table striped verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Website</Table.Th>
              <Table.Th ta="right">Words</Table.Th>
              <Table.Th ta="right">Readability</Table.Th>
              <Table.Th ta="right">Grade level</Table.Th>
              <Table.Th ta="right">
                <Tooltip label="How fully the page targets your keywords: title, H1, headings, text">
                  <span>SEO score</span>
                </Tooltip>
              </Table.Th>
              <Table.Th ta="right">H2 / H3</Table.Th>
              <Table.Th ta="right">Images</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {r.competitors.map((c) => (
              <Table.Tr key={c.url} c={c.error ? "dimmed" : undefined}>
                <Table.Td>
                  <Anchor href={c.url} target="_blank" rel="noreferrer noopener" size="sm" fw={600} c={c.error ? "dimmed" : undefined}>
                    {c.title || "No title"} <IconExternalLink size={12} />
                  </Anchor>
                  <Text size="xs" c="dimmed">
                    {c.domain}
                    {c.error && ` · ${c.error}`}
                  </Text>
                </Table.Td>
                <Table.Td ta="right">{c.error ? "—" : c.words.toLocaleString()}</Table.Td>
                <Table.Td ta="right" c="blue">
                  {c.stats.readability ?? "—"}
                </Table.Td>
                <Table.Td ta="right">{c.stats.grade != null ? `Grade ${c.stats.grade}` : "N/A"}</Table.Td>
                <Table.Td ta="right">{c.error ? "—" : `${c.seo_score}%`}</Table.Td>
                <Table.Td ta="right">{c.error ? "—" : `${c.stats.h2 ?? 0} / ${c.stats.h3 ?? 0}`}</Table.Td>
                <Table.Td ta="right">{c.error ? "—" : c.stats.images ?? 0}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Card>
    </Stack>
  );
}

// --- Keywords: TF-IDF -----------------------------------------------------------------------------------------

const PRIORITY: Record<string, [string, string]> = { must: ["Must use", "red"], should: ["Should use", "orange"], lsi: ["LSI", "grape"] };
const STATUS_COLOR: Record<string, string> = { missing: "red", too_few: "orange", in_range: "teal", too_many: "grape" };

/** In range = the planned (or written) count sits in the term's range; MUST counts double. */
function planScore(rows: SeoTerm[]) {
  let total = 0;
  let got = 0;
  for (const t of rows) {
    const w = t.weight * (t.importance === "must" ? 2 : 1);
    total += w;
    if (t.status === "in_range") got += w;
    else if (t.status === "too_few") got += (w * t.count) / Math.max(t.range[0], 1);
    else if (t.status === "too_many") got += w * 0.6;
  }
  return total ? Math.round((100 * got) / total) : 0;
}

function KeywordsStep({ r, hasText, onSave }: { r: SeoResearchBase; hasText: boolean; onSave: (body: Record<string, unknown>) => void }) {
  const [plan, setPlan] = useState(r.term_plan);
  const [priority, setPriority] = useState<string | null>("all");
  const [usage, setUsage] = useState<string | null>("all");
  const [length, setLength] = useState<string | null>("all");
  const [q, setQ] = useState("");
  useEffect(() => setPlan(r.term_plan), [r.term_plan]);
  const excluded = new Set(r.excluded_terms);
  const n = r.terms_info.competitors ?? r.docs.length;
  const ownWords = new Set(r.keywords.flatMap((k) => k.keyword.toLowerCase().split(/\s+/)));
  const rows = useMemo(
    () =>
      r.terms.map((t) => {
        const count = hasText ? t.count : plan[t.key] ?? 0;
        const status = count === 0 ? "missing" : count < t.range[0] ? "too_few" : count > t.range[1] ? "too_many" : "in_range";
        return { ...t, count, status } as SeoTerm;
      }),
    [r.terms, plan, hasText],
  );
  const live = rows.filter((t) => !excluded.has(t.key));
  const shown = live.filter(
    (t) =>
      (priority === "all" || t.importance === priority) &&
      (usage === "all" || (usage === "high" ? t.coverage >= 0.75 : usage === "mid" ? t.coverage >= 0.5 && t.coverage < 0.75 : t.coverage < 0.5)) &&
      (length === "all" || String(t.n) === length) &&
      (!q || t.term.includes(q.toLowerCase())),
  );
  const consensus = live.filter((t) => t.coverage >= 0.5).slice(0, 30);
  const changed = JSON.stringify(plan) !== JSON.stringify(r.term_plan);
  const setCount = (key: string, v: number) => setPlan({ ...plan, [key]: Math.max(0, Math.min(500, v)) });
  const exportCsv = () => {
    const lines = [["keyword", "priority", "tfidf", "percentile", "competitors", "typical", "range", "your usage"].join(",")];
    for (const t of shown) lines.push([`"${t.term}"`, t.importance, t.tfidf, t.percentile, `${t.df}/${n}`, t.typical, `${t.range[0]}-${t.range[1]}`, t.count].join(","));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    a.download = "tf-idf.csv";
    a.click();
  };
  if (!r.terms.length) return <Text c="dimmed">The terms appear once the selected competitors are analyzed.</Text>;
  const tg = r.targets;
  return (
    <Stack>
      <div>
        <Title order={4}>Keyword optimization</Title>
        <Text size="sm" c="dimmed">
          TF-IDF of the competitors' pages: the terms, how many of them use each, and how often to use it in this text
        </Text>
      </div>
      <SimpleGrid cols={{ base: 2, md: 4 }}>
        <StatCard icon={<IconSearch size={16} />} color="grape" label="Total keywords" value={live.length} hint={`${r.excluded_terms.length} excluded`} />
        <StatCard
          icon={<IconTarget size={16} />}
          color="teal"
          label="MUST terms"
          value={`${live.filter((t) => t.importance === "must" && t.count > 0).length}/${live.filter((t) => t.importance === "must").length}`}
          hint={hasText ? "used in the text" : "planned"}
        />
        <StatCard icon={<IconUsers size={16} />} color="orange" label="Avg. competitor usage" value={`${Math.round((100 * live.reduce((a, t) => a + t.coverage, 0)) / Math.max(live.length, 1))}%`} />
        <StatCard
          icon={<IconChartBar size={16} />}
          color="blue"
          label={hasText ? "Text score" : "Keyword plan score"}
          value={`${planScore(live)}%`}
        />
      </SimpleGrid>
      <Progress value={planScore(live)} size="sm" />

      <Tabs defaultValue="keywords">
        <Tabs.List>
          <Tabs.Tab value="keywords">
            Keywords <Badge size="xs" variant="light">{live.length}</Badge>
          </Tabs.Tab>
          <Tabs.Tab value="insights">Insights</Tabs.Tab>
          <Tabs.Tab value="groups">Phrase groups</Tabs.Tab>
          <Tabs.Tab value="map">Keyword map</Tabs.Tab>
        </Tabs.List>

        <Tabs.Panel value="keywords" pt="md">
          <Stack>
            {tg.pages ? (
              <div>
                <Group justify="space-between" mb={6}>
                  <Text fw={600}>Content structure targets</Text>
                  <Text size="xs" c="dimmed">
                    Median of {tg.pages} competitors · range = middle 50%
                  </Text>
                </Group>
                <SimpleGrid cols={{ base: 3, md: 7 }} spacing="xs">
                  {(
                    [
                      ["Words", tg.words],
                      ["H2 headings", tg.h2],
                      ["H3 headings", tg.h3],
                      ["Paragraphs", tg.paragraphs],
                      ["Images", tg.images],
                      ["Lists", tg.lists],
                      ["Tables", tg.tables],
                    ] as const
                  ).map(([label, v]) => (
                    <Card key={label} withBorder padding="xs">
                      <Text size="xs" c="dimmed">
                        {label}
                      </Text>
                      <Text fw={700} fz="lg">
                        {v?.median.toLocaleString() ?? "—"}
                      </Text>
                      <Text size="xs" c="dimmed">
                        {v ? `${v.range[0].toLocaleString()}–${v.range[1].toLocaleString()}` : ""}
                      </Text>
                    </Card>
                  ))}
                </SimpleGrid>
                <Text size="xs" c="dimmed" mt={4}>
                  Tables on {tg.tables_on}/{tg.pages} pages · lists on {tg.lists_on}/{tg.pages} · FAQ section on {tg.faq_on}/{tg.pages}
                  {tg.faq_on ? ` (median ${tg.faq_questions} questions)` : ""}
                </Text>
              </div>
            ) : null}
            {consensus.length > 0 && (
              <div>
                <Group justify="space-between" mb={6}>
                  <Text fw={600}>Consensus keywords (used by most competitors)</Text>
                  <Text size="xs" c="dimmed">
                    Terms at least half of the analysed pages use
                  </Text>
                </Group>
                <Group gap={6}>
                  {consensus.map((t) => (
                    <Badge key={t.key} variant="light" tt="none" size="lg">
                      {t.term} {t.df}/{n}
                    </Badge>
                  ))}
                </Group>
              </div>
            )}
            <Group grow>
              <Select data={[{ value: "all", label: "All keywords" }, { value: "must", label: "Must use" }, { value: "should", label: "Should use" }, { value: "lsi", label: "LSI" }]} value={priority} onChange={setPriority} allowDeselect={false} />
              <Select data={[{ value: "all", label: "All usage levels" }, { value: "high", label: "75%+ of competitors" }, { value: "mid", label: "50–75%" }, { value: "low", label: "under 50%" }]} value={usage} onChange={setUsage} allowDeselect={false} />
              <Select data={[{ value: "all", label: "All lengths" }, { value: "1", label: "1 word" }, { value: "2", label: "2 words" }, { value: "3", label: "3 words" }]} value={length} onChange={setLength} allowDeselect={false} />
              <TextInput leftSection={<IconSearch size={16} />} placeholder="Search keywords…" value={q} onChange={(e) => setQ(e.currentTarget.value)} />
              <Button variant="outline" leftSection={<IconDownload size={16} />} onClick={exportCsv}>
                Export
              </Button>
            </Group>
            <Table withTableBorder verticalSpacing="xs">
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Keyword</Table.Th>
                  <Table.Th>Priority</Table.Th>
                  <Table.Th>TF-IDF</Table.Th>
                  <Table.Th>Percentile</Table.Th>
                  <Table.Th>Competitors</Table.Th>
                  <Table.Th ta="center">Target uses</Table.Th>
                  <Table.Th ta="center">{hasText ? "In the text" : "Your usage"}</Table.Th>
                  <Table.Th w={36} />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {shown.map((t) => (
                  <Table.Tr key={t.key}>
                    <Table.Td fw={500}>{t.term}</Table.Td>
                    <Table.Td>
                      <Group gap={4}>
                        <Badge size="sm" variant="light" color={PRIORITY[t.importance][1]}>
                          {PRIORITY[t.importance][0]}
                        </Badge>
                        {t.term.split(" ").some((w) => ownWords.has(w)) && (
                          <Badge size="sm" variant="light" color="blue">
                            ☆ Cluster
                          </Badge>
                        )}
                      </Group>
                    </Table.Td>
                    <Table.Td>
                      <Text size="sm">{t.tfidf.toFixed(4)}</Text>
                      <Progress value={Math.min(100, (t.tfidf / (r.terms[0]?.tfidf || 1)) * 100)} size={3} w={60} />
                    </Table.Td>
                    <Table.Td c="blue">P{t.percentile}</Table.Td>
                    <Table.Td>
                      <Text size="sm" ta="center">
                        {t.df} / {n}
                      </Text>
                      <Progress value={t.coverage * 100} size="sm" w={110} />
                    </Table.Td>
                    <Table.Td ta="center">
                      <Badge variant="light">{t.typical}x</Badge>
                      <Text size="xs" c="dimmed">
                        {t.range[0]}–{t.range[1]}x
                      </Text>
                    </Table.Td>
                    <Table.Td>
                      {hasText ? (
                        <Badge color={STATUS_COLOR[t.status]} variant="light">
                          {t.count} · {t.status.replace("_", " ")}
                        </Badge>
                      ) : (
                        <Group gap={2} wrap="nowrap" justify="center">
                          <ActionIcon variant="default" size="sm" onClick={() => setCount(t.key, t.count - 1)} aria-label="Less">
                            <IconMinus size={12} />
                          </ActionIcon>
                          <NumberInput size="xs" w={56} hideControls min={0} max={500} value={t.count} onChange={(v) => setCount(t.key, Number(v) || 0)} styles={{ input: { textAlign: "center" } }} />
                          <ActionIcon variant="default" size="sm" onClick={() => setCount(t.key, t.count + 1)} aria-label="More">
                            <IconPlus size={12} />
                          </ActionIcon>
                        </Group>
                      )}
                    </Table.Td>
                    <Table.Td>
                      <Tooltip label="Leave out of the brief">
                        <ActionIcon variant="subtle" color="gray" onClick={() => onSave({ excluded_terms: [...r.excluded_terms, t.key] })} aria-label="Exclude">
                          <IconX size={14} />
                        </ActionIcon>
                      </Tooltip>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
            <Group>
              {!hasText && (
                <>
                  <Button disabled={!changed} onClick={() => onSave({ term_plan: plan })}>
                    Save the plan
                  </Button>
                  <Button variant="default" onClick={() => setPlan(Object.fromEntries(live.filter((t) => t.importance !== "lsi").map((t) => [t.key, t.typical])))}>
                    Plan the typical counts
                  </Button>
                </>
              )}
              {r.excluded_terms.length > 0 && (
                <Button variant="subtle" onClick={() => onSave({ excluded_terms: [] })}>
                  Bring back {r.excluded_terms.length} excluded
                </Button>
              )}
            </Group>
            <Text size="xs" c="dimmed">
              The planned counts go to Claude as “about N times” (0 = avoid); terms without a plan go with their range. Excluded terms are left out. Ranges are for{" "}
              {r.terms_info.median_words?.toLocaleString()} words at the site level and for the page's own target on a page.
            </Text>
          </Stack>
        </Tabs.Panel>

        <Tabs.Panel value="insights" pt="md">
          <Insights r={r} rows={live} />
        </Tabs.Panel>
        <Tabs.Panel value="groups" pt="md">
          <PhraseGroups rows={live} n={n} />
        </Tabs.Panel>
        <Tabs.Panel value="map" pt="md">
          <KeywordMap r={r} rows={live} />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

function Insights({ r, rows }: { r: SeoResearchBase; rows: SeoTerm[] }) {
  const tg = r.targets;
  const must = rows.filter((t) => t.importance === "must");
  const ideas = [
    tg.words && `Write about ${tg.words.median.toLocaleString()} words: the middle half of the competitors write ${tg.words.range[0].toLocaleString()}–${tg.words.range[1].toLocaleString()}.`,
    tg.h2 && `Plan ${tg.h2.median} H2 sections and ${tg.h3?.median ?? 0} H3 subsections.`,
    tg.pages && tg.faq_on && tg.faq_on * 2 >= tg.pages ? `Add an FAQ: ${tg.faq_on} of ${tg.pages} competitors have one (about ${tg.faq_questions} questions).` : null,
    tg.pages && tg.tables_on && tg.tables_on * 2 >= tg.pages ? `Use a table: ${tg.tables_on} of ${tg.pages} pages compare in tables.` : null,
    tg.pages && tg.lists_on ? `Lists on ${tg.lists_on} of ${tg.pages} pages (about ${tg.lists?.median ?? 0} each).` : null,
    must.length ? `${must.length} terms are used by 60%+ of the competitors: ${must.slice(0, 8).map((t) => t.term).join(", ")}${must.length > 8 ? "…" : ""}.` : null,
    r.groups.length ? `The most shared sections: ${r.groups.slice(0, 5).map((g) => `“${g.text}” (${g.competitors})`).join(", ")}.` : null,
  ].filter(Boolean);
  return (
    <Stack gap="xs">
      {ideas.map((i) => (
        <Alert key={i as string} variant="light" color="blue" icon={<IconTarget size={16} />}>
          {i}
        </Alert>
      ))}
    </Stack>
  );
}

/** Terms that share a word, grouped under it ("hair": "hair mask", "dry hair", "hair oil"). */
function PhraseGroups({ rows, n }: { rows: SeoTerm[]; n: number }) {
  const groups = useMemo(() => {
    const by: Record<string, SeoTerm[]> = {};
    for (const t of rows.filter((x) => x.n > 1)) for (const w of t.key.split(" ")) (by[w] ??= []).push(t);
    return Object.entries(by)
      .filter(([, ts]) => ts.length >= 2)
      .sort((a, b) => b[1].length - a[1].length)
      .slice(0, 12)
      .map(([w, ts]) => ({ head: rows.find((t) => t.key === w)?.term ?? ts[0].term.split(" ").find((x) => x.startsWith(w.slice(0, 4))) ?? w, ts }));
  }, [rows]);
  if (!groups.length) return <Text c="dimmed">No phrase groups yet.</Text>;
  return (
    <SimpleGrid cols={{ base: 1, md: 2 }}>
      {groups.map((g) => (
        <Card key={g.head} withBorder padding="sm">
          <Text fw={600} mb={6}>
            {g.head} <Badge size="xs">{g.ts.length}</Badge>
          </Text>
          <Group gap={4}>
            {g.ts.map((t) => (
              <Badge key={t.key} variant="light" tt="none">
                {t.term} {t.df}/{n}
              </Badge>
            ))}
          </Group>
        </Card>
      ))}
    </SimpleGrid>
  );
}

/** Which competitor uses which term, and how often. */
function KeywordMap({ r, rows }: { r: SeoResearchBase; rows: SeoTerm[] }) {
  const docs = r.docs.map((u) => r.competitors.find((c) => c.url === u)?.domain ?? u);
  const top = rows.slice(0, 30);
  const max = Math.max(1, ...top.flatMap((t) => t.counts ?? []));
  return (
    <Table.ScrollContainer minWidth={600}>
      <Table withTableBorder fz="xs" verticalSpacing={4}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Term</Table.Th>
            {docs.map((d, i) => (
              <Table.Th key={i} ta="center" style={{ writingMode: "vertical-rl", transform: "rotate(180deg)", height: 110 }}>
                {d}
              </Table.Th>
            ))}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {top.map((t) => (
            <Table.Tr key={t.key}>
              <Table.Td fw={500}>{t.term}</Table.Td>
              {(t.counts ?? []).map((c, i) => (
                <Table.Td key={i} ta="center" style={{ background: c ? `rgba(34, 139, 230, ${0.12 + (0.6 * c) / max})` : undefined }}>
                  {c || ""}
                </Table.Td>
              ))}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

// --- FAQ ---------------------------------------------------------------------------------------------------

function FaqStep({ r, onSave }: { r: SeoResearchBase; onSave: (q: string[]) => void }) {
  const [questions, setQuestions] = useState(r.selected_questions);
  useEffect(() => setQuestions(r.selected_questions), [r.selected_questions]);
  if (!r.questions.length) return <Text c="dimmed">People also ask questions appear after “Analyze competitors”.</Text>;
  return (
    <Stack>
      <div>
        <Title order={4}>FAQ: People also ask</Title>
        <Text size="sm" c="dimmed">
          The questions Google shows for the keywords; the chosen ones get an FAQ block with answers{r.targets.faq_on ? ` (FAQ on ${r.targets.faq_on}/${r.targets.pages} competitors)` : ""}
        </Text>
      </div>
      <Stack gap={6}>
        {r.questions.map((q) => (
          <Fragment key={q.question}>
            <Checkbox
              label={
                <Group gap={4}>
                  {q.question}
                  {q.keywords.map((k) => (
                    <Badge key={k} size="xs" variant="outline" tt="none">
                      {k}
                    </Badge>
                  ))}
                </Group>
              }
              checked={questions.includes(q.question)}
              onChange={(e) => setQuestions(e.currentTarget.checked ? [...questions, q.question] : questions.filter((x) => x !== q.question))}
            />
          </Fragment>
        ))}
      </Stack>
      <Button w="fit-content" disabled={JSON.stringify(questions) === JSON.stringify(r.selected_questions)} onClick={() => onSave(questions)}>
        Save the questions
      </Button>
    </Stack>
  );
}
