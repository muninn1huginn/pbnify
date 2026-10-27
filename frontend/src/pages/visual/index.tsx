/** The Visual Editor's workspace (docs/AI_VISUAL_EDITOR_IMPLEMENTATION_PLAN.md): an AI site's page on a canvas, its
 * blocks in the Navigator, the selected one in the Inspector, per breakpoint. Edits are local until Save draft, which
 * makes the page's next revision (the AI Generator's own edit, under its lock); undo and redo work on every change,
 * an unsaved page is kept in this browser to recover. History, preview and publishing are the Content editor's. */
import { ActionIcon, Alert, Anchor, Badge, Box, Button, Center, Drawer, Group, Loader, Menu, ScrollArea, SegmentedControl, Select, Stack, Tabs, Text, Tooltip, UnstyledButton } from "@mantine/core";
import {
  IconArrowBackUp,
  IconArrowDown,
  IconArrowForwardUp,
  IconArrowLeft,
  IconArrowUp,
  IconCopy,
  IconDeviceFloppy,
  IconDots,
  IconEye,
  IconHistory,
  IconPlus,
  IconRocket,
  IconTrash,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, type SiteDetail } from "../../api";
import { ago, Loading } from "../../components/common";
import { notifications } from "@mantine/notifications";
import { contentApi } from "../content/api";
import { type Block, type Breakpoint, type PageDoc, type VisualDoc, visualApi } from "./api";
import Canvas from "./Canvas";
import Inspector from "./Inspector";
import { newId } from "./style";

// Messages at the bottom: the editor's toolbar is at the top
const notifyOk = (message: string) => notifications.show({ color: "teal", message, position: "bottom-right" });
const notifyError = (e: unknown) =>
  notifications.show({ color: "red", title: "Error", message: e instanceof Error ? e.message : String(e), position: "bottom-right" });

type History = { past: VisualDoc[]; future: VisualDoc[]; group: string; at: number };
const GROUP_MS = 800; // typing in one field is one step of undo

const words = (b: Block) => (b.text || b.items?.join(", ") || b.qa?.[0]?.q || "").slice(0, 60);
const storeKey = (site: number, path: string) => `pbnify:ve:${site}:${path}`;
const same = (a: VisualDoc | null, b: VisualDoc | null) => JSON.stringify(a) === JSON.stringify(b);
const docOf = (p: PageDoc): VisualDoc => ({ schema_version: p.schema_version, title: p.title, description: p.description, summary: p.summary, blocks: p.blocks });

function readStored(site: number, path: string): { revision: number; doc: VisualDoc } | null {
  try {
    const raw = localStorage.getItem(storeKey(site, path));
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function Editor({ site, path, info, siteName, onPath }: { site: number; path: string; info: NonNullable<ReturnType<typeof useInfo>["data"]>; siteName: string; onPath: (p: string) => void }) {
  const qc = useQueryClient();
  const page = useQuery({ queryKey: ["visual", site, "page", path], queryFn: () => visualApi.open(site, path), refetchOnWindowFocus: false });
  const canvas = useQuery({ queryKey: ["visual", site, "canvas", page.data?.revision], queryFn: () => visualApi.canvas(site), enabled: !!page.data, refetchOnWindowFocus: false });
  const [saved, setSaved] = useState<PageDoc | null>(null);
  const [doc, setDoc] = useState<VisualDoc | null>(null);
  const [hist, setHist] = useState<History>({ past: [], future: [], group: "", at: 0 });
  const [selected, setSelected] = useState<string | null>(null);
  const [bp, setBp] = useState<Breakpoint>("base");
  const [zoom, setZoom] = useState("1");
  const [tab, setTab] = useState<string | null>("navigator");
  const [rendered, setRendered] = useState<Record<string, string>>({});
  const [css, setCss] = useState("");
  const [renderError, setRenderError] = useState("");
  const [recover, setRecover] = useState<VisualDoc | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [conflict, setConflict] = useState(false);
  const dragged = useRef<string | null>(null);
  // One block's menu at a time: a menu that came back open beside another would act on the wrong block
  const [menuFor, setMenuFor] = useState<string | null>(null);

  // the page as saved: what the editor starts from (and an unsaved copy of it to recover, if this browser has one)
  useEffect(() => {
    if (!page.data) return;
    setSaved(page.data);
    setDoc(docOf(page.data));
    setHist({ past: [], future: [], group: "", at: 0 });
    setConflict(false);
    const stored = readStored(site, path);
    setRecover(stored && stored.revision === page.data.revision && !same(stored.doc, docOf(page.data)) ? stored.doc : null);
  }, [page.data, site, path]);

  const dirty = !!doc && !!saved && !same(doc, docOf(saved));
  useEffect(() => {
    if (!saved || !doc) return;
    try {
      if (dirty) localStorage.setItem(storeKey(site, path), JSON.stringify({ revision: saved.revision, doc }));
      else localStorage.removeItem(storeKey(site, path));
    } catch {
      /* private mode: nothing to recover from, the editor works the same */
    }
  }, [doc, dirty, saved, site, path]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const change = useCallback(
    (next: VisualDoc, group = "") => {
      if (!doc) return;
      setHist((h) => {
        const now = Date.now();
        const merge = group && group === h.group && now - h.at < GROUP_MS;
        return { past: merge ? h.past : [...h.past.slice(-99), doc], future: [], group, at: now };
      });
      setDoc(next);
    },
    [doc],
  );
  const undo = useCallback(() => {
    if (!doc || !hist.past.length) return;
    setHist((h) => ({ past: h.past.slice(0, -1), future: [doc, ...h.future], group: "", at: 0 }));
    setDoc(hist.past[hist.past.length - 1]);
  }, [doc, hist]);
  const redo = useCallback(() => {
    if (!doc || !hist.future.length) return;
    setHist((h) => ({ past: [...h.past, doc], future: h.future.slice(1), group: "", at: 0 }));
    setDoc(hist.future[0]);
  }, [doc, hist]);

  // live canvas: the blocks rendered by the site's builder (debounced), their CSS
  useEffect(() => {
    if (!doc) return;
    const t = setTimeout(() => {
      visualApi
        .render(site, doc.blocks)
        .then((r) => (setRendered(r.blocks), setCss(r.css), setRenderError("")))
        .catch((e) => setRenderError(e instanceof Error ? e.message : String(e)));
    }, 200);
    return () => clearTimeout(t);
  }, [doc?.blocks, site]); // eslint-disable-line react-hooks/exhaustive-deps

  const save = useMutation({
    mutationFn: () => visualApi.save(site, path, doc!, saved!.revision),
    onSuccess: (p) => {
      qc.setQueryData(["visual", site, "page", path], p);
      notifyOk(p.revision === saved?.revision ? "Nothing changed" : "Saved as a draft revision: publish it to put it live");
    },
    onError: (e) => {
      const text = e instanceof Error ? e.message : String(e);
      if (/reload|changed since/i.test(text)) setConflict(true);
      notifyError(e);
    },
  });
  const publish = useMutation({
    mutationFn: () => contentApi.publish(site, [path]),
    onSuccess: (r) => notifyOk(r.job ? `Publishing: job #${r.job}${r.release ? `, release ${r.release}` : ""}` : "Published"),
    onError: notifyError,
  });
  const preview = useMutation({ mutationFn: () => contentApi.preview(site), onSuccess: (r) => r.url && window.open(`${r.url}${path.replace(/^\//, "")}`, "_blank", "noopener"), onError: notifyError });
  const history = useQuery({ queryKey: ["content", site, "history", path], queryFn: () => contentApi.history(site, path), enabled: historyOpen });
  const restore = useMutation({
    mutationFn: (rev: number) => contentApi.restore(site, path, rev),
    onSuccess: () => (setHistoryOpen(false), qc.invalidateQueries({ queryKey: ["visual", site, "page", path] }), notifyOk("Restored as a new revision")),
    onError: notifyError,
  });

  // keyboard: undo, redo, save; Delete removes the selected block (not while typing)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement)?.closest?.("input, textarea, [contenteditable]");
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (dirty && !save.isPending) save.mutate();
      } else if (mod && e.key.toLowerCase() === "z" && !typing) {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
      } else if (mod && e.key.toLowerCase() === "y" && !typing) {
        e.preventDefault();
        redo();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dirty, save, undo, redo]);

  const blocks = useMemo(() => doc?.blocks ?? [], [doc]);
  const order = useMemo(() => blocks.map((b) => b.id), [blocks]);
  const block = blocks.find((b) => b.id === selected) ?? null;
  if (page.isLoading || !doc || !saved) return <Loading />;
  if (page.isError) return <Alert color="red">{page.error instanceof Error ? page.error.message : "This page cannot be opened"}</Alert>;

  const setBlocks = (next: Block[], group = "") => change({ ...doc, blocks: next }, group);
  const index = (id: string) => blocks.findIndex((b) => b.id === id);
  const move = (id: string, to: number) => {
    const from = index(id);
    if (from < 0 || to < 0 || to >= blocks.length || from === to) return;
    const next = [...blocks];
    const [b] = next.splice(from, 1);
    next.splice(to, 0, b);
    setBlocks(next);
  };
  const remove = (id: string) => {
    setBlocks(blocks.filter((b) => b.id !== id));
    setSelected(null);
  };
  const duplicate = (id: string) => {
    const i = index(id);
    const copy = { ...structuredClone(blocks[i]), id: newId(new Set(order)) };
    setBlocks([...blocks.slice(0, i + 1), copy, ...blocks.slice(i + 1)]);
    setSelected(copy.id);
  };
  const add = (type: Block["type"]) => {
    const proto = info.schema.blocks.find((b) => b.type === type)!.new;
    const b = { ...structuredClone(proto), id: newId(new Set(order)) } as Block;
    const at = selected ? index(selected) + 1 : blocks.length;
    setBlocks([...blocks.slice(0, at), b, ...blocks.slice(at)]);
    setSelected(b.id);
    setTab("navigator");
  };
  const width = info.schema.breakpoints.find((b) => b.key === bp)?.canvas ?? 1280;
  const status = save.isPending ? ["Saving…", "blue"] : save.isError && !dirty ? ["Save failed", "red"] : dirty ? ["Unsaved", "yellow"] : ["Saved", "teal"];

  return (
    <Box style={{ position: "fixed", inset: 0, zIndex: 300, background: "var(--mantine-color-body)", display: "flex", flexDirection: "column" }}>
      {/* top bar */}
      <Group justify="space-between" px="sm" py={6} wrap="nowrap" style={{ borderBottom: "1px solid var(--mantine-color-default-border)" }}>
        <Group gap="xs" wrap="nowrap">
          <Tooltip label="Back to the site">
            <ActionIcon component={Link} to={`/sites/${site}`} variant="subtle" onClick={(e) => dirty && !window.confirm("Leave the editor? Unsaved changes stay in this browser to recover.") && e.preventDefault()}>
              <IconArrowLeft size={18} />
            </ActionIcon>
          </Tooltip>
          <Text fw={600} size="sm">
            {siteName}
          </Text>
          <Select
            size="xs"
            w={260}
            searchable
            data={info.pages.map((p) => ({ value: p.path, label: `${p.title} · ${p.path}` }))}
            value={path}
            allowDeselect={false}
            onChange={(v) => v && v !== path && (!dirty || window.confirm("Open another page? Unsaved changes of this one stay in this browser to recover.")) && onPath(v)}
          />
          <Badge color={status[1]} variant="light">
            {status[0]}
          </Badge>
          <Text size="xs" c="dimmed" visibleFrom="lg">
            r{saved.revision} · {saved.status}
          </Text>
        </Group>
        <Group gap={4} wrap="nowrap">
          <Tooltip label="Undo (Ctrl+Z)">
            <ActionIcon variant="subtle" disabled={!hist.past.length} onClick={undo} aria-label="Undo">
              <IconArrowBackUp size={18} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Redo (Ctrl+Shift+Z)">
            <ActionIcon variant="subtle" disabled={!hist.future.length} onClick={redo} aria-label="Redo">
              <IconArrowForwardUp size={18} />
            </ActionIcon>
          </Tooltip>
          <SegmentedControl size="xs" value={bp} onChange={(v) => setBp(v as Breakpoint)} data={info.schema.breakpoints.map((b) => ({ value: b.key, label: b.label }))} />
          <Text size="xs" c="dimmed" w={60} ta="right">
            {width}px
          </Text>
          <Select size="xs" w={78} value={zoom} onChange={(v) => v && setZoom(v)} data={["0.5", "0.75", "1"].map((z) => ({ value: z, label: `${Number(z) * 100}%` }))} allowDeselect={false} aria-label="Zoom" />
        </Group>
        <Group gap={6} wrap="nowrap">
          <Tooltip label="The site as it will be, with the saved drafts">
            <ActionIcon variant="light" loading={preview.isPending} onClick={() => preview.mutate()} aria-label="Preview">
              <IconEye size={18} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Version history">
            <ActionIcon variant="light" onClick={() => setHistoryOpen(true)} aria-label="History">
              <IconHistory size={18} />
            </ActionIcon>
          </Tooltip>
          <Button size="xs" leftSection={<IconDeviceFloppy size={14} />} disabled={!dirty || !!renderError} loading={save.isPending} onClick={() => save.mutate()}>
            Save draft
          </Button>
          {info.can_publish && (
            <Tooltip label="Approves the edited page, builds and approves a release and deploys it">
              <Button size="xs" color="teal" variant="light" leftSection={<IconRocket size={14} />} disabled={dirty || saved.status === "published"} loading={publish.isPending} onClick={() => window.confirm(`Publish ${path}?`) && publish.mutate()}>
                Publish
              </Button>
            </Tooltip>
          )}
        </Group>
      </Group>
      {(recover || conflict || renderError) && (
        <Stack gap={4} px="sm" pt={6}>
          {recover && (
            <Alert color="blue" variant="light" p={6}>
              <Group gap="xs">
                <Text size="sm">This browser has unsaved changes of this page.</Text>
                <Button size="compact-xs" onClick={() => (change(recover), setRecover(null))}>
                  Recover them
                </Button>
                <Button size="compact-xs" variant="subtle" onClick={() => (localStorage.removeItem(storeKey(site, path)), setRecover(null))}>
                  Discard
                </Button>
              </Group>
            </Alert>
          )}
          {conflict && (
            <Alert color="orange" variant="light" p={6}>
              <Group gap="xs">
                <Text size="sm">The page was saved elsewhere since you opened it: your changes cannot overwrite that.</Text>
                <Button size="compact-xs" variant="light" onClick={() => qc.invalidateQueries({ queryKey: ["visual", site, "page", path] })}>
                  Reload the saved page
                </Button>
              </Group>
            </Alert>
          )}
          {renderError && (
            <Alert color="red" variant="light" p={6}>
              <Text size="sm">{renderError}</Text>
            </Alert>
          )}
        </Stack>
      )}
      <div style={{ flex: 1, display: "grid", gridTemplateColumns: "260px 1fr 320px", minHeight: 0 }}>
        {/* left panel */}
        <Box style={{ borderRight: "1px solid var(--mantine-color-default-border)", minHeight: 0, display: "flex", flexDirection: "column" }}>
          <Tabs value={tab} onChange={setTab} style={{ display: "flex", flexDirection: "column", minHeight: 0, flex: 1 }}>
            <Tabs.List grow>
              <Tabs.Tab value="pages">Pages</Tabs.Tab>
              <Tabs.Tab value="navigator">Navigator</Tabs.Tab>
              <Tabs.Tab value="add">Add</Tabs.Tab>
            </Tabs.List>
            <Tabs.Panel value="pages" style={{ flex: 1, minHeight: 0 }}>
              <ScrollArea h="100%" p={6}>
                {info.pages.map((p) => (
                  <UnstyledButton key={p.path} w="100%" p={6} style={{ borderRadius: 4, background: p.path === path ? "var(--mantine-color-default-hover)" : undefined }} onClick={() => p.path !== path && (!dirty || window.confirm("Open another page?")) && onPath(p.path)}>
                    <Text size="sm" truncate>
                      {p.title}
                    </Text>
                    <Text size="xs" c="dimmed" truncate>
                      {p.path} · {p.status}
                    </Text>
                  </UnstyledButton>
                ))}
              </ScrollArea>
            </Tabs.Panel>
            <Tabs.Panel value="navigator" style={{ flex: 1, minHeight: 0 }}>
              <ScrollArea h="100%" p={6}>
                <UnstyledButton w="100%" p={6} onClick={() => setSelected(null)} style={{ borderRadius: 4, background: !selected ? "var(--mantine-color-default-hover)" : undefined }}>
                  <Text size="sm" fw={600}>
                    Page
                  </Text>
                </UnstyledButton>
                {blocks.map((b, i) => (
                  <Group
                    key={b.id}
                    gap={4}
                    wrap="nowrap"
                    pl={14}
                    pr={2}
                    py={4}
                    draggable
                    onDragStart={() => (dragged.current = b.id)}
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={() => dragged.current && move(dragged.current, i)}
                    style={{ borderRadius: 4, cursor: "grab", background: b.id === selected ? "var(--mantine-color-violet-light)" : undefined }}
                    data-testid={`nav-${b.id}`}
                  >
                    <UnstyledButton onClick={() => setSelected(b.id)} style={{ flex: 1, minWidth: 0 }}>
                      <Text size="xs" c="dimmed">
                        {info.schema.blocks.find((x) => x.type === b.type)?.label}
                        {b.style ? " · styled" : ""}
                      </Text>
                      <Text size="sm" truncate>
                        {words(b) || "—"}
                      </Text>
                    </UnstyledButton>
                    <Menu position="right-start" withinPortal returnFocus={false} opened={menuFor === b.id} onChange={(open) => setMenuFor(open ? b.id : null)}>
                      <Menu.Target>
                        <ActionIcon size="sm" variant="subtle" color="gray" aria-label="Block actions">
                          <IconDots size={14} />
                        </ActionIcon>
                      </Menu.Target>
                      <Menu.Dropdown>
                        <Menu.Item leftSection={<IconArrowUp size={14} />} disabled={i === 0} onClick={() => move(b.id, i - 1)}>
                          Move up
                        </Menu.Item>
                        <Menu.Item leftSection={<IconArrowDown size={14} />} disabled={i === blocks.length - 1} onClick={() => move(b.id, i + 1)}>
                          Move down
                        </Menu.Item>
                        <Menu.Item leftSection={<IconCopy size={14} />} onClick={() => duplicate(b.id)}>
                          Duplicate
                        </Menu.Item>
                        <Menu.Item leftSection={<IconTrash size={14} />} color="red" disabled={blocks.length === 1} onClick={() => remove(b.id)}>
                          Delete
                        </Menu.Item>
                      </Menu.Dropdown>
                    </Menu>
                  </Group>
                ))}
              </ScrollArea>
            </Tabs.Panel>
            <Tabs.Panel value="add" style={{ flex: 1, minHeight: 0 }}>
              <Stack gap={6} p="xs">
                <Text size="xs" c="dimmed">
                  Inserted {selected ? "after the selected block" : "at the end of the page"}.
                </Text>
                {info.schema.blocks.map((b) => (
                  <Button key={b.type} variant="default" size="xs" justify="start" leftSection={<IconPlus size={14} />} onClick={() => add(b.type)}>
                    {b.label}
                  </Button>
                ))}
              </Stack>
            </Tabs.Panel>
          </Tabs>
        </Box>
        {/* canvas */}
        <Box style={{ minHeight: 0, minWidth: 0 }}>
          {canvas.isLoading ? (
            <Center h="100%">
              <Loader size="sm" />
            </Center>
          ) : (
            <Canvas src={canvas.data?.url ? `${canvas.data.url}${path.replace(/^\//, "")}` : null} width={width} zoom={Number(zoom)} order={order} rendered={rendered} css={css} selected={selected} onSelect={setSelected} />
          )}
        </Box>
        {/* inspector */}
        <Box style={{ borderLeft: "1px solid var(--mantine-color-default-border)", minHeight: 0 }}>
          <Inspector
            doc={doc}
            block={block}
            breakpoint={bp}
            schema={info.schema}
            onBlock={(b, group) => setBlocks(blocks.map((x) => (x.id === b.id ? b : x)), group)}
            onPage={(fields, group) => change({ ...doc, ...fields }, group)}
          />
        </Box>
      </div>
      <Drawer opened={historyOpen} onClose={() => setHistoryOpen(false)} position="right" size="md" title={`History of ${path}`} zIndex={400}>
        {!history.data ? (
          <Loading />
        ) : (
          <Stack gap={4}>
            {history.data.revisions.map((r) => (
              <Group key={r.id} justify="space-between" wrap="nowrap" p={6} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }}>
                <div style={{ minWidth: 0 }}>
                  <Text size="sm">
                    r{r.number} {r.current && <Badge size="xs">current</Badge>} {r.published && <Badge size="xs" color="teal">published</Badge>}
                  </Text>
                  <Text size="xs" c="dimmed" truncate>
                    {r.author} · {ago(r.created_at)} · {r.note}
                  </Text>
                </div>
                {!r.current && (
                  <Button size="compact-xs" variant="light" loading={restore.isPending} disabled={dirty} onClick={() => restore.mutate(r.id)}>
                    Restore
                  </Button>
                )}
              </Group>
            ))}
            {dirty && (
              <Text size="xs" c="dimmed">
                Save or undo your changes before restoring an earlier version.
              </Text>
            )}
          </Stack>
        )}
      </Drawer>
    </Box>
  );
}

const useInfo = (site: number) => useQuery({ queryKey: ["visual", site, "info"], queryFn: () => visualApi.info(site) });

export default function VisualEditorPage() {
  const site = Number(useParams().id);
  const [params, setParams] = useSearchParams();
  const info = useInfo(site);
  const detail = useQuery({ queryKey: ["site", site], queryFn: () => api<SiteDetail>(`/sites/${site}/`) });
  if (!info.data) return <Loading />;
  const name = detail.data?.domain_name ?? `site #${site}`;
  if (info.data.support.level !== "native")
    return (
      <Stack maw={720}>
        <Anchor component={Link} to={`/sites/${site}`}>
          ← {name}
        </Anchor>
        <Alert color={info.data.support.level === "limited" ? "blue" : "gray"} title={info.data.support.level === "limited" ? "Limited support" : "Not supported"}>
          {info.data.support.reason}
          {info.data.support.content && (
            <Button component={Link} to={`/sites/${site}/content`} size="xs" variant="light" mt="sm" display="block" w="fit-content">
              Open Content
            </Button>
          )}
        </Alert>
      </Stack>
    );
  const path = params.get("path") ?? info.data.pages[0]?.path;
  if (!path) return <Alert color="gray">This site has no pages to edit yet.</Alert>;
  return <Editor key={path} site={site} path={path} info={info.data} siteName={name} onPath={(p) => setParams({ path: p })} />;
}
