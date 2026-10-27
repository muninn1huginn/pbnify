/** The Visual Editor's workspace: an AI site's page on a canvas, its
 * blocks in the Navigator, the selected one in the Inspector, per breakpoint. Edits are local until Save draft, which
 * makes the page's next revision (the AI Generator's own edit, under its lock); undo and redo work on every change,
 * an unsaved page is kept in this browser to recover. History (with each revision's diff), preview and publishing are
 * the Content editor's. */
import { ActionIcon, Alert, Anchor, Badge, Box, Breadcrumbs, Button, Center, Drawer, Group, Loader, Menu, ScrollArea, SegmentedControl, Select, Stack, Switch, Tabs, Text, TextInput, Tooltip, UnstyledButton } from "@mantine/core";
import {
  IconArrowBackUp,
  IconArrowDown,
  IconArrowForwardUp,
  IconArrowLeft,
  IconArrowUp,
  IconChevronDown,
  IconChevronRight,
  IconCopy,
  IconDevices,
  IconPencil,
  IconSearch,
  IconStar,
  IconStarFilled,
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
import { Loading } from "../../components/common";
import { notifications } from "@mantine/notifications";
import { contentApi } from "../content/api";
import RevisionHistory from "../content/History";
import { type Asset, type AssistantRun, type Block, type Breakpoint, type PageDoc, type VisualDoc, visualApi } from "./api";
import Assets from "./Assets";
import Assistant, { scopes, type Tried } from "./Assistant";
import Canvas from "./Canvas";
import { ComponentsTab, InstanceBox, lockedOf, materialize, useComponents } from "./Components";
import BatchAssistant from "./BatchAssistant";
import DesignPanel from "./DesignPanel";
import Inspector from "./Inspector";
import PageManager from "./PageManager";
import * as tree from "./tree";
import { newId } from "./style";

// Messages at the bottom: the editor's toolbar is at the top
const notifyOk = (message: string) => notifications.show({ color: "teal", message, position: "bottom-right" });
const notifyError = (e: unknown) =>
  notifications.show({ color: "red", title: "Error", message: e instanceof Error ? e.message : String(e), position: "bottom-right" });

const AUTOSAVE_MS = 8000; // after the last change
const BATCH_PAGES = 30; // a request on several pages: at most (apps/visualeditor/assistant/batch.py MAX_PAGES)
const RETRIES = [2000, 5000, 15000]; // a save that failed for another reason than a conflict is tried again

type History = { past: VisualDoc[]; future: VisualDoc[]; group: string; at: number };
const GROUP_MS = 800; // typing in one field is one step of undo

const words = (b: Block) =>
  (b.text || b.heading || b.items?.join(", ") || b.qa?.[0]?.q || b.rows?.[0]?.join(" · ") || b.tabs?.map((t) => t.label).join(" · ") || b.links?.map((x) => x.text).join(" · ") || (b.type === "icon" ? b.icon : "") || (b.type === "image" ? b.alt || `image #${b.asset}` : b.type === "divider" ? (b.line === false ? "space" : "line") : "")).slice(0, 60);
const storeKey = (site: number, path: string) => `pbnify:ve:${site}:${path}`;
// Add's groups of block types; a type not listed (a new one) is in "More"
const CATEGORIES: [string, Block["type"][]][] = [
  ["Text", ["heading", "paragraph", "list", "quote", "callout"]],
  ["Links and buttons", ["cta", "button", "link", "navigation", "card"]],
  ["Media and data", ["image", "icon", "table"]],
  ["Interactive", ["faq", "tabs"]],
  ["Layout", ["section", "divider"]],
];
// the blocks whose words are edited in place on the canvas (their "text": what the Inspector's Text field sets)
const IN_PLACE: Block["type"][] = ["heading", "paragraph", "callout", "quote", "cta", "button"];
function readFavourites(): string[] {
  try {
    return JSON.parse(localStorage.getItem("pbnify:ve:favourites") ?? "[]");
  } catch {
    return [];
  }
}
/** A ready section with new ids for it and its blocks. */
function withIds(b: Omit<Block, "id">, taken: Set<string>): Block {
  const id = newId(taken);
  taken.add(id);
  return { ...structuredClone(b), id, children: b.children?.map((c) => withIds(c, taken)) } as Block;
}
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
  // the canvas is the site as saved: a new revision or a new design is a new build
  const [designRev, setDesignRev] = useState(0);
  const [siteBatch, setSiteBatch] = useState(false); // the assistant on the whole site: a request on every page
  const design = useQuery({ queryKey: ["visual", site, "design"], queryFn: () => visualApi.design(site) }); // the spacing scale's unit
  const components = useComponents(site); // what each instance's component locks
  const canvas = useQuery({ queryKey: ["visual", site, "canvas", page.data?.revision, designRev], queryFn: () => visualApi.canvas(site), enabled: !!page.data, refetchOnWindowFocus: false });
  const [saved, setSaved] = useState<PageDoc | null>(null);
  const [doc, setDoc] = useState<VisualDoc | null>(null);
  const [hist, setHist] = useState<History>({ past: [], future: [], group: "", at: 0 });
  const [selected, setSelected] = useState<string | null>(null);
  const [bp, setBp] = useState<Breakpoint>("base");
  const [styleState, setStyleState] = useState<"normal" | "hover">("normal"); // the style edited: a width's, or hover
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
  const [panel, setPanel] = useState<string | null>("inspector");
  // the assistant's proposal on the canvas, not kept yet: autosave and Save wait for Keep or Discard
  const [tried, setTried] = useState<Tried | null>(null);
  const [navQuery, setNavQuery] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [addQuery, setAddQuery] = useState("");
  const [favourites, setFavourites] = useState<string[]>(readFavourites);
  const [canvasMenu, setCanvasMenu] = useState<{ id: string; x: number; y: number } | null>(null);
  const [viewports, setViewports] = useState<string | null>(null); // the preview's URL, shown at three widths

  // the page as saved: what the editor starts from (and an unsaved copy of it to recover, if this browser has one)
  const ownSave = useRef<number | null>(null); // the revision our own save made: it does not reset the editor
  useEffect(() => {
    if (!page.data) return;
    if (ownSave.current === page.data.revision) {
      setSaved(page.data);
      return;
    }
    setSaved(page.data);
    setDoc(docOf(page.data));
    setHist({ past: [], future: [], group: "", at: 0 });
    setTried(null);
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

  // the tried proposal undone by hand (Undo): discarded, as if Discard was pressed
  useEffect(() => {
    if (tried && doc === tried.before) {
      setTried(null);
      visualApi.assistantAction(site, tried.run.id, "discard").catch(() => undefined);
    }
  }, [doc, tried, site]);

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

  const [autosave, setAutosave] = useState(() => {
    try {
      return localStorage.getItem("pbnify:ve:autosave") !== "off";
    } catch {
      return true;
    }
  });
  const failures = useRef(0);
  const current = useRef<VisualDoc | null>(null);
  current.current = doc;
  const save = useMutation({
    mutationFn: ({ sent }: { sent: VisualDoc; auto: boolean }) => visualApi.save(site, path, sent, saved!.revision),
    onSuccess: (p, { sent, auto }) => {
      failures.current = 0;
      ownSave.current = p.revision;
      qc.setQueryData(["visual", site, "page", path], p);
      // what the server keeps (cleaned, ids) replaces the editor's only if nothing changed while it was saving
      if (same(current.current, sent)) setDoc(docOf(p));
      if (!auto) notifyOk(p.revision === saved?.revision ? "Nothing changed" : "Saved as a draft revision: publish it to put it live");
    },
    onError: (e, { auto }) => {
      const text = e instanceof Error ? e.message : String(e);
      if (/reload|changed since/i.test(text)) {
        setConflict(true); // never retried: the other save is kept
      } else if (auto && failures.current < RETRIES.length) {
        const wait = RETRIES[failures.current++];
        setTimeout(() => current.current && save.mutate({ sent: current.current, auto: true }), wait);
        return;
      }
      notifyError(e);
    },
  });
  const saveNow = (auto = false) => doc && save.mutate({ sent: doc, auto });
  // autosave: a while after the last change, not during a conflict, a refused style or a save already on its way
  useEffect(() => {
    if (!autosave || !dirty || conflict || renderError || save.isPending || tried || !doc) return;
    const t = setTimeout(() => save.mutate({ sent: doc, auto: true }), AUTOSAVE_MS);
    return () => clearTimeout(t);
  }, [autosave, dirty, conflict, renderError, doc, save.isPending, tried]); // eslint-disable-line react-hooks/exhaustive-deps — a change made while saving is saved after it
  const publish = useMutation({
    mutationFn: () => contentApi.publish(site, [path]),
    onSuccess: (r) => notifyOk(r.job ? `Publishing: job #${r.job}${r.release ? `, release ${r.release}` : ""}` : "Published"),
    onError: notifyError,
  });
  const preview = useMutation({ mutationFn: () => contentApi.preview(site), onSuccess: (r) => r.url && window.open(`${r.url}${path.replace(/^\//, "")}`, "_blank", "noopener"), onError: notifyError });
  const sideBySide = useMutation({ mutationFn: () => contentApi.preview(site), onSuccess: (r) => r.url && setViewports(`${r.url}${path.replace(/^\//, "")}`), onError: notifyError });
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
        if (dirty && !save.isPending && !tried) saveNow();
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
  const block = tree.find(blocks, selected);
  if (page.isLoading || !doc || !saved) return <Loading />;
  if (page.isError) return <Alert color="red">{page.error instanceof Error ? page.error.message : "This page cannot be opened"}</Alert>;

  const setBlocks = (next: Block[], group = "") => next !== blocks && change({ ...doc, blocks: next }, group);
  const remove = (id: string) => {
    setBlocks(tree.remove(blocks, id));
    setSelected(null);
  };
  const duplicate = (id: string) => {
    const { blocks: next, copy } = tree.duplicate(blocks, id);
    setBlocks(next);
    if (copy) setSelected(copy.id);
  };
  /** A new block: into the selected section, after the selected block (in its section), or at the end; into a
   * component's section only while its blocks are the instance's own (its slot open). An instance of a component may
   * go there too: a component in a component. */
  const insertBlock = (b: Block) => {
    const at = selected ? tree.locate(blocks, selected) : null;
    const open = (s: Block | undefined) => !!s && (!s.component || !lockedOf(components.data?.components.find((c) => c.ref === s.component?.ref)).has("children"));
    let next: Block[];
    if (at && block && tree.isSection(block) && !tree.isSection(b) && open(block)) next = tree.insert(blocks, block.id, (block.children ?? []).length, b);
    else if (at && at.parent !== null && !tree.isSection(b) && open(tree.find(blocks, at.parent) ?? undefined)) next = tree.insert(blocks, at.parent, at.index + 1, b);
    else if (at) next = tree.insert(blocks, null, (at.parent !== null ? tree.locate(blocks, at.parent)!.index : at.index) + 1, b);
    else next = tree.insert(blocks, null, blocks.length, b);
    setBlocks(next);
    setSelected(b.id);
    setTab("navigator");
  };
  /** An image of the library as a new block (its default alt text in the page's language, to be checked). */
  const insertImage = (a: Asset) => {
    const locale = info.pages.find((p) => p.path === path)?.locale ?? "";
    const alt = a.alt[locale] ?? Object.values(a.alt)[0] ?? "";
    insertBlock({ id: newId(tree.allIds(blocks)), type: "image", asset: a.id, alt, caption: "" });
  };
  const replaceImage = (a: Asset) => block && setBlocks(tree.update(blocks, { ...block, asset: a.id }), `image:${block.id}`);
  const add = (type: Block["type"]) => {
    if (type === "image") return setTab("assets"); // an image is chosen from the library
    const proto = info.schema.blocks.find((b) => b.type === type)!.new;
    insertBlock({ ...structuredClone(proto), id: newId(tree.allIds(blocks)) } as Block);
  };
  const parentOf = (id: string) => {
    const at = tree.locate(blocks, id);
    return at?.parent ? tree.find(blocks, at.parent) : null;
  };
  /** What the block's component keeps its own: its locked properties; a block of a component's section, all of it
   * unless the section's blocks are its slot. */
  /** The assistant's proposal in the draft as one step of undo, until it is kept or discarded. */
  const tryProposal = (run: AssistantRun) => {
    if (!run.proposed) return;
    setTried({ run, before: doc, after: run.proposed });
    change(run.proposed, `ai:${run.id}`);
  };
  const discardTried = () => {
    if (!tried) return;
    if (doc === tried.after) undo();
    else if (window.confirm("Discard it and your changes made since you tried it?")) change(tried.before, "ai:discard");
    else return;
    setTried(null);
  };
  const lockedFor = (b: Block | null): Set<string> | "all" | undefined => {
    if (!b) return undefined;
    const comp = (x: Block) => components.data?.components.find((c) => c.ref === x.component?.ref);
    const parent = parentOf(b.id);
    if (parent?.component && lockedOf(comp(parent)).has("children")) return "all"; // the section's blocks are its master's
    if (b.component) return lockedOf(comp(b));
    return undefined;
  };
  const label = (b: Block) => info.schema.blocks.find((x) => x.type === b.type)?.label ?? b.type;
  const title = (b: Block) => b.name || label(b);
  const rename = (b: Block) => {
    const name = window.prompt("The block's name in the Navigator (empty: none). It is never on the page.", b.name ?? "");
    if (name === null) return;
    const next = { ...b, name: name.trim().slice(0, 60) || undefined };
    setBlocks(tree.update(blocks, next), `name:${b.id}`);
  };
  /** The block's menu (the Navigator's and the canvas's right click): move, into / out of a section, rename,
   * duplicate, delete, select its section. */
  const actions = (b: Block) => {
    const at = tree.locate(blocks, b.id);
    const parent = at?.parent ?? null;
    const siblings = parent ? (tree.find(blocks, parent)?.children ?? []) : blocks;
    const i = at?.index ?? 0;
    const prev = i > 0 ? siblings[i - 1] : null;
    return (
      <>
        {parent !== null && (
          <Menu.Item leftSection={<IconArrowUp size={14} />} onClick={() => setSelected(parent)}>
            Select its section
          </Menu.Item>
        )}
        <Menu.Item leftSection={<IconArrowUp size={14} />} disabled={i === 0} onClick={() => setBlocks(tree.shift(blocks, b.id, -1))}>
          Move up
        </Menu.Item>
        <Menu.Item leftSection={<IconArrowDown size={14} />} disabled={i === siblings.length - 1} onClick={() => setBlocks(tree.shift(blocks, b.id, 1))}>
          Move down
        </Menu.Item>
        {parent === null && !tree.isSection(b) && prev && tree.isSection(prev) && (
          <Menu.Item leftSection={<IconArrowDown size={14} />} onClick={() => setBlocks(tree.moveTo(blocks, b.id, prev.id, true))}>
            Into the section above
          </Menu.Item>
        )}
        {parent !== null && (
          <Menu.Item leftSection={<IconArrowUp size={14} />} onClick={() => setBlocks(tree.moveOut(blocks, b.id))}>
            Out of the section
          </Menu.Item>
        )}
        <Menu.Item leftSection={<IconPencil size={14} />} onClick={() => rename(b)}>
          Rename…
        </Menu.Item>
        <Menu.Item leftSection={<IconCopy size={14} />} onClick={() => duplicate(b.id)}>
          Duplicate
        </Menu.Item>
        <Menu.Item leftSection={<IconTrash size={14} />} color="red" disabled={parent === null && blocks.length === 1} onClick={() => remove(b.id)}>
          Delete
        </Menu.Item>
      </>
    );
  };
  // the Navigator's search: a block by its name, type or words; a section when it or one of its blocks matches
  const q = navQuery.trim().toLowerCase();
  const matches = (b: Block) => !q || `${b.name ?? ""} ${label(b)} ${b.heading ?? ""} ${words(b)}`.toLowerCase().includes(q);
  const shown = (b: Block): boolean => matches(b) || (b.children ?? []).some(matches);
  const toggle = (id: string) => setCollapsed((c) => (c.has(id) ? new Set([...c].filter((x) => x !== id)) : new Set([...c, id])));
  const crumbs = block ? [parentOf(block.id), block].filter((x): x is Block => !!x) : [];
  const textOf = (id: string) => {
    const b = tree.find(blocks, id);
    const locked = b ? lockedFor(b) : undefined;
    return b && IN_PLACE.includes(b.type) && !(locked === "all" || locked?.has("text")) ? (b.text ?? "") : null;
  };
  const setText = (id: string, text: string) => {
    const b = tree.find(blocks, id);
    if (b && text !== b.text) setBlocks(tree.update(blocks, { ...b, text, html: undefined }), `content:${id}`);
  };
  const toggleFavourite = (type: string) => {
    const next = favourites.includes(type) ? favourites.filter((x) => x !== type) : [...favourites, type];
    setFavourites(next);
    try {
      localStorage.setItem("pbnify:ve:favourites", JSON.stringify(next));
    } catch {
      /* a private window: favourites last this session */
    }
  };
  const addable = info.schema.blocks.filter((b) => !addQuery.trim() || b.label.toLowerCase().includes(addQuery.trim().toLowerCase()));
  const addButton = (b: (typeof info.schema.blocks)[number]) => (
    <Group key={b.type} gap={2} wrap="nowrap">
      <Button variant="default" size="xs" justify="start" style={{ flex: 1 }} leftSection={<IconPlus size={14} />} onClick={() => add(b.type)}>
        {b.label}
      </Button>
      <ActionIcon variant="subtle" color="yellow" onClick={() => toggleFavourite(b.type)} aria-label={favourites.includes(b.type) ? "Unpin" : "Pin"} title={`${favourites.includes(b.type) ? "Unpin" : "Pin"}: ${b.label}`}>
        {favourites.includes(b.type) ? <IconStarFilled size={14} /> : <IconStar size={14} />}
      </ActionIcon>
    </Group>
  );
  const row = (b: Block, parent: string | null) => {
    return (
      <div key={b.id}>
        <Group
          gap={4}
          wrap="nowrap"
          pl={parent ? 30 : 14}
          pr={2}
          py={4}
          draggable
          onDragStart={(e) => (e.stopPropagation(), (dragged.current = b.id))}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.stopPropagation();
            const d = dragged.current;
            dragged.current = null;
            if (d) setBlocks(tree.isSection(b) && d !== b.id && !tree.isSection(tree.find(blocks, d)!) ? tree.moveTo(blocks, d, b.id, true) : tree.moveTo(blocks, d, b.id));
          }}
          style={{ borderRadius: 4, cursor: "grab", background: b.id === selected ? "var(--mantine-color-violet-light)" : undefined }}
          data-testid={`nav-${b.id}`}
        >
          <UnstyledButton onClick={() => setSelected(b.id)} onDoubleClick={() => rename(b)} style={{ flex: 1, minWidth: 0 }}>
            <Text size="xs" c="dimmed">
              {b.name ? <b>{b.name}</b> : null}
              {b.name ? ` · ${label(b)}` : label(b)}
              {b.component ? ` · ◆ ${components.data?.components.find((c) => c.ref === b.component!.ref)?.name ?? saved.instances?.[b.id]?.name ?? "component"}` : ""}
              {b.style ? " · styled" : ""}
            </Text>
            <Text size="sm" truncate>
              {tree.isSection(b) ? `${(b.children ?? []).length} block(s): drop blocks here` : words(b) || "—"}
            </Text>
          </UnstyledButton>
          {tree.isSection(b) && (
            <ActionIcon size="xs" variant="subtle" color="gray" onClick={() => toggle(b.id)} aria-label={collapsed.has(b.id) ? "Expand" : "Collapse"}>
              {collapsed.has(b.id) ? <IconChevronRight size={12} /> : <IconChevronDown size={12} />}
            </ActionIcon>
          )}
          <Menu position="right-start" withinPortal returnFocus={false} opened={menuFor === b.id} onChange={(open) => setMenuFor(open ? b.id : null)}>
            <Menu.Target>
              <ActionIcon size="sm" variant="subtle" color="gray" aria-label="Block actions">
                <IconDots size={14} />
              </ActionIcon>
            </Menu.Target>
            <Menu.Dropdown>{actions(b)}</Menu.Dropdown>
          </Menu>
        </Group>
        {!collapsed.has(b.id) && (b.children ?? []).filter(shown).map((c) => row(c, b.id))}
      </div>
    );
  };
  const width = info.schema.breakpoints.find((b) => b.key === bp)?.canvas ?? 1280;
  const status = save.isPending
    ? ["Saving…", "blue"]
    : conflict
      ? ["Conflict", "orange"]
      : save.isError && dirty
        ? ["Save failed", "red"]
        : dirty
          ? [autosave ? "Unsaved · autosave" : "Unsaved", "yellow"]
          : ["Saved", "teal"];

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
          <Tooltip label={`Save the draft ${AUTOSAVE_MS / 1000} s after the last change (a new revision each time). Off: Save draft by hand.`}>
            <Switch
              size="xs"
              label="Autosave"
              checked={autosave}
              onChange={(e) => {
                const on = e.currentTarget.checked;
                setAutosave(on);
                try {
                  localStorage.setItem("pbnify:ve:autosave", on ? "on" : "off");
                } catch {
                  /* a private window: the choice lasts this session */
                }
              }}
            />
          </Tooltip>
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
          <Tooltip label="The page at three widths side by side, as saved">
            <ActionIcon variant="light" loading={sideBySide.isPending} onClick={() => sideBySide.mutate()} aria-label="Side by side">
              <IconDevices size={18} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Version history">
            <ActionIcon variant="light" onClick={() => setHistoryOpen(true)} aria-label="History">
              <IconHistory size={18} />
            </ActionIcon>
          </Tooltip>
          <Button size="xs" leftSection={<IconDeviceFloppy size={14} />} disabled={!dirty || !!renderError || !!tried} loading={save.isPending && !save.variables?.auto} onClick={() => saveNow()}>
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
              <Tabs.Tab value="assets">Assets</Tabs.Tab>
              <Tabs.Tab value="components">Components</Tabs.Tab>
              <Tabs.Tab value="design">Design</Tabs.Tab>
            </Tabs.List>
            <Tabs.Panel value="pages" style={{ flex: 1, minHeight: 0 }}>
              {tab === "pages" && (
                <PageManager site={site} current={path} revision={page.data?.revision} dirty={dirty} onOpen={(p) => (!dirty || window.confirm("Open another page? Unsaved changes of this one stay in this browser to recover.")) && onPath(p)} />
              )}
            </Tabs.Panel>
            <Tabs.Panel value="navigator" style={{ flex: 1, minHeight: 0 }}>
              <ScrollArea h="100%" p={6}>
                <UnstyledButton w="100%" p={6} onClick={() => setSelected(null)} style={{ borderRadius: 4, background: !selected ? "var(--mantine-color-default-hover)" : undefined }}>
                  <Text size="sm" fw={600}>
                    Page
                  </Text>
                </UnstyledButton>
                <TextInput size="xs" my={4} placeholder="Find a block" leftSection={<IconSearch size={12} />} value={navQuery} onChange={(e) => setNavQuery(e.currentTarget.value)} aria-label="Find a block" />
                {blocks.filter(shown).map((b) => row(b, null))}
              </ScrollArea>
            </Tabs.Panel>
            <Tabs.Panel value="assets" style={{ flex: 1, minHeight: 0 }}>
              {tab === "assets" && <Assets site={site} siteName={siteName} selected={block} onInsert={insertImage} onReplace={replaceImage} />}
            </Tabs.Panel>
            <Tabs.Panel value="components" style={{ flex: 1, minHeight: 0 }}>
              {tab === "components" && (
                <ComponentsTab
                  site={site}
                  dirty={dirty}
                  onInsert={(c, variant) => insertBlock(materialize(c, tree.allIds(blocks), undefined, variant))}
                  onOpenPage={(p) => p !== path && (!dirty || window.confirm("Open another page? Unsaved changes of this one stay in this browser to recover.")) && onPath(p)}
                />
              )}
            </Tabs.Panel>
            <Tabs.Panel value="design" style={{ flex: 1, minHeight: 0 }}>
              {tab === "design" && <DesignPanel site={site} onChanged={() => setDesignRev((n) => n + 1)} />}
            </Tabs.Panel>
            <Tabs.Panel value="add" style={{ flex: 1, minHeight: 0 }}>
              <ScrollArea h="100%">
                <Stack gap={6} p="xs">
                  <Text size="xs" c="dimmed">
                    Inserted {block && tree.isSection(block) ? "into the selected section" : selected ? "after the selected block" : "at the end of the page"}. A section holds blocks in columns; a section is never inside another.
                  </Text>
                  <TextInput size="xs" placeholder="Find a block" leftSection={<IconSearch size={12} />} value={addQuery} onChange={(e) => setAddQuery(e.currentTarget.value)} aria-label="Find a block to add" />
                  {addQuery.trim() ? (
                    addable.map(addButton)
                  ) : (
                    <>
                      {favourites.length > 0 && (
                        <>
                          <Text size="xs" fw={600} mt={4}>
                            Pinned
                          </Text>
                          {info.schema.blocks.filter((b) => favourites.includes(b.type)).map(addButton)}
                        </>
                      )}
                      {[...CATEGORIES, ["More", info.schema.blocks.map((b) => b.type).filter((t) => !CATEGORIES.some(([, ts]) => ts.includes(t)))] as [string, Block["type"][]]]
                        .filter(([, types]) => types.length)
                        .map(([name, types]) => (
                          <Stack key={name} gap={4}>
                            <Text size="xs" fw={600} mt={4}>
                              {name}
                            </Text>
                            {info.schema.blocks.filter((b) => types.includes(b.type)).map(addButton)}
                          </Stack>
                        ))}
                      <Text size="xs" fw={600} mt={4}>
                        Ready sections
                      </Text>
                      {info.schema.presets.map((p) => (
                        <Button key={p.key} variant="light" size="xs" justify="start" leftSection={<IconPlus size={14} />} onClick={() => insertBlock(withIds(p.block, tree.allIds(blocks)))}>
                          {p.label}
                        </Button>
                      ))}
                      <Text size="xs" c="dimmed">
                        A ready section goes on the page after the selected block&apos;s place (or at the end): its words and links are placeholders to change. The header and footer are the site&apos;s, not a page&apos;s.
                      </Text>
                    </>
                  )}
                </Stack>
              </ScrollArea>
            </Tabs.Panel>
          </Tabs>
        </Box>
        {/* canvas */}
        <Box style={{ minHeight: 0, minWidth: 0, display: "flex", flexDirection: "column" }}>
          <Breadcrumbs separator="›" px="sm" py={4} style={{ borderBottom: "1px solid var(--mantine-color-default-border)", flexShrink: 0 }} data-testid="breadcrumb">
            <Anchor size="xs" href="#" onClick={(e) => (e.preventDefault(), setSelected(null))} c={block ? undefined : "dimmed"}>
              Page
            </Anchor>
            {crumbs.map((b) => (
              <Anchor key={b.id} size="xs" href="#" onClick={(e) => (e.preventDefault(), setSelected(b.id))} c={b.id === block?.id ? "dimmed" : undefined}>
                {title(b)}
              </Anchor>
            ))}
          </Breadcrumbs>
          <Box style={{ flex: 1, minHeight: 0 }}>
            {canvas.isLoading ? (
              <Center h="100%">
                <Loader size="sm" />
              </Center>
            ) : (
              <Canvas src={canvas.data?.url ? `${canvas.data.url}${path.replace(/^\//, "")}` : null} width={width} zoom={Number(zoom)} order={order} rendered={rendered} css={css} selected={selected} onSelect={setSelected} state={styleState} onMenu={(id, x, y) => setCanvasMenu({ id, x, y })} textOf={textOf} onText={setText} onMove={(id, target, where) => (setBlocks(tree.place(blocks, id, target, where)), setSelected(id))} />
            )}
          </Box>
          {canvasMenu && tree.find(blocks, canvasMenu.id) && (
            <Menu opened onChange={(open) => !open && setCanvasMenu(null)} withinPortal position="bottom-start" returnFocus={false}>
              <Menu.Target>
                <div style={{ position: "fixed", left: canvasMenu.x, top: canvasMenu.y, width: 1, height: 1 }} />
              </Menu.Target>
              <Menu.Dropdown onClick={() => setCanvasMenu(null)} data-testid="canvas-menu">
                <Menu.Label>{title(tree.find(blocks, canvasMenu.id)!)}</Menu.Label>
                {actions(tree.find(blocks, canvasMenu.id)!)}
              </Menu.Dropdown>
            </Menu>
          )}
        </Box>
        {/* inspector */}
        <Box style={{ borderLeft: "1px solid var(--mantine-color-default-border)", minHeight: 0, display: "flex", flexDirection: "column" }}>
          <Tabs value={panel} onChange={setPanel}>
            <Tabs.List grow>
              <Tabs.Tab value="inspector">Inspector</Tabs.Tab>
              <Tabs.Tab value="assistant">Assistant</Tabs.Tab>
            </Tabs.List>
          </Tabs>
          {panel === "assistant" ? (
            <Box style={{ flex: 1, minHeight: 0 }}>
              <Assistant
                site={site}
                path={path}
                doc={doc}
                revision={saved.revision}
                options={scopes(blocks, block, label)}
                tried={tried}
                onTry={tryProposal}
                onKeep={() => setTried(null)}
                onDiscard={discardTried}
                wider={{
                  site: () => setSiteBatch(true),
                  design: () => setTab("design"),
                  siteOff: dirty ? "Save your changes first: the assistant works on the pages as saved" : info.pages.length > BATCH_PAGES ? `More than ${BATCH_PAGES} pages: tick up to ${BATCH_PAGES} in Pages and ask about them` : undefined,
                }}
              />
              <BatchAssistant
                site={site}
                paths={info.pages.map((p) => p.path)}
                opened={siteBatch}
                onClose={() => setSiteBatch(false)}
                onApplied={() => (qc.invalidateQueries({ queryKey: ["visual", site, "pages"] }), qc.invalidateQueries({ queryKey: ["visual", site, "page", path] }))}
              />
            </Box>
          ) : (
            <>
              {block && (
                <InstanceBox
                  site={site}
                  path={path}
                  block={block}
                  info={saved.instances?.[block.id]}
                  inInstance={lockedFor(block) === "all"}
                  taken={tree.allIds(blocks)}
                  dirty={dirty}
                  revision={saved.revision}
                  onBlock={(b, group) => setBlocks(tree.update(blocks, b), group)}
                  onSaved={(p) => void qc.setQueryData(["visual", site, "page", path], p)}
                />
              )}
              <Box style={{ flex: 1, minHeight: 0 }}>
                <Inspector
                  doc={doc}
                  block={block}
                  breakpoint={bp}
                  schema={info.schema}
                  onBlock={(b, group) => setBlocks(tree.update(blocks, b), group)}
                  onPage={(fields, group) => change({ ...doc, ...fields }, group)}
                  locked={lockedFor(block)}
                  onPickImage={() => setTab("assets")}
                  state={styleState}
                  onState={setStyleState}
                  unit={Number(design.data?.shown.spacing) || undefined}
                />
              </Box>
            </>
          )}
        </Box>
      </div>
      <Drawer
        opened={!!viewports}
        onClose={() => setViewports(null)}
        position="bottom"
        size="92%"
        zIndex={400}
        title={
          <Group gap="xs">
            <Text fw={600}>{path} at three widths</Text>
            <Badge color={dirty ? "orange" : "teal"} variant="light">
              {dirty ? "Preview outdated: it shows the saved draft, not your unsaved changes" : "Up to date with the saved draft"}
            </Badge>
          </Group>
        }
      >
        {viewports && (
          <Group align="flex-start" gap="md" wrap="nowrap" style={{ overflowX: "auto" }}>
            {info.schema.breakpoints
              .filter((b) => b.key !== "mobile_l")
              .map((b) => {
                const scale = b.canvas > 900 ? 0.5 : b.canvas > 500 ? 0.6 : 0.8;
                return (
                  <Stack key={b.key} gap={4} style={{ flexShrink: 0 }}>
                    <Text size="xs" c="dimmed">
                      {b.label} · {b.canvas}px
                    </Text>
                    <div style={{ width: b.canvas * scale, height: "70vh", overflow: "hidden", border: "1px solid var(--mantine-color-default-border)" }}>
                      <iframe title={`Preview ${b.label}`} src={viewports} style={{ width: b.canvas, height: `calc(70vh / ${scale})`, border: 0, transform: `scale(${scale})`, transformOrigin: "0 0" }} />
                    </div>
                  </Stack>
                );
              })}
          </Group>
        )}
      </Drawer>
      <RevisionHistory
        site={site}
        path={path}
        original={null}
        opened={historyOpen}
        onClose={() => setHistoryOpen(false)}
        onRestore={(rev) => restore.mutate(rev)}
        restoring={restore.isPending}
        blocked={dirty ? "Save or undo your changes before restoring an earlier version." : undefined}
        zIndex={400}
      />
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
