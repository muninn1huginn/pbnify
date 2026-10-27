/** A restored or migrated site's own CSS (apps/cms/sitecss.py): written here, added to every page after its own
 * styles. Saved as a draft (seen in the preview), published with a redeploy; the archive never changes. Only
 * presentational properties and no url(): what is refused is said, and nothing of it is saved. */
import { Alert, Badge, Button, Drawer, Group, List, ScrollArea, Stack, Text, Textarea } from "@mantine/core";
import { IconDeviceFloppy, IconEye, IconRocket } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError } from "../../api";
import { ago } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { contentApi } from "./api";

/** The server's problems, one a line (its `errors` list), or the message. */
const problemsOf = (e: unknown): string[] => {
  const errors = e instanceof ApiError ? (e.body as { errors?: unknown })?.errors : null;
  return Array.isArray(errors) ? errors.map(String) : [e instanceof Error ? e.message : String(e)];
};

export default function SiteCss({ site, opened, onClose, canPublish }: { site: number; opened: boolean; onClose: () => void; canPublish: boolean }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["content", site, "css"], queryFn: () => contentApi.css(site), enabled: opened });
  const [css, setCss] = useState("");
  const [problems, setProblems] = useState<string[]>([]);
  useEffect(() => {
    if (data) setCss(data.css);
  }, [data]);
  const done = (next: Awaited<ReturnType<typeof contentApi.css>>) => {
    qc.setQueryData(["content", site, "css"], next);
    setProblems([]);
  };
  const save = useMutation({ mutationFn: () => contentApi.saveCss(site, css, data?.revision ?? null), onSuccess: (r) => (done(r), notifyOk("Saved as a draft")), onError: (e) => setProblems(problemsOf(e)) });
  const restore = useMutation({ mutationFn: (id: number) => contentApi.restoreCss(site, id), onSuccess: (r) => (done(r), notifyOk("Restored as a draft")), onError: notifyError });
  const publish = useMutation({ mutationFn: () => contentApi.publishCss(site), onSuccess: (r) => (done(r), notifyOk(`Published${r.job ? `: job #${r.job}` : ""}`)), onError: notifyError });
  const preview = useMutation({ mutationFn: () => contentApi.preview(site), onSuccess: (r) => r.url && window.open(r.url, "_blank", "noopener"), onError: notifyError });
  const dirty = !!data && css !== data.css;
  const [ask, setAsk] = useState("");
  const [runId, setRunId] = useState<number | null>(null);
  const run = useQuery({
    queryKey: ["content", site, "css-run", runId],
    queryFn: () => contentApi.cssRun(site, runId!),
    enabled: runId !== null,
    refetchInterval: (q) => (q.state.data && ["queued", "planning"].includes(q.state.data.status) ? 1500 : false),
  });
  const askAi = useMutation({ mutationFn: () => contentApi.askCss(site, ask, `${Date.now()}-${Math.random()}`.slice(0, 40)), onSuccess: (r) => setRunId(r.id), onError: notifyError });
  const applyAi = useMutation({
    mutationFn: () => contentApi.cssRunAction(site, runId!, "apply"),
    onSuccess: (r) => (done(r as Awaited<ReturnType<typeof contentApi.css>>), setRunId(null), setAsk(""), notifyOk("The proposal is the CSS's draft: preview it, then publish")),
    onError: notifyError,
  });
  const discardAi = useMutation({ mutationFn: () => contentApi.cssRunAction(site, runId!, "discard"), onSuccess: () => setRunId(null), onError: notifyError });

  return (
    <Drawer opened={opened} onClose={() => (!dirty || window.confirm("Close? The CSS not saved is lost.")) && onClose()} position="right" size="xl" title="Site CSS" zIndex={400}>
      {!data ? null : (
        <Stack gap="sm">
          <Text size="sm" c="dimmed">
            Added to every page of the site after its own styles, so an old site of fonts and table colours can look like today&apos;s without its markup being touched. Layout, colours and type only: nothing is loaded from anywhere (no url(), no @import).
          </Text>
          <Group gap="xs">
            <Badge variant="light" color={data.status === "draft" ? "orange" : data.status === "published" ? "teal" : "gray"}>
              {data.status === "none" ? "no CSS yet" : data.status}
            </Badge>
            {data.published_at && (
              <Text size="xs" c="dimmed">
                published {ago(data.published_at)}
              </Text>
            )}
          </Group>
          <Textarea
            aria-label="CSS"
            autosize
            minRows={14}
            maxRows={28}
            value={css}
            onChange={(e) => setCss(e.currentTarget.value)}
            placeholder={"body { font-family: Georgia, serif; line-height: 1.6; max-width: 46rem; margin: 0 auto }\n@media (max-width: 600px) { table { width: 100% } }"}
            styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 12 } }}
          />
          {problems.length > 0 && (
            <Alert color="red" variant="light" title="Not saved">
              <List size="xs">
                {problems.map((p, i) => (
                  <List.Item key={i}>{p}</List.Item>
                ))}
              </List>
            </Alert>
          )}
          <Group gap="xs">
            <Button size="xs" leftSection={<IconDeviceFloppy size={14} />} disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>
              Save draft
            </Button>
            <Button size="xs" variant="default" leftSection={<IconEye size={14} />} disabled={dirty} loading={preview.isPending} onClick={() => preview.mutate()}>
              Preview
            </Button>
            {canPublish && (
              <Button size="xs" variant="light" color="teal" leftSection={<IconRocket size={14} />} disabled={dirty || data.status !== "draft"} loading={publish.isPending} onClick={() => window.confirm("Publish the CSS? Every page of the site carries it after a redeploy.") && publish.mutate()}>
                Publish
              </Button>
            )}
          </Group>
          <Stack gap={4} p={8} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 6 }} data-testid="css-ai">
            <Text size="sm" fw={600}>
              Ask AI to change the look
            </Text>
            <Textarea size="xs" aria-label="Ask AI" placeholder="Make the text easier to read on phones; a calmer blue for links…" autosize minRows={2} value={ask} onChange={(e) => setAsk(e.currentTarget.value)} />
            <Group gap="xs">
              <Button size="xs" variant="light" disabled={!ask.trim() || dirty} loading={askAi.isPending} onClick={() => askAi.mutate()}>
                Propose
              </Button>
              {dirty && (
                <Text size="xs" c="dimmed">
                  Save the draft first: AI works on the CSS as saved.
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
                    <ScrollArea.Autosize mah={220}>
                      <pre style={{ fontSize: 11, margin: 0, whiteSpace: "pre-wrap" }} data-testid="css-diff">
                        {run.data.changes[0]?.diff}
                      </pre>
                    </ScrollArea.Autosize>
                    <Group gap="xs">
                      <Button size="xs" loading={applyAi.isPending} onClick={() => applyAi.mutate()}>
                        Put it in the draft
                      </Button>
                      <Button size="xs" variant="default" onClick={() => discardAi.mutate()}>
                        Discard
                      </Button>
                    </Group>
                  </>
                ) : (
                  run.data.error && <Text size="xs">{run.data.error}</Text>
                )}
              </Stack>
            )}
          </Stack>
          <details>
            <summary>
              <Text span size="xs" c="dimmed">
                Properties it may set ({data.properties.length})
              </Text>
            </summary>
            <Text size="xs" c="dimmed" mt={4}>
              {data.properties.join(", ")}
            </Text>
          </details>
          {data.revisions.length > 0 && (
            <>
              <Text fw={600} size="sm">
                History
              </Text>
              <ScrollArea.Autosize mah={240}>
                <Stack gap={4}>
                  {data.revisions.map((r) => (
                    <Group key={r.id} justify="space-between" wrap="nowrap" p={6} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }}>
                      <Text size="xs">
                        r{r.number} · {r.author} · {ago(r.created_at)}
                        {r.note ? ` · ${r.note}` : ""}
                        {r.id === data.published_revision ? " · published" : ""}
                        {r.id === data.revision ? " · current" : ""}
                      </Text>
                      <Button size="compact-xs" variant="subtle" disabled={r.id === data.revision || dirty} onClick={() => restore.mutate(r.id)}>
                        Restore
                      </Button>
                    </Group>
                  ))}
                </Stack>
              </ScrollArea.Autosize>
            </>
          )}
        </Stack>
      )}
    </Drawer>
  );
}
