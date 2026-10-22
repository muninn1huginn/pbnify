import {
  ActionIcon,
  Alert,
  Badge,
  Box,
  Button,
  Drawer,
  Group,
  List,
  Loader,
  NumberInput,
  Paper,
  SegmentedControl,
  Select,
  Stack,
  Tabs,
  Text,
  Textarea,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Suspense, lazy, useEffect, useState } from "react";

import { api, patch, post, type AiBlock, type AiBlockType, type AiContent, type AiMediaRef, type AiPageDetail } from "../../api";
import { fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { useMedia } from "./Media";
import { SeoPanel } from "./Seo";
import { BlocksView, PageBadge, contentText, useAiInvalidate } from "./shared";

const DiffView = lazy(() => import("../../files/editors").then((m) => ({ default: m.DiffView })));

const EMPTY_BLOCK: AiBlock = { type: "paragraph", text: "", level: 0, items: [], qa: [], href: "" };

export function PageDrawer({ pageId, canApprove, onClose, tab: firstTab = "preview" }: { pageId: number; canApprove: boolean; onClose: () => void; tab?: string }) {
  const invalidate = useAiInvalidate();
  const qc = useQueryClient();
  const page = useQuery({
    queryKey: ["ai-page", pageId],
    queryFn: () => api<AiPageDetail>(`/ai-generator/pages/${pageId}/`),
    refetchInterval: (q) => (q.state.data?.status === "generating" ? 2500 : false),
  });
  const [tab, setTab] = useState<string | null>(firstTab);
  const [draft, setDraft] = useState<AiContent | null>(null);
  const [notes, setNotes] = useState("");
  const p = page.data;
  const current = p?.revisions.find((r) => r.id === p.current_revision);
  useEffect(() => {
    if (current) setDraft(structuredClone(current.content));
  }, [current?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const done = (message: string) => (d: AiPageDetail) => {
    notifyOk(message);
    invalidate();
    page.refetch();
    if (d.current_revision !== p?.current_revision) setTab("preview");
  };
  const save = useMutation({
    mutationFn: () => patch<AiPageDetail>(`/ai-generator/pages/${pageId}/`, { content: draft, base_revision: p?.current_revision }),
    onSuccess: done("Saved as a new revision"),
    onError: notifyError,
  });
  const action = useMutation({
    mutationFn: (a: "approve" | "reject" | "regenerate") =>
      post<AiPageDetail>(`/ai-generator/pages/${pageId}/${a}/`, a === "approve" ? { revision: p?.current_revision, notes } : { notes }),
    onSuccess: (d, a) => {
      done({ approve: "Approved", reject: "Sent back to review", regenerate: "Written again" }[a])(d);
      qc.invalidateQueries({ queryKey: ["ai-brief", "page", pageId] });
    },
    onError: notifyError,
  });

  return (
    <Drawer opened onClose={onClose} position="right" size="min(1100px, 100%)" title={p ? `${p.title} · ${p.locale}` : "Page"}>
      {!p || !draft ? (
        <Loader />
      ) : (
        <Stack>
          <Group gap="xs">
            <PageBadge status={p.status} />
            <Badge variant="outline">{p.page_type}</Badge>
            <Badge variant="outline">/{p.slug}</Badge>
            {current && (
              <Text size="xs" c="dimmed">
                revision {current.number} · {current.author_kind === "ai" ? `Claude (${current.model})` : current.author} · {fmtDate(current.created_at)}
              </Text>
            )}
            {p.is_approved && <Badge color="teal">approved at this revision</Badge>}
          </Group>
          {p.error && <Alert color="red">{p.error}</Alert>}
          <QaList issues={p.qa.issues ?? []} score={p.qa.score} />
          <Tabs value={tab} onChange={setTab}>
            <Tabs.List>
              <Tabs.Tab value="preview">Preview</Tabs.Tab>
              <Tabs.Tab value="edit" disabled={!current}>
                Edit
              </Tabs.Tab>
              <Tabs.Tab value="history">Revisions ({p.revisions.length})</Tabs.Tab>
              <Tabs.Tab value="seo">SEO{p.qa.seo && p.qa.revision === p.current_revision ? ` · ${p.qa.seo.score}` : ""}</Tabs.Tab>
            </Tabs.List>
            <Tabs.Panel value="preview" pt="md">
              {current ? <Preview content={current.content} /> : <Text c="dimmed">No content yet.</Text>}
            </Tabs.Panel>
            <Tabs.Panel value="edit" pt="md">
              <ContentEditor value={draft} onChange={setDraft} siteId={p.site} />
              <Button mt="md" onClick={() => save.mutate()} loading={save.isPending}>
                Save as a new revision
              </Button>
              <Text size="xs" c="dimmed" mt={4}>
                Saving voids this page's approval and any release built with it.
              </Text>
            </Tabs.Panel>
            <Tabs.Panel value="history" pt="md">
              <History key={p.revisions.length} page={p} />
            </Tabs.Panel>
            <Tabs.Panel value="seo" pt="md">
              {tab === "seo" && (
                <SeoPanel
                  pageId={pageId}
                  hasContent={!!current}
                  onRegenerate={() => action.mutate("regenerate")}
                  regenerating={(action.isPending && action.variables === "regenerate") || p.status === "generating"}
                />
              )}
            </Tabs.Panel>
          </Tabs>
          <Paper withBorder p="sm">
            <Stack gap="xs">
              <Textarea label="Notes" description="Kept with the approval, or sent to Claude with Regenerate" autosize minRows={1} value={notes} onChange={(e) => setNotes(e.currentTarget.value)} />
              <Group>
                {canApprove ? (
                  <>
                    <Button color="teal" onClick={() => action.mutate("approve")} loading={action.isPending && action.variables === "approve"} disabled={!current || p.is_approved}>
                      Approve revision {current?.number}
                    </Button>
                    <Button variant="light" color="orange" onClick={() => action.mutate("reject")} disabled={!current}>
                      Reject
                    </Button>
                  </>
                ) : (
                  <Text size="sm" c="dimmed">
                    Approving needs the “Approve AI-generated pages” permission.
                  </Text>
                )}
                <Button variant="default" onClick={() => action.mutate("regenerate")} loading={action.isPending && action.variables === "regenerate"} disabled={p.status === "generating"}>
                  Regenerate
                </Button>
              </Group>
            </Stack>
          </Paper>
        </Stack>
      )}
    </Drawer>
  );
}

function QaList({ issues, score }: { issues: { severity: string; code: string; message: string }[]; score?: number }) {
  if (score === undefined) return null;
  return (
    <Alert color={issues.some((i) => i.severity === "blocker") ? "red" : issues.length ? "yellow" : "teal"} variant="light" title={`QA score ${score}`}>
      {issues.length ? (
        <List size="sm">
          {issues.map((i, n) => (
            <List.Item key={n}>
              <Badge size="xs" color={i.severity === "blocker" ? "red" : "yellow"} mr={6}>
                {i.severity}
              </Badge>
              {i.message}
            </List.Item>
          ))}
        </List>
      ) : (
        "No issues."
      )}
    </Alert>
  );
}

function Preview({ content }: { content: AiContent }) {
  const [width, setWidth] = useState("desktop");
  return (
    <Stack>
      <SegmentedControl w="fit-content" value={width} onChange={setWidth} data={["desktop", "mobile"]} />
      <Box style={{ width: width === "mobile" ? 375 : "100%", maxWidth: "100%", border: "1px solid var(--mantine-color-default-border)", padding: 16, borderRadius: 8 }}>
        <BlocksView content={content} />
      </Box>
      <Text size="xs" c="dimmed">
        Meta description: {content.meta_description || "—"}
      </Text>
    </Stack>
  );
}

function History({ page }: { page: AiPageDetail }) {
  const revs = page.revisions;
  const [a, setA] = useState<string | null>(revs[1] ? String(revs[1].id) : null);
  const [b, setB] = useState<string | null>(revs[0] ? String(revs[0].id) : null);
  const left = revs.find((r) => String(r.id) === a);
  const right = revs.find((r) => String(r.id) === b);
  const options = revs.map((r) => ({ value: String(r.id), label: `#${r.number} · ${r.author_kind === "ai" ? "Claude" : r.author} · ${r.note || fmtDate(r.created_at)}` }));
  return (
    <Stack>
      <Group grow>
        <Select label="Before" data={options} value={a} onChange={setA} />
        <Select label="After" data={options} value={b} onChange={setB} />
      </Group>
      {left && right ? (
        <Suspense fallback={<Loader />}>
          <DiffView a={contentText(left.content)} b={contentText(right.content)} language="markdown" />
        </Suspense>
      ) : (
        <Text c="dimmed">One revision so far.</Text>
      )}
      {page.approvals.length > 0 && (
        <List size="sm">
          {page.approvals.map((x, i) => (
            <List.Item key={i}>
              {x.decision} by {x.approver} · revision {x.revision} · {fmtDate(x.at)} {x.notes && `— ${x.notes}`}
            </List.Item>
          ))}
        </List>
      )}
    </Stack>
  );
}

const BLOCK_TYPES: AiBlockType[] = ["heading", "paragraph", "list", "faq", "callout", "cta", "quote"];

function ContentEditor({ value, onChange, siteId }: { value: AiContent; onChange: (c: AiContent) => void; siteId: number }) {
  const set = <K extends keyof AiContent>(k: K, v: AiContent[K]) => onChange({ ...value, [k]: v });
  const setBlock = (i: number, b: Partial<AiBlock>) => set("blocks", value.blocks.map((x, n) => (n === i ? { ...x, ...b } : x)));
  const move = (i: number, d: number) => {
    const blocks = [...value.blocks];
    const [b] = blocks.splice(i, 1);
    blocks.splice(i + d, 0, b);
    set("blocks", blocks);
  };
  return (
    <Stack>
      <TextInput label="Title" value={value.title} onChange={(e) => set("title", e.currentTarget.value)} />
      <Group grow>
        <TextInput label="Slug" value={value.slug} onChange={(e) => set("slug", e.currentTarget.value)} />
        <TextInput label="Meta description" value={value.meta_description} onChange={(e) => set("meta_description", e.currentTarget.value)} />
      </Group>
      <Textarea label="Summary" autosize minRows={2} value={value.summary} onChange={(e) => set("summary", e.currentTarget.value)} />
      {value.blocks.map((b, i) => (
        <Paper key={i} withBorder p="xs">
          <Group gap="xs" mb={6}>
            <Select size="xs" w={130} data={BLOCK_TYPES} value={b.type} onChange={(v) => v && setBlock(i, { type: v as AiBlockType, level: v === "heading" ? b.level || 2 : 0 })} allowDeselect={false} />
            {b.type === "heading" && <NumberInput size="xs" w={70} min={2} max={4} value={b.level} onChange={(v) => setBlock(i, { level: Number(v) || 2 })} />}
            {b.type === "cta" && <TextInput size="xs" placeholder="/about/" value={b.href} onChange={(e) => setBlock(i, { href: e.currentTarget.value })} />}
            <Group gap={2} ml="auto">
              <ActionIcon variant="subtle" size="sm" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Up">
                <IconArrowUp size={14} />
              </ActionIcon>
              <ActionIcon variant="subtle" size="sm" disabled={i === value.blocks.length - 1} onClick={() => move(i, 1)} aria-label="Down">
                <IconArrowDown size={14} />
              </ActionIcon>
              <Tooltip label="Remove the block">
                <ActionIcon variant="subtle" color="red" size="sm" onClick={() => set("blocks", value.blocks.filter((_, n) => n !== i))} aria-label="Remove">
                  <IconTrash size={14} />
                </ActionIcon>
              </Tooltip>
            </Group>
          </Group>
          <Textarea autosize minRows={b.type === "paragraph" ? 3 : 1} value={b.text} onChange={(e) => setBlock(i, { text: e.currentTarget.value })} />
          {b.type === "list" && (
            <Textarea mt={6} label="Items, one per line" autosize minRows={2} value={b.items.join("\n")} onChange={(e) => setBlock(i, { items: e.currentTarget.value.split("\n") })} />
          )}
          {b.type === "faq" && (
            <Textarea
              mt={6}
              label="Questions: “Q: …” then “A: …” lines"
              autosize
              minRows={2}
              value={b.qa.map((x) => `Q: ${x.q}\nA: ${x.a}`).join("\n")}
              onChange={(e) => setBlock(i, { qa: parseQa(e.currentTarget.value) })}
            />
          )}
        </Paper>
      ))}
      <Button variant="light" leftSection={<IconPlus size={14} />} w="fit-content" onClick={() => set("blocks", [...value.blocks, { ...EMPTY_BLOCK }])}>
        Add a block
      </Button>
      <ImagesEditor value={value.media ?? []} onChange={(m) => set("media", m)} siteId={siteId} />
    </Stack>
  );
}

function parseQa(text: string): { q: string; a: string }[] {
  const out: { q: string; a: string }[] = [];
  for (const line of text.split("\n")) {
    if (line.startsWith("Q:")) out.push({ q: line.slice(2).trim(), a: "" });
    else if (line.startsWith("A:") && out.length) out[out.length - 1].a = line.slice(2).trim();
  }
  return out;
}

function ImagesEditor({ value, onChange, siteId }: { value: AiMediaRef[]; onChange: (m: AiMediaRef[]) => void; siteId: number }) {
  const media = useMedia(siteId);
  const options = (media.data ?? []).map((a) => ({ value: String(a.id), label: `#${a.id} ${a.filename} (${a.status})` }));
  const setItem = (i: number, m: Partial<AiMediaRef>) => onChange(value.map((x, n) => (n === i ? { ...x, ...m } : x)));
  return (
    <Paper withBorder p="xs">
      <Text size="sm" fw={500}>
        Images
      </Text>
      <Text size="xs" c="dimmed" mb={6}>
        From the site's media library. Alt text is required; an image without confirmed rights blocks the page.
      </Text>
      {value.map((m, i) => (
        <Group key={i} align="flex-end" gap="xs" mb={6} wrap="wrap">
          <Select size="xs" label="Image" data={options} value={String(m.asset)} onChange={(v) => v && setItem(i, { asset: Number(v) })} w={220} allowDeselect={false} />
          <Select size="xs" label="Where" data={["hero", "inline"]} value={m.placement} onChange={(v) => v && setItem(i, { placement: v as "hero" | "inline" })} w={100} allowDeselect={false} />
          <TextInput size="xs" label="Alt text" value={m.alt} onChange={(e) => setItem(i, { alt: e.currentTarget.value })} w={220} />
          <TextInput size="xs" label="Caption" value={m.caption} onChange={(e) => setItem(i, { caption: e.currentTarget.value })} w={180} />
          <ActionIcon variant="subtle" color="red" onClick={() => onChange(value.filter((_, n) => n !== i))} aria-label="Remove the image">
            <IconTrash size={14} />
          </ActionIcon>
        </Group>
      ))}
      <Button
        size="xs"
        variant="light"
        disabled={!options.length}
        onClick={() => onChange([...value, { asset: Number(options[0].value), placement: value.length ? "inline" : "hero", alt: "", caption: "" }])}
      >
        Add an image
      </Button>
    </Paper>
  );
}
