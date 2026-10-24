/** AI Rewrite (stage 3b): one block of a page rewritten as asked, proposed with the before and after, applied by the
 * next build only once accepted. Blocks are as the build has them: translated, before the replacement rules. */
import { Badge, Button, Card, Group, Modal, Select, SimpleGrid, Stack, Text, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, patch, post, type BlockRewrite, type Migration, type MigrationPageRow } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";

const COLORS: Record<BlockRewrite["status"], string> = { writing: "blue", proposed: "yellow", accepted: "green", rejected: "gray", failed: "red" };

type Blocks = { blocks: { text: string; rewrites: BlockRewrite[] }[]; stale: BlockRewrite[] };

function Block({ m, page, lang, text, rewrites }: { m: Migration; page: string; lang: string; text: string; rewrites: BlockRewrite[] }) {
  const qc = useQueryClient();
  const [instruction, setInstruction] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["migration-blocks", m.site, page, lang] });
  const ask = useMutation({
    mutationFn: () => post<BlockRewrite>(`/sites/${m.site}/migration/rewrites/`, { page: Number(page), lang, text, instruction }),
    onSuccess: () => (setInstruction(""), refresh()),
    onError: notifyError,
  });
  const review = useMutation({
    mutationFn: (v: { id: number; status: "accepted" | "rejected" }) => patch<BlockRewrite>(`/sites/${m.site}/migration/rewrites/${v.id}/`, { status: v.status }),
    onSuccess: (r) => (notifyOk(r.status === "accepted" ? "Accepted: it goes in at the next build (Import)" : "Rejected"), refresh()),
    onError: notifyError,
  });
  return (
    <Card withBorder padding="sm">
      <Stack gap="xs">
        <Text size="sm">{text}</Text>
        {rewrites.map((r) => (
          <SimpleGrid key={r.id} cols={{ base: 1, md: 2 }} spacing="xs">
            <Text size="xs" c="dimmed">
              “{r.instruction}”{" "}
              <Badge size="xs" color={COLORS[r.status]}>
                {r.status}
              </Badge>
              {r.error && ` ${r.error}`}
            </Text>
            <Stack gap={4}>
              {r.target && (
                <Text size="sm" bg="var(--mantine-color-green-light)" p={4}>
                  {r.target}
                </Text>
              )}
              {(r.status === "proposed" || r.status === "rejected") && (
                <Group gap="xs">
                  <Button size="compact-xs" onClick={() => review.mutate({ id: r.id, status: "accepted" })}>
                    Accept
                  </Button>
                  {r.status === "proposed" && (
                    <Button size="compact-xs" variant="subtle" color="gray" onClick={() => review.mutate({ id: r.id, status: "rejected" })}>
                      Reject
                    </Button>
                  )}
                </Group>
              )}
            </Stack>
          </SimpleGrid>
        ))}
        <Group gap="xs">
          <TextInput
            size="xs"
            style={{ flex: 1 }}
            placeholder="What to change: shorter, friendlier, mention free delivery…"
            value={instruction}
            onChange={(e) => setInstruction(e.currentTarget.value)}
          />
          <Button size="xs" variant="light" onClick={() => ask.mutate()} loading={ask.isPending} disabled={!instruction.trim()}>
            Rewrite
          </Button>
        </Group>
      </Stack>
    </Card>
  );
}

export function RewriteModal({ m, onClose }: { m: Migration; onClose: () => void }) {
  const [page, setPage] = useState<string | null>(null);
  const langs = [{ value: "", label: "Original" }, ...(m.translate ? m.target_langs.map((l) => ({ value: l, label: l })) : [])];
  const [lang, setLang] = useState(m.translate && m.translate_mode === "replace" ? m.target_langs[0] : "");
  const pages = useQuery({ queryKey: ["migration-pages", m.site, "saved"], queryFn: () => api<{ results: MigrationPageRow[] }>(`/sites/${m.site}/migration/pages/?status=saved`) });
  const blocks = useQuery({
    queryKey: ["migration-blocks", m.site, page, lang],
    enabled: !!page,
    queryFn: () => api<Blocks>(`/sites/${m.site}/migration/blocks/${page}/?lang=${encodeURIComponent(lang)}`),
    refetchInterval: (q) => (q.state.data?.blocks.some((b) => b.rewrites.some((r) => r.status === "writing")) ? 3000 : false),
  });
  return (
    <Modal opened onClose={onClose} title="AI Rewrite" size="80rem">
      <Stack>
        <Group grow>
          <Select label="Page" searchable data={(pages.data?.results ?? []).map((p) => ({ value: String(p.id), label: p.path }))} value={page} onChange={setPage} />
          <Select label="Version" data={langs} value={lang} onChange={(v) => setLang(v ?? "")} allowDeselect={false} />
        </Group>
        <Text size="xs" c="dimmed">
          Claude changes only the block it is asked to, keeps its links and formatting, and adds no facts. A rewrite is applied once accepted, at the next build.
        </Text>
        {!!blocks.data?.stale.length && (
          <Text size="sm" c="orange">
            {blocks.data.stale.length} accepted rewrite(s) no longer apply: their block changed since.
          </Text>
        )}
        {page && blocks.data?.blocks.map((b) => <Block key={b.text} m={m} page={page} lang={lang} text={b.text} rewrites={b.rewrites} />)}
      </Stack>
    </Modal>
  );
}
