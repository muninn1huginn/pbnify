import { Alert, Badge, Button, Checkbox, Group, Loader, Paper, Stack, Text, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError, api, post, put, type SiteResearch } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";
import { CompetitorTable, TermsTable } from "./Seo";
import { money } from "./shared";

const BUSY: Record<string, string> = { serp: "Reading Google's results…", pages: "Reading the selected competitors…" };

/** The site's research before anything is generated: Google's top 10 for the keywords, the competitors the
 * operator picks, their TF-IDF terms and the People also ask questions for the FAQ. The run writes against them. */
export function ResearchPanel({ siteId, saveSpec, ready }: { siteId: number; saveSpec: () => Promise<unknown>; ready: boolean }) {
  const qc = useQueryClient();
  const key = ["ai-research", siteId];
  const research = useQuery({
    queryKey: key,
    queryFn: async () => {
      try {
        return await api<SiteResearch>(`/ai-generator/sites/${siteId}/research/`);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null; // the spec is not saved yet
        throw e;
      }
    },
    refetchInterval: (q) => (q.state.data && q.state.data.state !== "idle" ? 2500 : false),
  });
  const r = research.data;
  const [selected, setSelected] = useState<string[]>([]);
  const [questions, setQuestions] = useState<string[]>([]);
  useEffect(() => {
    if (r) {
      setSelected(r.selected_urls);
      setQuestions(r.selected_questions);
    }
  }, [r?.selected_urls, r?.selected_questions]); // eslint-disable-line react-hooks/exhaustive-deps

  const store = (d: SiteResearch) => {
    qc.setQueryData(key, d);
    if (d.error) notifyError(new Error(d.error));
  };
  const analyze = useMutation({
    mutationFn: async () => {
      await saveSpec();
      return post<SiteResearch>(`/ai-generator/sites/${siteId}/research/analyze/`);
    },
    onSuccess: store,
    onError: notifyError,
  });
  const read = useMutation({
    mutationFn: async () => {
      await put(`/ai-generator/sites/${siteId}/research/`, { selected_urls: selected });
      return post<SiteResearch>(`/ai-generator/sites/${siteId}/research/competitors/`);
    },
    onSuccess: store,
    onError: notifyError,
  });
  const saveQuestions = useMutation({
    mutationFn: () => put<SiteResearch>(`/ai-generator/sites/${siteId}/research/`, { selected_questions: questions }),
    onSuccess: (d) => (qc.setQueryData(key, d), notifyOk("Questions saved")),
    onError: notifyError,
  });

  const busy = !!r && r.state !== "idle";
  if (r && !r.dataforseo)
    return (
      <Alert color="yellow" variant="light">
        DataForSEO is not set up (Settings → DataForSEO): the competitors cannot be read. The pages will be written from the keywords alone.
      </Alert>
    );
  return (
    <Paper withBorder p="sm">
      <Group justify="space-between" mb="xs">
        <Title order={5}>Competitors and TF-IDF</Title>
        {r && <Text size="xs" c="dimmed">DataForSEO spent: {money(r.cost_usd)}</Text>}
      </Group>
      <Stack gap="sm">
        {busy && (
          <Alert color="blue" variant="light" icon={<Loader size="xs" />}>
            {BUSY[r!.state] ?? "Working…"}
          </Alert>
        )}
        <Group>
          <Button onClick={() => analyze.mutate()} loading={analyze.isPending} disabled={!ready || busy}>
            {r?.serp.length ? "Analyze competitors again" : "Analyze competitors"}
          </Button>
          <Text size="xs" c="dimmed">
            {ready ? "Google's top 10 for every keyword, merged into one list without repeated pages." : "Add keywords and a country (Market) first."}
          </Text>
        </Group>

        {r && r.serp.length > 0 && (
          <>
            <Group justify="space-between">
              <Text size="sm" fw={500}>
                1. Pick up to {r.max_competitors} competitors ({selected.length} selected)
              </Text>
              <Button size="xs" onClick={() => read.mutate()} loading={read.isPending} disabled={busy || !selected.length}>
                Analyze the selected
              </Button>
            </Group>
            <CompetitorTable seo={r} selected={selected} onSelect={setSelected} />
          </>
        )}

        {r && r.terms.length > 0 && (
          <>
            <Text size="sm" fw={500}>
              2. TF-IDF of the selected competitors{" "}
              <Badge variant="light" ml={4}>
                median {r.terms_info.median_words} words
              </Badge>
            </Text>
            <TermsTable terms={r.terms} hasContent={false} />
            <Text size="xs" c="dimmed">
              MUST: used by 60%+ of them, SHOULD: 35%+. Ranges are for the competitors' median length; each page gets its own when it is written.
            </Text>
          </>
        )}

        {r && r.questions.length > 0 && (
          <>
            <Text size="sm" fw={500}>
              3. FAQ: People also ask
            </Text>
            <Stack gap={4}>
              {r.questions.map((q) => (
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
            <Button size="xs" variant="default" w="fit-content" disabled={JSON.stringify(questions) === JSON.stringify(r.selected_questions)} onClick={() => saveQuestions.mutate()}>
              Save the questions
            </Button>
          </>
        )}
        {r && r.competitors.length > 0 && (
          <Text size="xs" c="dimmed">
            Each page is written against the competitors you picked that rank for its own keywords, and the questions that came from them. Claude's H1–H4 structure of every
            page is shown for review before any text is written.
          </Text>
        )}
      </Stack>
    </Paper>
  );
}
