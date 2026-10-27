/** The assistant on several pages at once (apps/aieditor/batch.py): the Visual Editor's, or the Content editor's AI
 * Editor on any site's pages (a restored site's too). The pages the operator ticked, what asking may cost first, then each page's proposal (its changes and checks) as Claude makes it; the chosen ones
 * applied, each as its page's next revision, and what came of each. Nothing is published here. */
import { Alert, Badge, Button, Checkbox, Group, Modal, ScrollArea, Stack, Text, Textarea } from "@mantine/core";
import { IconSparkles } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { type BatchEditor, type BatchResult, visualApi } from "./api";

const STATUS_COLOR: Record<string, string> = { proposed: "teal", applied: "blue", failed: "red", clarify: "orange", stale: "orange", discarded: "gray", cancelled: "gray" };
const RESULT_COLOR: Record<BatchResult["result"], string> = { applied: "blue", stale: "orange", refused: "red", skipped: "gray" };
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

export default function BatchAssistant({ site, paths, opened, onClose, onApplied, editor = "visual" }: { site: number; paths: string[]; opened: boolean; onClose: () => void; onApplied: () => void; editor?: BatchEditor }) {
  const qc = useQueryClient();
  const [prompt, setPrompt] = useState("");
  const [batchId, setBatchId] = useState<number | null>(null);
  const [chosen, setChosen] = useState<number[] | null>(null); // null: every proposal that may be applied
  const [results, setResults] = useState<Record<number, BatchResult>>({});
  const [error, setError] = useState("");
  const fail = (e: unknown) => setError(e instanceof Error ? e.message : String(e));
  const estimate = useQuery({ queryKey: [editor, site, "batch-estimate", paths], queryFn: () => visualApi.batchEstimate(site, paths, editor), enabled: opened && batchId === null && paths.length > 0 });
  const batch = useQuery({
    queryKey: [editor, site, "batch", batchId],
    queryFn: () => visualApi.batch(site, batchId!, editor),
    enabled: batchId !== null,
    refetchInterval: (q) => (q.state.data && !q.state.data.done ? 2000 : false),
  });
  const start = useMutation({
    mutationFn: () => visualApi.startBatch(site, paths, prompt, newKey(), editor),
    onSuccess: (b) => (setBatchId(b.id), setError(""), qc.setQueryData([editor, site, "batch", b.id], b)),
    onError: fail,
  });
  const apply = useMutation({
    mutationFn: () => visualApi.applyBatch(site, batchId!, chosen, editor),
    onSuccess: (r) => (setResults(Object.fromEntries(r.results.map((x) => [x.run, x]))), qc.setQueryData([editor, site, "batch", batchId], r.batch), onApplied()),
    onError: fail,
  });
  const discard = useMutation({ mutationFn: () => visualApi.discardBatch(site, batchId!, editor), onSuccess: (b) => qc.setQueryData([editor, site, "batch", batchId], b), onError: fail });
  const close = () => {
    setBatchId(null);
    setResults({});
    setChosen(null);
    setError("");
    onClose();
  };

  const b = batch.data;
  const applicable = (b?.runs ?? []).filter((r) => r.status === "proposed" && !r.blockers.length).map((r) => r.id);
  const picked = chosen ?? applicable;
  return (
    <Modal opened={opened} onClose={close} title={`The assistant on ${paths.length} page(s)`} size="xl" zIndex={400}>
      <Stack gap="sm">
        {!b ? (
          <>
            <Text size="sm">Each page gets its own plan, on the page as saved; nothing changes until you apply a page&apos;s proposal.</Text>
            <Textarea
              label="Ask"
              placeholder="Add a short call to action at the end; make the headings shorter…"
              autosize
              minRows={3}
              maxLength={2000}
              value={prompt}
              onChange={(e) => setPrompt(e.currentTarget.value)}
              data-autofocus
            />
            {estimate.data && (
              <Text size="xs" c="dimmed" data-testid="batch-estimate">
                About ${estimate.data.usd} (at most ${estimate.data.usd_max}){estimate.data.budget_left !== null ? ` · the month's budget has $${estimate.data.budget_left} left` : ""}
              </Text>
            )}
            {estimate.isError && (
              <Alert color="red" variant="light" p={6}>
                <Text size="xs">{estimate.error instanceof Error ? estimate.error.message : "Cannot estimate"}</Text>
              </Alert>
            )}
            <Button leftSection={<IconSparkles size={14} />} disabled={!prompt.trim() || !estimate.data} loading={start.isPending} onClick={() => start.mutate()}>
              Ask about {paths.length} page(s)
            </Button>
          </>
        ) : (
          <>
            <Group justify="space-between">
              <Text size="sm">«{b.prompt}»</Text>
              <Text size="xs" c="dimmed">
                ${Number(b.usd).toFixed(3)} · {b.done ? "done" : "Claude is writing…"}
              </Text>
            </Group>
            <ScrollArea.Autosize mah={460}>
              <Stack gap={6}>
                {b.runs.map((r) => (
                  <Stack key={r.id} gap={2} p={6} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }} data-testid={`batch-${r.path}`}>
                    <Group justify="space-between" wrap="nowrap">
                      <Group gap={6} wrap="nowrap" style={{ minWidth: 0 }}>
                        <Checkbox
                          size="xs"
                          aria-label={`Apply ${r.path}`}
                          disabled={r.status !== "proposed" || !!r.blockers.length}
                          checked={picked.includes(r.id)}
                          onChange={(e) => {
                            const on = e.currentTarget.checked;
                            setChosen((c) => (on ? [...(c ?? applicable), r.id] : (c ?? applicable).filter((x) => x !== r.id)));
                          }}
                        />
                        <Text size="sm" truncate>
                          {r.path}
                        </Text>
                      </Group>
                      <Group gap={4} wrap="nowrap">
                        {results[r.id] ? (
                          <Badge size="sm" variant="light" color={RESULT_COLOR[results[r.id].result]} title={results[r.id].message}>
                            {results[r.id].result}
                          </Badge>
                        ) : (
                          <Badge size="sm" variant="light" color={STATUS_COLOR[r.status] ?? "gray"}>
                            {r.status_label}
                          </Badge>
                        )}
                      </Group>
                    </Group>
                    {r.status === "proposed" ? (
                      <Text size="xs" c="dimmed">
                        {r.summary} · {r.changes.length} change(s)
                        {r.checks
                          .filter((x) => x.level !== "info")
                          .map((x) => ` · ${x.level === "blocker" ? "✕" : "!"} ${x.message}`)
                          .join("")}
                      </Text>
                    ) : (
                      !!r.error && (
                        <Text size="xs" c={r.status === "failed" ? "red" : "dimmed"}>
                          {r.error}
                        </Text>
                      )
                    )}
                    {results[r.id]?.message && results[r.id].result !== "applied" && (
                      <Text size="xs" c="orange">
                        {results[r.id].message}
                      </Text>
                    )}
                  </Stack>
                ))}
              </Stack>
            </ScrollArea.Autosize>
            <Group gap="xs">
              <Button disabled={!b.done || !picked.length} loading={apply.isPending} onClick={() => apply.mutate()}>
                Apply {picked.length} page(s)
              </Button>
              <Button variant="default" disabled={!b.done} loading={discard.isPending} onClick={() => discard.mutate()}>
                Discard the rest
              </Button>
            </Group>
            <Text size="xs" c="dimmed">
              Applied: each page&apos;s next revision, as a save in the editor (a page changed since it was asked about is left as it is). Publish the site to put them live.
            </Text>
          </>
        )}
        {error && (
          <Alert color="red" variant="light" p={6}>
            <Text size="xs">{error}</Text>
          </Alert>
        )}
      </Stack>
    </Modal>
  );
}
