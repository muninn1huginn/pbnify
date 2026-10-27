/** Every saved revision of a page: compare any of them with the current one, restore one as a new revision. The
 * Content editor's and the Visual Editor's (there, the current revision is the page as saved, and restoring waits for
 * unsaved changes: blocked). */
import { Badge, Button, Drawer, Group, ScrollArea, Stack, Text, UnstyledButton } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { Suspense, lazy, useState } from "react";

import { ago, fmtDate, Loading } from "../../components/common";
import { contentApi, type Doc, type HistoryRow } from "./api";

const DiffView = lazy(() => import("../../files/editors").then((m) => ({ default: m.DiffView })));

export const asText = (d: Doc) => `<title>${d.title}</title>\n<meta description="${d.description}">\n${d.summary ? `<summary>${d.summary}</summary>\n` : ""}\n${d.body.replace(/></g, ">\n<")}`;

export default function History({ site, path, current, original, opened, onClose, onRestore, restoring, blocked, zIndex }: {
  site: number;
  path: string;
  /** the page as it is now (the current revision's when not given) */
  current?: Doc;
  /** the page before any edit (restored sites), compared with when there is no older revision */
  original: Doc | null;
  opened: boolean;
  onClose: () => void;
  onRestore: (revision: number) => void;
  restoring: boolean;
  /** why no revision can be restored now */
  blocked?: string;
  zIndex?: number;
}) {
  const { data } = useQuery({ queryKey: ["content", site, "history", path], queryFn: () => contentApi.history(site, path), enabled: opened });
  const [picked, setPicked] = useState<HistoryRow | null>(null);
  const rows = data?.revisions ?? [];
  const shown = picked ?? rows.find((r) => !r.current) ?? null;
  const now = current ?? rows.find((r) => r.current)?.document;
  return (
    <Drawer opened={opened} onClose={onClose} position="right" size="xl" title={`History of ${path}`} zIndex={zIndex}>
      {!data ? (
        <Loading />
      ) : rows.length === 0 ? (
        <Text size="sm" c="dimmed">
          No edits yet: the page is as it was made.
        </Text>
      ) : (
        <Stack gap="sm">
          <ScrollArea.Autosize mah={220}>
            <Stack gap={2}>
              {rows.map((r) => (
                <UnstyledButton
                  key={r.id}
                  onClick={() => setPicked(r)}
                  p={6}
                  style={{ borderRadius: 4, background: shown?.id === r.id ? "var(--mantine-primary-color-light)" : undefined }}
                >
                  <Group justify="space-between" wrap="nowrap">
                    <Text size="sm">
                      <b>r{r.number}</b> · {r.author} · {r.note || "edited"}
                    </Text>
                    <Group gap={4} wrap="nowrap">
                      {r.current && <Badge size="xs">current</Badge>}
                      {r.published && (
                        <Badge size="xs" color="teal">
                          published
                        </Badge>
                      )}
                      <Text size="xs" c="dimmed" title={fmtDate(r.created_at)}>
                        {ago(r.created_at)}
                      </Text>
                    </Group>
                  </Group>
                </UnstyledButton>
              ))}
            </Stack>
          </ScrollArea.Autosize>
          {(shown || original) && now && (
            <>
              <Group justify="space-between">
                <Text size="sm">
                  {shown ? `r${shown.number}` : "The page before any edit"} (left) against the page as it is now (right)
                </Text>
                {shown && !shown.current && (
                  <Button size="xs" variant="light" loading={restoring} disabled={!!blocked} title={blocked} onClick={() => onRestore(shown.id)}>
                    Restore r{shown.number}
                  </Button>
                )}
              </Group>
              <div style={{ height: 460, border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }}>
                <Suspense fallback={<Loading />}>
                  <DiffView a={asText(shown ? shown.document : original!)} b={asText(now)} language="html" />
                </Suspense>
              </div>
              {blocked && (
                <Text size="xs" c="dimmed">
                  {blocked}
                </Text>
              )}
            </>
          )}
        </Stack>
      )}
    </Drawer>
  );
}
