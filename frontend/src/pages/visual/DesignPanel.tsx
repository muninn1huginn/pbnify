/** The site's design tokens (the AI Generator's design, apps.aigen.validation.TOKENS): colours, fonts, the
 * container's width, type size, radius, the spacing scale and shadow depth blocks' styles refer to, and the layout
 * choices of the header, cards and footer. A change is for every
 * page of the site at once, so it is applied on purpose, as the design's next revision; earlier ones come back. */
import { Alert, Badge, Button, ColorInput, Group, ScrollArea, Select, Stack, Table, Text, Textarea } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ago, Loading } from "../../components/common";
import { visualApi } from "./api";

const LABELS: Record<string, string> = {
  primary_color: "Primary colour (headings, links)",
  background_color: "Background",
  accent_color: "Accent",
  font_heading: "Heading font",
  font_body: "Text font",
  header: "Header layout",
  home_order: "Home page order",
  hero_align: "Hero alignment",
  card_style: "Cards",
  footer: "Footer layout",
  footer_tone: "Footer tone",
  radius: "Corner radius, px",
  max_width: "Container width, px",
  font_size: "Text size, px",
  line_height: "Line height",
  heading_weight: "Heading weight",
  spacing: "Spacing scale unit, px (s1 … s8)",
  shadow: "Shadow depth (sm, md, lg)",
};

export default function DesignPanel({ site, onChanged }: { site: number; onChanged: () => void }) {
  const qc = useQueryClient();
  const d = useQuery({ queryKey: ["visual", site, "design"], queryFn: () => visualApi.design(site) });
  const [changes, setChanges] = useState<Record<string, string | number | null>>({});
  const done = (msg: string) => () => {
    setChanges({});
    qc.invalidateQueries({ queryKey: ["visual", site, "design"] });
    onChanged();
    notifications.show({ color: "teal", message: msg, position: "bottom-right" });
  };
  const fail = (e: unknown) => notifications.show({ color: "red", title: "Error", message: e instanceof Error ? e.message : String(e), position: "bottom-right" });
  const apply = useMutation({ mutationFn: () => visualApi.setDesign(site, changes, d.data!.revision), onSuccess: done("Design applied to every page: approve and publish the release to put it live"), onError: fail });
  const restore = useMutation({ mutationFn: (rev: number) => visualApi.restoreDesign(site, rev, d.data!.revision), onSuccess: done("The earlier design is back"), onError: fail });
  // the assistant on the design system: a proposal of tokens, applied by the operator as the design's next revision
  const [ask, setAsk] = useState("");
  const [runId, setRunId] = useState<number | null>(null);
  const run = useQuery({
    queryKey: ["visual", site, "design-run", runId],
    queryFn: () => visualApi.designRun(site, runId!),
    enabled: runId !== null,
    refetchInterval: (q) => (q.state.data && ["queued", "planning"].includes(q.state.data.status) ? 1500 : false),
  });
  const askAi = useMutation({ mutationFn: () => visualApi.askDesign(site, ask, `${Date.now()}-${Math.random()}`.slice(0, 40)), onSuccess: (r) => setRunId(r.id), onError: fail });
  const applyAi = useMutation({
    mutationFn: () => visualApi.designRunAction(site, runId!, "apply"),
    onSuccess: () => (setRunId(null), setAsk(""), done("Design applied to every page: approve and publish the release to put it live")()),
    onError: fail,
  });
  const discardAi = useMutation({ mutationFn: () => visualApi.designRunAction(site, runId!, "discard"), onSuccess: () => setRunId(null), onError: fail });
  if (!d.data) return <Loading />;
  const value = (name: string) => (name in changes ? changes[name] : (d.data.set[name] ?? d.data.shown[name]));
  const count = Object.keys(changes).length;
  return (
    <ScrollArea h="100%" p="xs">
      <Stack gap={8}>
        <Alert color="blue" variant="light" p={6}>
          <Text size="xs">The whole site: every one of its {d.data.pages} pages. Applied as the design&apos;s revision {d.data.revision + 1}; the site&apos;s release is approved again before it goes live.</Text>
        </Alert>
        <Stack gap={4} p={8} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 6 }} data-testid="design-ai">
          <Text size="sm" fw={600}>
            Ask AI to change the design
          </Text>
          <Textarea size="xs" aria-label="Ask AI about the design" placeholder="A calmer palette; rounder cards with softer shadows; more air between blocks…" autosize minRows={2} value={ask} onChange={(e) => setAsk(e.currentTarget.value)} />
          <Group gap="xs">
            <Button size="xs" variant="light" disabled={!ask.trim() || count > 0} loading={askAi.isPending} onClick={() => askAi.mutate()}>
              Propose
            </Button>
            {count > 0 && (
              <Text size="xs" c="dimmed">
                Apply or reset your changes first: AI works on the design as applied.
              </Text>
            )}
          </Group>
          {run.data && (
            <Stack gap={4}>
              <Group gap="xs">
                <Badge size="sm" variant="light" color={run.data.status === "proposed" ? "teal" : run.data.status === "failed" ? "red" : "gray"}>
                  {run.data.status_label}
                </Badge>
                <Text size="xs" c="dimmed">
                  ${Number(run.data.usd).toFixed(3)}
                </Text>
              </Group>
              {run.data.status === "proposed" ? (
                <>
                  <Text size="sm">{run.data.summary}</Text>
                  {run.data.checks.map((c, i) => (
                    <Text key={i} size="xs" c="yellow.8">
                      ! {c.message}
                    </Text>
                  ))}
                  <Table fz="xs" data-testid="design-changes" withTableBorder>
                    <Table.Tbody>
                      {run.data.changes.map((c) => (
                        <Table.Tr key={c.name}>
                          <Table.Td>{LABELS[c.name] ?? c.name}</Table.Td>
                          <Table.Td c="dimmed">{String(c.before ?? "—")}</Table.Td>
                          <Table.Td fw={600}>→ {String(c.after)}</Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                  <Group gap="xs">
                    <Button size="xs" loading={applyAi.isPending} onClick={() => window.confirm(`Change ${run.data!.changes.length} design token(s) on all ${d.data!.pages} pages?`) && applyAi.mutate()}>
                      Apply to all {d.data.pages} pages
                    </Button>
                    <Button size="xs" variant="subtle" color="gray" loading={discardAi.isPending} onClick={() => discardAi.mutate()}>
                      Discard
                    </Button>
                  </Group>
                </>
              ) : (
                (run.data.error || run.data.status === "stale") && (
                  <Text size="xs" c={run.data.status === "clarify" ? undefined : "red"}>
                    {run.data.error || "The design changed since this was asked: ask again"}
                  </Text>
                )
              )}
            </Stack>
          )}
        </Stack>
        {d.data.tokens.map((t) => {
          const v = value(t.name);
          const changed = t.name in changes;
          const label = (
            <Text span size="xs" fw={changed ? 700 : 500}>
              {LABELS[t.name] ?? t.name}
              {!(t.name in d.data.set) && !changed ? " · Look's own" : ""}
            </Text>
          );
          return t.kind === "color" ? (
            <ColorInput key={t.name} size="xs" label={label} aria-label={LABELS[t.name]} format="hex" value={(v as string) ?? ""} onChange={(x) => setChanges((c) => ({ ...c, [t.name]: x }))} />
          ) : (
            <Select
              key={t.name}
              size="xs"
              label={label}
              aria-label={LABELS[t.name]}
              data={(t.choices ?? []).map(String)}
              value={v === null || v === undefined ? null : String(v)}
              onChange={(x) => setChanges((c) => ({ ...c, [t.name]: x }))}
              allowDeselect={false}
            />
          );
        })}
        <Group gap="xs">
          <Button size="xs" disabled={!count} loading={apply.isPending} onClick={() => window.confirm(`Change ${count} design token(s) on all ${d.data!.pages} pages?`) && apply.mutate()}>
            Apply to all {d.data.pages} pages
          </Button>
          <Button size="xs" variant="subtle" disabled={!count} onClick={() => setChanges({})}>
            Reset
          </Button>
        </Group>
        {d.data.history.length > 1 && (
          <Stack gap={4} mt="sm">
            <Text size="xs" fw={600} c="dimmed">
              Earlier designs
            </Text>
            {d.data.history.slice(1).map((h) => (
              <Group key={h.revision} justify="space-between" gap={4}>
                <Text size="xs">
                  r{h.revision} · {h.author === "ai" ? "Claude" : "operator"} · {ago(h.created_at)}
                </Text>
                <Button size="compact-xs" variant="light" loading={restore.isPending} onClick={() => window.confirm(`Bring design r${h.revision} back on all pages?`) && restore.mutate(h.revision)}>
                  Restore
                </Button>
              </Group>
            ))}
          </Stack>
        )}
      </Stack>
    </ScrollArea>
  );
}
