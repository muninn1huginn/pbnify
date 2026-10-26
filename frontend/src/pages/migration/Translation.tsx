/** Translation of a migration (stage 3): the languages, the mode, the glossary, what it would cost before anything is
 * sent, and a page's segments to review and correct. Translated segments go into the Translation Memory: nothing is
 * paid for twice, and a correction reaches every page with the same text at the next build. */
import { Alert, Badge, Button, Card, Group, Modal, SegmentedControl, Select, Stack, Switch, Table, TagsInput, Text, Textarea, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, patch, post, type Migration, type MigrationEstimate, type MigrationPageRow, type MigrationSegment } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";

/** "term => translation" a line; a term alone is kept as it is (a brand, a product name). */
function parseGlossary(text: string) {
  return text
    .split("\n")
    .map((l) => l.split(/\t|\s*=>\s*/))
    .filter((p) => p[0].trim())
    .map(([term, ...rest]) => ({ term: term.trim(), translation: rest.join(" ").trim() }));
}

function Review({ m, onClose }: { m: Migration; onClose: () => void }) {
  const qc = useQueryClient();
  const [lang, setLang] = useState(m.target_langs[0]);
  const [page, setPage] = useState<string | null>(null);
  const [editing, setEditing] = useState<{ source: string; target: string } | null>(null);
  const pages = useQuery({ queryKey: ["migration-pages", m.site, "saved"], queryFn: () => api<{ results: MigrationPageRow[] }>(`/sites/${m.site}/migration/pages/?status=saved`) });
  const key = ["migration-translation", m.site, page, lang];
  const rows = useQuery({
    queryKey: key,
    enabled: !!page,
    queryFn: () => api<{ segments: MigrationSegment[] }>(`/sites/${m.site}/migration/translation/${page}/?lang=${encodeURIComponent(lang)}`),
  });
  const save = useMutation({
    mutationFn: (v: { source: string; target: string }) => post<{ segments: MigrationSegment[] }>(`/sites/${m.site}/migration/translation/${page}/`, { lang, ...v }),
    onSuccess: (data) => {
      qc.setQueryData(key, data);
      setEditing(null);
      notifyOk("Saved: it goes in at the next build (Import)");
    },
    onError: notifyError,
  });
  return (
    <Modal opened onClose={onClose} title="Review the translation" size="80rem">
      <Stack>
        <Group grow>
          <Select label="Page" searchable data={(pages.data?.results ?? []).map((p) => ({ value: String(p.id), label: p.path }))} value={page} onChange={setPage} />
          <Select label="Language" data={m.target_langs} value={lang} onChange={(v) => v && setLang(v)} allowDeselect={false} />
        </Group>
        <Text size="xs" c="dimmed">
          Tags like &lt;1&gt;…&lt;/1&gt; are the page's links and formatting: a correction keeps each of them once.
        </Text>
        {rows.data && (
          <Table striped>
            <Table.Thead>
              <Table.Tr>
                <Table.Th w="45%">Original</Table.Th>
                <Table.Th>Translation</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.data.segments.map((s) => (
                <Table.Tr key={s.source} style={{ cursor: "pointer" }} onClick={() => setEditing({ source: s.source, target: s.target ?? "" })}>
                  <Table.Td>
                    <Text size="sm">{s.source}</Text>
                  </Table.Td>
                  <Table.Td>{s.target ? <Text size="sm">{s.target}</Text> : <Badge color="orange">Not translated</Badge>}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </Stack>
      {editing && (
        <Modal opened onClose={() => setEditing(null)} title="Correct the translation" size="lg">
          <Stack>
            <Text size="sm">{editing.source}</Text>
            <Textarea autosize minRows={3} value={editing.target} onChange={(e) => setEditing({ ...editing, target: e.currentTarget.value })} />
            <Group justify="flex-end">
              <Button onClick={() => save.mutate(editing)} loading={save.isPending}>
                Save
              </Button>
            </Group>
          </Stack>
        </Modal>
      )}
    </Modal>
  );
}

export function Translation({ m, running }: { m: Migration; running: boolean }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({
    translate: m.translate,
    source_lang: m.source_lang,
    target_langs: m.target_langs,
    translate_mode: m.translate_mode,
    translate_metadata: m.translate_metadata,
    translate_slugs: m.translate_slugs,
  });
  const [glossary, setGlossary] = useState(m.glossary.map((g) => (g.translation ? `${g.term} => ${g.translation}` : g.term)).join("\n"));
  const [review, setReview] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: ["migration", m.site] });
  const estimate = useQuery({
    queryKey: ["migration-estimate", m.site, m.target_langs, m.translate_mode, m.glossary, m.source_lang, m.translate_metadata, m.translation],
    enabled: m.translate,
    queryFn: () => api<MigrationEstimate>(`/sites/${m.site}/migration/translation/estimate/`),
  });
  const save = useMutation({
    mutationFn: () => patch<Migration>(`/sites/${m.site}/migration/translation/`, { ...form, glossary: parseGlossary(glossary) }),
    onSuccess: () => (notifyOk("Saved"), refresh()),
    onError: notifyError,
  });
  const run = useMutation({ mutationFn: () => post(`/sites/${m.site}/migration/translate/`), onSuccess: () => (notifyOk("Translating"), refresh()), onError: notifyError });
  const done = m.translation?.langs ?? {};
  const e = estimate.data;
  return (
    <Card withBorder>
      <Stack>
        <Group justify="space-between">
          <Text fw={600}>Translation</Text>
          <Switch label="Translate the website" checked={form.translate} onChange={(ev) => setForm({ ...form, translate: ev.currentTarget.checked })} />
        </Group>
        {form.translate && (
          <>
            <SegmentedControl
              value={form.translate_mode}
              onChange={(v) => setForm({ ...form, translate_mode: v as Migration["translate_mode"] })}
              data={[
                { value: "replace", label: "Replace the original" },
                { value: "add", label: "Add languages (/de/, /fr/…)" },
              ]}
            />
            <Group grow align="flex-start">
              <TextInput
                label="Source language"
                placeholder={m.detected_lang ? `${m.detected_lang} (from the pages)` : "detected from the text"}
                value={form.source_lang}
                onChange={(ev) => setForm({ ...form, source_lang: ev.currentTarget.value.trim() })}
              />
              <TagsInput
                label={form.translate_mode === "replace" ? "Translate into" : "Languages to add"}
                description="BCP 47 tags: de, fr, pt-BR"
                value={form.target_langs}
                maxTags={form.translate_mode === "replace" ? 1 : 10}
                onChange={(v) => setForm({ ...form, target_langs: v })}
              />
            </Group>
            <Switch
              label="Translate the metadata (title, description, Open Graph, JSON-LD)"
              checked={form.translate_metadata}
              onChange={(ev) => setForm({ ...form, translate_metadata: ev.currentTarget.checked })}
            />
            <Switch
              label="Translate the addresses (/about/ → /uber-uns/)"
              description={form.translate_mode === "replace" ? "The old addresses get a 301 on the new domain when the build is approved (drafts in Redirects)" : undefined}
              checked={form.translate_slugs}
              onChange={(ev) => setForm({ ...form, translate_slugs: ev.currentTarget.checked })}
            />
            <Textarea
              label="Glossary"
              description="A line each: “term => translation”; a term alone stays as it is (the brand, product names)"
              autosize
              minRows={2}
              maxRows={10}
              value={glossary}
              onChange={(ev) => setGlossary(ev.currentTarget.value)}
            />
          </>
        )}
        <Group>
          <Button variant="light" onClick={() => save.mutate()} loading={save.isPending}>
            Save
          </Button>
          {m.translate && (
            <>
              <Button onClick={() => run.mutate()} loading={run.isPending} disabled={running || !m.snapshot_hash || !!e?.problems.length}>
                Translate and build{e && Number(e.usd) > 0 ? ` (≈ $${e.usd})` : ""}
              </Button>
              {m.artifact_hash && (
                <Button variant="subtle" onClick={() => setReview(true)}>
                  Review the translation
                </Button>
              )}
            </>
          )}
        </Group>
        {m.translate && e && (
          <>
            {e.problems.map((p) => (
              <Alert key={p} color="orange">
                {p}
              </Alert>
            ))}
            <Table>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Language</Table.Th>
                  <Table.Th>Segments</Table.Th>
                  <Table.Th>To translate</Table.Th>
                  <Table.Th>Estimate</Table.Th>
                  <Table.Th>Last run</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {Object.entries(e.langs).map(([lang, row]) => (
                  <Table.Tr key={lang}>
                    <Table.Td>{lang}</Table.Td>
                    <Table.Td>{row.segments}</Table.Td>
                    <Table.Td>{row.to_translate ? row.to_translate : <Badge color="green">all in the memory</Badge>}</Table.Td>
                    <Table.Td>${row.usd}</Table.Td>
                    <Table.Td>
                      {done[lang] ? (
                        <>
                          {done[lang].translated}/{done[lang].segments}
                          {done[lang].batch !== undefined && (
                            <Badge ml="xs" color="blue" variant="light">
                              batch {done[lang].batch}/{done[lang].batches}
                            </Badge>
                          )}
                          {done[lang].failed > 0 && (
                            <Badge ml="xs" color="orange">
                              {done[lang].failed} kept in the original
                            </Badge>
                          )}
                        </>
                      ) : (
                        "—"
                      )}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
            <Text size="xs" c="dimmed">
              Source: {e.source_lang}. Spent on this migration: ${m.translation?.usd ?? "0.00"}. Translation comes before the replacement rules: write them in the target language.
            </Text>
          </>
        )}
      </Stack>
      {review && <Review m={m} onClose={() => setReview(false)} />}
    </Card>
  );
}
