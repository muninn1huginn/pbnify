import { Alert, Anchor, Badge, Button, Card, Checkbox, Group, Loader, Select, SimpleGrid, Stack, Table, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconExternalLink, IconMapPin, IconSearch } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";

import { ApiError, api, post, put, type SeoResearchBase } from "../../api";
import { notifyError } from "../../components/notify";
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
        if (e instanceof ApiError && e.status === 404) return null; // a site whose settings are not saved yet
        throw e;
      }
    },
    refetchInterval: (q) => (q.state.data && q.state.data.state !== "idle" ? 2000 : false),
  });
}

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

function Section({ n, title, hint, children, right }: { n: number; title: string; hint?: string; children: ReactNode; right?: ReactNode }) {
  return (
    <Card withBorder padding="md">
      <Group justify="space-between" mb="sm" align="flex-start">
        <div>
          <Title order={5}>
            {n}. {title}
          </Title>
          {hint && (
            <Text size="xs" c="dimmed">
              {hint}
            </Text>
          )}
        </div>
        {right}
      </Group>
      {children}
    </Card>
  );
}

/**
 * The SEO brief on one page, top to bottom: keywords and where Google is searched → one "Analyze" (results,
 * word counts, the competitors picked, their terms, the FAQ questions) → [the page's structure] → terms → FAQ →
 * [the page's text]. Everything is chosen automatically; the operator only changes what they disagree with.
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
  only,
}: {
  target: BriefTarget;
  source: ReactNode;
  ready: boolean;
  beforeAnalyze?: () => Promise<unknown>;
  /** Creates what the research belongs to (the wizard saves the site's settings) when it does not exist yet. */
  ensure?: () => Promise<unknown>;
  structure?: (r: T) => ReactNode;
  after?: (r: T) => { label: string; content: ReactNode };
  hasText?: boolean;
  /** "research": keywords, competitors, FAQ; "outline": the structure and the terms the text is written to.
   * Both when not given. */
  only?: "research" | "outline";
}) {
  const research = only !== "outline";
  const outline = only !== "research";
  const brief = useBrief<T>(target);
  const { save, run } = useBriefActions<T>(target);
  const r = brief.data;
  const busy = !!r && r.state !== "idle";
  const [ensureError, setEnsureError] = useState("");
  const create = async () => {
    if (!ensure) return;
    setEnsureError("");
    try {
      await ensure();
      await brief.refetch();
    } catch (e) {
      setEnsureError(e instanceof Error ? e.message : String(e));
    }
  };
  useEffect(() => {
    if (brief.data === null && ensure) void create(); // the site's settings are saved once, on opening the brief
  }, [brief.data === null]); // eslint-disable-line react-hooks/exhaustive-deps

  if (brief.isLoading) return <Loader />;
  if (r === null && only === "outline")
    return (
      <Text c="dimmed" size="sm">
        Nothing yet: analyze the keywords in Keywords first; the structure and the terms come from the competitors found there.
      </Text>
    );
  if (r === null || r === undefined)
    return ensureError ? (
      <Alert color="red" variant="light" title="The site's settings could not be saved">
        <Text size="sm">{ensureError}</Text>
        <Text size="sm">Fill in Basics (name, topic) and Market (country), then come back.</Text>
        <Button size="xs" mt="xs" onClick={create}>
          Try again
        </Button>
      </Alert>
    ) : (
      <Loader />
    );

  const status =
    r.state === "serp"
      ? "Reading Google's results…"
      : r.state === "pages"
        ? `Reading the pages… ${r.serp.filter((c) => c.words !== undefined).length || r.progress.done} of ${r.serp.length || r.progress.total}`
        : r.state === "structure"
          ? "Claude is writing the structure…"
          : "";
  let n = 0;
  if (only === "outline" && !r.terms.length && !r.groups.length)
    return (
      <Text c="dimmed" size="sm">
        Nothing yet: analyze the keywords in Keywords first; the structure and the terms come from the competitors found there.
      </Text>
    );
  return (
    <Stack>
      {research && (
      <Section n={++n} title="Keywords and search engine" hint="Google's top for every keyword, in this place and language">
        <Stack>
          {source}
          <SearchEngine r={r} onSave={(body) => save.mutate(body)} disabled={busy} />
          {!r.dataforseo && (
            <Alert color="yellow" variant="light">
              DataForSEO is not set up (Settings → DataForSEO): competitors cannot be read; the texts are written from the keywords alone.
            </Alert>
          )}
          <Group>
            <Button
              leftSection={busy ? <Loader size={14} color="white" /> : <IconSearch size={16} />}
              disabled={!ready || busy || !r.dataforseo}
              onClick={() => run.mutate({ stage: "analyze", before: beforeAnalyze })}
            >
              {r.serp.length ? "Analyze again" : "Analyze"}
            </Button>
            <Text size="sm" c={busy ? "blue" : "dimmed"}>
              {status ||
                (ready
                  ? "Reads Google's results, picks the competitors, counts their terms and picks the FAQ questions — all at once."
                  : "Add keywords first.")}
            </Text>
            <Text size="xs" c="dimmed" ml="auto">
              DataForSEO: {money(r.cost_usd)}
            </Text>
          </Group>
        </Stack>
      </Section>
      )}

      {research && r.serp.length > 0 && (
        <Section n={++n} title="Competitors" hint={`Google's top ${r.depth}; the first ${r.max_competitors} that are real texts are picked — untick or tick to change`}>
          <Competitors
            r={r}
            busy={busy}
            onUpdate={(selected) => run.mutate({ stage: "competitors", before: () => put(baseUrl(target), { selected_urls: selected }) })}
            onAdd={(add_urls) => save.mutate({ add_urls })}
          />
        </Section>
      )}

      {!outline ? null : structure && r.competitors.length > 0 ? (
        <Section n={++n} title="Structure" hint="H1–H4 the text is written to">
          {structure(r)}
        </Section>
      ) : (
        !structure &&
        r.groups.length > 0 && (
          <Section n={++n} title="Structure" hint="Written for every page after the plan; the run stops so you approve each one before the texts">
            <Text size="sm" mb={6}>
              What the competitors cover (their shared sections):
            </Text>
            <Group gap={6}>
              {r.groups.slice(0, 12).map((g) => (
                <Badge key={g.text} variant="light" tt="none" size="lg">
                  H{g.level} {g.text} · {g.competitors}
                </Badge>
              ))}
            </Group>
          </Section>
        )
      )}

      {outline && r.terms.length > 0 && (
        <Section n={++n} title="Terms (TF-IDF)" hint="Counted from the competitors; the long phrases (3–5 words) first. Claude gets the first 40 with their typical count, and the text is checked against them">
          <Terms r={r} hasText={hasText} />
        </Section>
      )}

      {research && r.questions.length > 0 && (
        <Section n={++n} title="FAQ" hint="People also ask; the most shared are ticked — the text answers the ticked ones">
          <Stack gap={6}>
            {r.questions.map((q) => (
              <Checkbox
                key={q.question}
                label={q.question}
                checked={r.selected_questions.includes(q.question)}
                disabled={busy}
                onChange={(e) =>
                  save.mutate({
                    selected_questions: e.currentTarget.checked ? [...r.selected_questions, q.question] : r.selected_questions.filter((x) => x !== q.question),
                  })
                }
              />
            ))}
          </Stack>
        </Section>
      )}

      {after &&
        (() => {
          const a = after(r);
          return (
            <Section n={++n} title={a.label}>
              {a.content}
            </Section>
          );
        })()}
    </Stack>
  );
}

/** Location, language and device in one row, saved as they change. */
function SearchEngine({ r, onSave, disabled }: { r: SeoResearchBase; onSave: (body: Record<string, unknown>) => void; disabled: boolean }) {
  const [q, setQ] = useState(r.location_name);
  const [debounced] = useDebouncedValue(q, 300);
  const [domain, setDomain] = useState(r.se_domain);
  useEffect(() => setQ(r.location_name), [r.location_name]);
  useEffect(() => setDomain(r.se_domain), [r.se_domain]);
  const found = useQuery({
    queryKey: ["seo-locations", debounced],
    queryFn: () => api<{ code: number; name: string; kind: string }[]>(`/ai-generator/seo/locations/?q=${encodeURIComponent(debounced)}`),
    enabled: debounced.length >= 2 && debounced !== r.location_name,
  });
  const options = [
    ...(r.location_code ? [{ value: String(r.location_code), label: r.location_name }] : []),
    ...(found.data ?? []).filter((l) => l.code !== r.location_code).map((l) => ({ value: String(l.code), label: `${l.name} (${l.kind})` })),
  ];
  return (
    <SimpleGrid cols={{ base: 1, sm: 2, md: 4 }}>
      <Select
        label="Location"
        placeholder="The site's country — or type a city"
        leftSection={<IconMapPin size={16} />}
        searchable
        clearable
        data={options}
        value={r.location_code ? String(r.location_code) : null}
        onChange={(v) => onSave({ location_code: v ? Number(v) : null })}
        searchValue={q}
        onSearchChange={setQ}
        filter={({ options: o }) => o}
        nothingFoundMessage={found.isFetching ? "Searching…" : "Type a country or a city"}
        disabled={disabled}
      />
      <Select
        label="Language"
        placeholder="The page's language"
        searchable
        clearable
        data={Object.entries(r.languages).map(([value, label]) => ({ value, label }))}
        value={r.language_code || null}
        onChange={(v) => onSave({ language_code: v ?? "" })}
        disabled={disabled}
      />
      <Select
        label="Device"
        data={[
          { value: "desktop", label: "Desktop" },
          { value: "mobile", label: "Mobile" },
        ]}
        value={r.device}
        onChange={(v) => v && onSave({ device: v })}
        allowDeselect={false}
        disabled={disabled}
      />
      <TextInput
        label="Google domain"
        placeholder="optional, google.com.ua"
        value={domain}
        onChange={(e) => setDomain(e.currentTarget.value.trim())}
        onBlur={() => domain !== r.se_domain && onSave({ se_domain: domain })}
        disabled={disabled}
      />
    </SimpleGrid>
  );
}

function Competitors({ r, busy, onUpdate, onAdd }: { r: SeoResearchBase; busy: boolean; onUpdate: (urls: string[]) => void; onAdd: (urls: string[]) => void }) {
  const [selected, setSelected] = useState(r.selected_urls);
  const [adding, setAdding] = useState("");
  useEffect(() => setSelected(r.selected_urls), [r.selected_urls]);
  const read = Object.fromEntries(r.competitors.map((c) => [c.url, c]));
  const changed = JSON.stringify([...selected].sort()) !== JSON.stringify([...r.selected_urls].sort());
  const max = r.max_competitors;
  return (
    <Stack gap="xs">
      <Table verticalSpacing={6} highlightOnHover>
        <Table.Thead>
          <Table.Tr>
            <Table.Th w={36} />
            <Table.Th>Page</Table.Th>
            <Table.Th w={70} ta="center">
              Position
            </Table.Th>
            <Table.Th w={110} ta="right">
              Words
            </Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {r.serp.map((c) => {
            const words = read[c.url]?.words ?? c.words;
            const error = read[c.url]?.error || c.error;
            const on = selected.includes(c.url);
            return (
              <Table.Tr key={c.url} c={error ? "dimmed" : undefined}>
                <Table.Td>
                  <Checkbox
                    checked={on}
                    disabled={busy || (!on && selected.length >= max)}
                    onChange={(e) => setSelected(e.currentTarget.checked ? [...selected, c.url] : selected.filter((u) => u !== c.url))}
                  />
                </Table.Td>
                <Table.Td>
                  <Text size="sm" fw={500} lineClamp={1}>
                    {c.title || c.domain}
                  </Text>
                  <Anchor href={c.url} target="_blank" rel="noreferrer noopener" size="xs" c="dimmed">
                    {c.domain} <IconExternalLink size={11} />
                  </Anchor>
                  {c.keywords.length > 1 && (
                    <Text span size="xs" c="teal" ml={6}>
                      found for {c.keywords.length} keywords
                    </Text>
                  )}
                </Table.Td>
                <Table.Td ta="center">{c.position ?? (c.manual ? "yours" : "—")}</Table.Td>
                <Table.Td ta="right">
                  {error ? (
                    <Tooltip label={error}>
                      <Text size="xs" c="red">
                        can't read
                      </Text>
                    </Tooltip>
                  ) : words !== undefined ? (
                    <Text size="sm">{words.toLocaleString()}</Text>
                  ) : busy ? (
                    <Loader size={12} />
                  ) : (
                    "—"
                  )}
                </Table.Td>
              </Table.Tr>
            );
          })}
        </Table.Tbody>
      </Table>
      <Group>
        <Badge variant="light" size="lg">
          {selected.length} of {max} picked
        </Badge>
        {changed && (
          <Button size="xs" onClick={() => onUpdate(selected)} disabled={busy || !selected.length}>
            Update the analysis
          </Button>
        )}
        <TextInput size="xs" placeholder="Add a competitor URL" value={adding} onChange={(e) => setAdding(e.currentTarget.value)} style={{ flex: 1, maxWidth: 360 }} ml="auto" />
        <Button
          size="xs"
          variant="default"
          disabled={!adding.trim() || busy}
          onClick={() => {
            onAdd([adding.trim()]);
            setAdding("");
          }}
        >
          Add
        </Button>
      </Group>
    </Stack>
  );
}

const PRIORITY: Record<string, [string, string]> = { must: ["must", "red"], should: ["should", "orange"], lsi: ["optional", "gray"] };
const STATUS_COLOR: Record<string, string> = { missing: "red", too_few: "orange", in_range: "teal", too_many: "grape" };

function Terms({ r, hasText }: { r: SeoResearchBase; hasText: boolean }) {
  const [all, setAll] = useState(false);
  const n = r.terms_info.competitors ?? 0;
  const tg = r.targets;
  const rows = r.terms.filter((t) => !r.excluded_terms.includes(t.key));
  const shown = all ? rows : rows.slice(0, 20);
  const target = (label: string, v?: { median: number; range: [number, number] }) =>
    v ? (
      <Badge key={label} variant="outline" tt="none" size="lg">
        {label}: {v.median.toLocaleString()}{" "}
        <Text span size="xs" c="dimmed">
          ({v.range[0]}–{v.range[1]})
        </Text>
      </Badge>
    ) : null;
  return (
    <Stack gap="xs">
      {tg.pages ? (
        <Group gap={6}>
          {target("words", tg.words)}
          {target("H2", tg.h2)}
          {target("H3", tg.h3)}
          {target("lists", tg.lists)}
          {target("tables", tg.tables)}
          {target("images", tg.images)}
          {tg.faq_on ? (
            <Badge variant="outline" tt="none" size="lg">
              FAQ on {tg.faq_on}/{tg.pages}
            </Badge>
          ) : null}
        </Group>
      ) : null}
      <Table verticalSpacing={4} striped>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Term</Table.Th>
            <Table.Th ta="center">Words</Table.Th>
            <Table.Th>Priority</Table.Th>
            <Table.Th ta="center">Competitors</Table.Th>
            <Table.Th ta="center">Use</Table.Th>
            {hasText && <Table.Th ta="center">In the text</Table.Th>}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {shown.map((t) => (
            <Table.Tr key={t.key}>
              <Table.Td>{t.term}</Table.Td>
              <Table.Td ta="center">
                <Badge size="sm" variant={t.n >= 3 ? "filled" : "light"} color={t.n >= 3 ? "blue" : "gray"} circle>
                  {t.n}
                </Badge>
              </Table.Td>
              <Table.Td>
                <Badge size="sm" variant="light" color={PRIORITY[t.importance][1]}>
                  {PRIORITY[t.importance][0]}
                </Badge>
              </Table.Td>
              <Table.Td ta="center">
                {t.df}/{n}
              </Table.Td>
              <Table.Td ta="center">
                ≈{r.term_plan[t.key] ?? t.typical}{" "}
                <Text span size="xs" c="dimmed">
                  ({t.range[0]}–{t.range[1]})
                </Text>
              </Table.Td>
              {hasText && (
                <Table.Td ta="center">
                  <Badge size="sm" variant="light" color={STATUS_COLOR[t.status]}>
                    {t.count}
                  </Badge>
                </Table.Td>
              )}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      {rows.length > 20 && (
        <Anchor component="button" size="xs" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${rows.length}`}
        </Anchor>
      )}
    </Stack>
  );
}
