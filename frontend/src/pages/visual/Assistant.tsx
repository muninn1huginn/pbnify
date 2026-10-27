/** The Visual Editor's assistant (apps/visualeditor/assistant): a request in words on the editor's document as it
 * is, within a scope the operator sees and chooses (the selected block, its section, the page); Claude's plan comes
 * back checked, with its changes and checks. "Try on canvas" puts it in the draft as one step of undo; it is then kept
 * or discarded, and the draft is saved as any change. Nothing here saves or publishes the page. */
import { Alert, Badge, Button, Group, ScrollArea, SegmentedControl, Stack, Table, Text, Textarea } from "@mantine/core";
import { IconSparkles } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { ago } from "../../components/common";
import { type AssistantRun, type Block, type Scope, type VisualDoc, visualApi } from "./api";

const ACTIVE = ["queued", "planning"];
const LEVEL_COLOR = { blocker: "red", warning: "yellow", info: "gray" } as const;
const same = (a: VisualDoc | null, b: VisualDoc | null) => JSON.stringify(a) === JSON.stringify(b);
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

/** What the operator may ask about: the selected block, the section it is (in), the page. */
export function scopes(blocks: Block[], selected: Block | null, label: (b: Block) => string): { value: string; label: string; scope: Scope }[] {
  const out: { value: string; label: string; scope: Scope }[] = [];
  if (selected && selected.type !== "section") out.push({ value: "block", label: `Block: ${label(selected)}`, scope: { level: "block", target: selected.id } });
  const section = selected?.type === "section" ? selected : blocks.find((s) => s.children?.some((c) => c.id === selected?.id));
  if (section) out.push({ value: "section", label: "Its section", scope: { level: "section", target: section.id } });
  out.push({ value: "page", label: "The page", scope: { level: "page" } });
  return out;
}

export type Tried = { run: AssistantRun; before: VisualDoc; after: VisualDoc };

export default function Assistant({
  site,
  path,
  doc,
  revision,
  options,
  tried,
  onTry,
  onKeep,
  onDiscard,
}: {
  site: number;
  path: string;
  /** the editor's document now: what a request is asked on */
  doc: VisualDoc;
  /** the page's revision the editor opened */
  revision: number;
  options: ReturnType<typeof scopes>;
  /** the proposal on the canvas, not kept yet */
  tried: Tried | null;
  onTry: (run: AssistantRun) => void;
  onKeep: () => void;
  onDiscard: () => void;
}) {
  const qc = useQueryClient();
  const [prompt, setPrompt] = useState("");
  const [level, setLevel] = useState<string>(options[0].value);
  const [current, setCurrent] = useState<number | null>(null);
  const [error, setError] = useState("");
  const asked = useRef<Record<number, VisualDoc>>({}); // the document each run of this session was asked on
  const scope = (options.find((o) => o.value === level) ?? options[options.length - 1]).scope;

  const runs = useQuery({ queryKey: ["visual", site, "assistant", path], queryFn: () => visualApi.assistantRuns(site, path) });
  const run = useQuery({
    queryKey: ["visual", site, "assistant", "run", current],
    queryFn: () => visualApi.assistantRun(site, current!),
    enabled: current !== null,
    refetchInterval: (q) => (q.state.data && ACTIVE.includes(q.state.data.status) ? 1500 : false),
  });
  const refresh = () => qc.invalidateQueries({ queryKey: ["visual", site, "assistant"] });
  const started = (r: AssistantRun, sent: VisualDoc) => {
    asked.current[r.id] = sent;
    setCurrent(r.id);
    setError("");
    refresh();
  };
  const fail = (e: unknown) => setError(e instanceof Error ? e.message : String(e));
  const ask = useMutation({
    mutationFn: () => visualApi.ask(site, path, { prompt, scope, document: doc, base: revision, key: newKey() }),
    onSuccess: (r) => started(r, doc),
    onError: fail,
  });
  const again = useMutation({
    mutationFn: (r: AssistantRun) => visualApi.regenerate(site, r.id, { scope, document: doc, base: revision, key: newKey() }),
    onSuccess: (r) => started(r, doc),
    onError: fail,
  });
  const act = useMutation({
    mutationFn: ({ id, action }: { id: number; action: "keep" | "discard" | "cancel" }) => visualApi.assistantAction(site, id, action),
    onSuccess: refresh,
    onError: fail,
  });

  const r = run.data;
  // a proposal is tried only on the document it was asked on: the editor changed since, it is asked again
  const behind = !!r && r.status === "proposed" && !same(asked.current[r.id] ?? null, doc);
  const scopeOf = (s: Scope) => (s.level === "page" ? "the page" : `${s.level} ${s.target}`);

  return (
    <ScrollArea h="100%" p="sm">
      <Stack gap="sm">
        <Group gap={6}>
          <IconSparkles size={16} />
          <Text fw={600} size="sm">
            Assistant
          </Text>
        </Group>
        {tried ? (
          <Alert color="grape" variant="light" p={8} data-testid="tried">
            <Stack gap={6}>
              <Text size="sm">
                On the canvas, not kept yet: «{tried.run.summary || tried.run.prompt}». Autosave waits; Undo takes it back too.
              </Text>
              <Group gap="xs">
                <Button size="xs" loading={act.isPending} onClick={() => act.mutate({ id: tried.run.id, action: "keep" }, { onSuccess: onKeep })}>
                  Keep
                </Button>
                <Button size="xs" variant="default" onClick={() => act.mutate({ id: tried.run.id, action: "discard" }, { onSuccess: onDiscard })}>
                  Discard
                </Button>
              </Group>
            </Stack>
          </Alert>
        ) : (
          <>
            <Stack gap={4}>
              <Text size="xs" fw={500}>
                What it may change
              </Text>
              <SegmentedControl size="xs" fullWidth orientation="vertical" data={options.map((o) => ({ value: o.value, label: o.label }))} value={scope.level === "page" ? "page" : level} onChange={setLevel} />
              <Text size="xs" c="dimmed">
                Nothing outside it is changed: a request that needs more is answered with a question.
              </Text>
            </Stack>
            <Textarea
              size="xs"
              label="Ask"
              placeholder="Make this heading shorter; one column on phones; add a paragraph after it…"
              autosize
              minRows={3}
              maxLength={2000}
              value={prompt}
              onChange={(e) => setPrompt(e.currentTarget.value)}
            />
            <Button size="xs" leftSection={<IconSparkles size={14} />} disabled={!prompt.trim()} loading={ask.isPending} onClick={() => ask.mutate()}>
              Ask about {scopeOf(scope)}
            </Button>
          </>
        )}
        {error && (
          <Alert color="red" variant="light" p={6}>
            <Text size="xs">{error}</Text>
          </Alert>
        )}

        {r && !tried && (
          <Stack gap={6} p={8} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 6 }} data-testid="assistant-run">
            <Group justify="space-between" gap={4}>
              <Badge size="sm" variant="light" color={r.status === "proposed" ? "teal" : r.status === "failed" ? "red" : r.status === "clarify" ? "orange" : "gray"}>
                {r.status_label}
              </Badge>
              <Text size="xs" c="dimmed">
                {scopeOf(r.scope)} · ${Number(r.usd).toFixed(3)}
              </Text>
            </Group>
            <Text size="xs" c="dimmed">
              «{r.prompt}»
            </Text>
            {ACTIVE.includes(r.status) && (
              <Button size="compact-xs" variant="subtle" color="gray" onClick={() => act.mutate({ id: r.id, action: "cancel" })}>
                Cancel
              </Button>
            )}
            {(r.status === "clarify" || r.status === "failed") && <Text size="sm">{r.error}</Text>}
            {r.status === "proposed" && (
              <>
                <Text size="sm">{r.summary}</Text>
                {r.checks.map((c, i) => (
                  <Text key={i} size="xs" c={LEVEL_COLOR[c.level]}>
                    {c.level === "blocker" ? "✕" : c.level === "warning" ? "!" : "·"} {c.message}
                  </Text>
                ))}
                <Table fz="xs" verticalSpacing={2} withRowBorders={false}>
                  <Table.Tbody>
                    {r.changes.map((ch, i) => (
                      <Table.Tr key={i}>
                        <Table.Td w={70}>
                          <Badge size="xs" variant="outline" color="gray">
                            {ch.kind}
                          </Badge>
                        </Table.Td>
                        <Table.Td style={{ wordBreak: "break-word" }}>
                          {ch.block ? `${ch.type} ${ch.block}` : "page"}
                          {ch.key ? ` · ${ch.key}` : ""}
                          {(ch.before !== null || ch.after !== null) && (
                            <Text size="xs" c="dimmed">
                              {ch.before ?? "—"} → {ch.after ?? "—"}
                            </Text>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
                {behind && (
                  <Text size="xs" c="orange">
                    The page changed in the editor since this was asked: ask again on it as it is now.
                  </Text>
                )}
                <Group gap="xs">
                  <Button size="xs" disabled={!!r.blockers.length || behind} onClick={() => onTry(r)}>
                    Try on canvas
                  </Button>
                  <Button size="xs" variant="default" onClick={() => act.mutate({ id: r.id, action: "discard" })}>
                    Discard
                  </Button>
                </Group>
              </>
            )}
            {["proposed", "clarify", "failed", "discarded", "stale"].includes(r.status) && (
              <Button size="compact-xs" variant="subtle" loading={again.isPending} onClick={() => again.mutate(r)}>
                Ask again on the page as it is
              </Button>
            )}
          </Stack>
        )}

        {!!runs.data?.runs.length && (
          <Stack gap={2} mt="xs">
            <Text size="xs" fw={600} c="dimmed">
              Earlier requests on this page
            </Text>
            {runs.data.runs.slice(0, 10).map((x) => (
              <Text key={x.id} size="xs" c={x.id === current ? undefined : "dimmed"} truncate style={{ cursor: "pointer" }} onClick={() => setCurrent(x.id)}>
                {x.status_label} · {ago(x.created_at)} · {x.prompt}
              </Text>
            ))}
          </Stack>
        )}
      </Stack>
    </ScrollArea>
  );
}
