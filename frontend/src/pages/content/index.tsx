/**
 * Content (/sites/:id/content?path=/about/): one editor for a site's pages, restored or AI-written.
 *
 * Left, the pages with their status; right, the page: title, description and the search snippet, the body in
 * the visual editor (or HTML), notes, history. Saving makes a draft, never a change on the site; publishing
 * is what the source says it is (a redeploy of a restored site, an approved release of an AI site).
 */
import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Breadcrumbs,
  Button,
  Card,
  Checkbox,
  Drawer,
  Grid,
  Group,
  List,
  Menu,
  SegmentedControl,
  Stack,
  Text,
  TextInput,
  Title,
  Tooltip,
  UnstyledButton,
} from "@mantine/core";
import {
  IconArrowBackUp,
  IconBrush,
  IconDeviceFloppy,
  IconDots,
  IconExternalLink,
  IconEye,
  IconHistory,
  IconLink,
  IconRefresh,
  IconRocket,
  IconSearch,
  IconSparkles,
  IconTrashX,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, type SiteDetail } from "../../api";
import { Loading, Pager, ago } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { contentApi, type Capabilities, type Doc, type PageState, type PageStatus } from "./api";
import AiEditor from "./AiEditor";
import History from "./History";
import RichEditor from "./RichEditor";
import SeoFields from "./SeoFields";
import SiteCss from "./SiteCss";
import BatchAssistant from "../visual/BatchAssistant";

const BATCH_PAGES = 30; // a request on several pages: at most (apps/aieditor/batch.py MAX_PAGES)

const STATUS: Record<PageStatus, { label: string; color: string }> = {
  original: { label: "as restored", color: "gray" },
  draft: { label: "draft", color: "orange" },
  published: { label: "published", color: "teal" },
  unpublished: { label: "not on the site", color: "gray" },
};

function StatusMark({ status }: { status: PageStatus }) {
  const s = STATUS[status];
  return (
    <Badge size="xs" variant="light" color={s.color} style={{ flexShrink: 0 }}>
      {s.label}
    </Badge>
  );
}

function PageList({ site, kind, path, onOpen, dirty }: { site: number; kind: Capabilities["kind"] | undefined; path: string; onOpen: (p: string) => void; dirty: boolean }) {
  const qc = useQueryClient();
  const [ticked, setTicked] = useState<string[]>([]); // pages to ask the AI Editor about at once
  const [batchOpen, setBatchOpen] = useState(false);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const { data } = useQuery({ queryKey: ["content", site, "list", q, status, page], queryFn: () => contentApi.list(site, { q, status, page }), placeholderData: (prev) => prev });
  const statuses = kind === "ai" ? ["draft", "published", "unpublished"] : ["draft", "published", "original"];
  return (
    <Card withBorder padding="sm">
      <Stack gap="xs">
        <TextInput size="xs" placeholder="Search title or address" leftSection={<IconSearch size={14} />} value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} />
        <SegmentedControl
          size="xs"
          fullWidth
          value={status}
          onChange={(v) => (setStatus(v), setPage(1))}
          data={[{ value: "", label: "All" }, ...statuses.map((s) => ({ value: s, label: STATUS[s as PageStatus].label }))]}
        />
        {!!ticked.length && (
          <Tooltip label={dirty ? "Save or discard the page's changes first" : "One request, a proposal per page: nothing changes until you apply one"}>
            <Button size="xs" variant="light" leftSection={<IconSparkles size={14} />} disabled={dirty || ticked.length > BATCH_PAGES} onClick={() => setBatchOpen(true)}>
              {ticked.length > BATCH_PAGES ? `At most ${BATCH_PAGES} pages at once` : `Ask AI about ${ticked.length} page(s)…`}
            </Button>
          </Tooltip>
        )}
        <Stack gap={2}>
          {data?.pages.map((p) => (
            <Group key={p.path} gap={4} wrap="nowrap">
              <Checkbox
                size="xs"
                aria-label={`Ask about ${p.path}`}
                checked={ticked.includes(p.path)}
                onChange={(e) => {
                  const on = e.currentTarget.checked;
                  setTicked((t) => (on ? [...t, p.path] : t.filter((x) => x !== p.path)));
                }}
              />
              <UnstyledButton
                onClick={() => onOpen(p.path)}
                p={6}
                style={{ flex: 1, minWidth: 0, borderRadius: 4, background: p.path === path ? "var(--mantine-primary-color-light)" : undefined }}
              >
                <Group justify="space-between" wrap="nowrap" gap={6}>
                  <div style={{ minWidth: 0 }}>
                    <Text size="sm" fw={500} truncate>
                      {p.title || "Untitled"}
                    </Text>
                    <Text size="xs" c="dimmed" truncate>
                      {p.path}
                      {p.locale ? ` · ${p.locale}` : ""}
                    </Text>
                  </div>
                  {p.status !== "original" && <StatusMark status={p.status} />}
                </Group>
              </UnstyledButton>
            </Group>
          ))}
          {data && data.pages.length === 0 && (
            <Text size="sm" c="dimmed" ta="center" py="md">
              No pages match
            </Text>
          )}
        </Stack>
        {data && data.total > data.page_size && <Pager count={data.total} page={page} onChange={setPage} size={data.page_size} />}
      </Stack>
      <BatchAssistant
        site={site}
        paths={ticked}
        editor="content"
        opened={batchOpen}
        onClose={() => setBatchOpen(false)}
        onApplied={() => qc.invalidateQueries({ queryKey: ["content", site] })}
      />
    </Card>
  );
}

function PageEditor({ site, path, source, canPublish, siteUrl, onDirty }: {
  site: number;
  path: string;
  source: Capabilities;
  canPublish: boolean;
  siteUrl: string;
  onDirty: (d: boolean) => void;
}) {
  const qc = useQueryClient();
  const { data: page, isLoading } = useQuery({ queryKey: ["content", site, "page", path], queryFn: () => contentApi.open(site, path) });
  const [doc, setDoc] = useState<Doc | null>(null);
  // Which saved state the form was filled from ("none": the page as made, no edit yet); null: nothing loaded.
  const [loaded_, setLoaded] = useState<string | null>(null);
  const stateKey = (p: PageState) => String(p.revision?.id ?? "none");
  const [editorKey, setEditorKey] = useState(0);
  const [history, setHistory] = useState(false);
  const [params, setParams] = useSearchParams();
  const aiOpen = params.get("ai") === "1";
  const setAi = (on: boolean) =>
    setParams(
      (p) => {
        const next = new URLSearchParams(p);
        if (on) next.set("ai", "1");
        else next.delete("ai");
        return next;
      },
      { replace: true },
    );
  const [preview, setPreview] = useState<string | null>(null);
  const dirty = !!page && !!doc && JSON.stringify(doc) !== JSON.stringify(page.document);

  // A page (or a new revision of it) loaded: the form starts from it, the editor remounts with it.
  useEffect(() => {
    if (page && stateKey(page) !== loaded_) {
      setDoc(page.document);
      setLoaded(stateKey(page));
      setEditorKey((k) => k + 1);
    }
  }, [page, loaded_]);
  useEffect(() => onDirty(dirty), [dirty, onDirty]);

  const loaded = (p: PageState, message: string) => {
    qc.setQueryData(["content", site, "page", path], p);
    qc.invalidateQueries({ queryKey: ["content", site, "list"] });
    qc.invalidateQueries({ queryKey: ["content", site, "history", path] });
    setDoc(p.document);
    setLoaded(stateKey(p));
    setEditorKey((k) => k + 1);
    notifyOk(message);
  };
  const save = useMutation({
    mutationFn: () => contentApi.save(site, path, doc!, page?.revision?.id ?? null),
    onSuccess: (p) => loaded(p, p.revision ? `Saved as a draft (r${p.revision.number})` : "Nothing changed"),
    onError: notifyError,
  });
  const publish = useMutation({
    mutationFn: () => contentApi.publish(site, [path]),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["content", site] });
      notifyOk(r.job ? `Publishing: job #${r.job}${r.release ? `, release ${r.release}` : ""}` : "Published: it goes live with the site's next deploy");
    },
    onError: notifyError,
  });
  const restore = useMutation({ mutationFn: (rev: number) => contentApi.restore(site, path, rev), onSuccess: (p) => (setHistory(false), loaded(p, "Restored as a new draft")), onError: notifyError });
  const discard = useMutation({ mutationFn: () => contentApi.discard(site, path), onSuccess: (p) => loaded(p, "Draft dropped"), onError: notifyError });
  const revert = useMutation({ mutationFn: () => contentApi.revert(site, path), onSuccess: (p) => loaded(p, "Back to the restored page: publish to take the edit off the site"), onError: notifyError });
  const openPreview = useMutation({
    mutationFn: () => contentApi.preview(site),
    onSuccess: (r) => (r.url ? setPreview(`${r.url}${path.replace(/^\//, "")}`) : notifyOk("Nothing to preview yet")),
    onError: notifyError,
  });

  if (isLoading || !page || !doc) return <Loading />;
  const canSave = dirty && doc.title.trim() !== "" && !save.isPending;
  const hasDraft = page.status === "draft";

  return (
    <Stack gap="sm">
      <Group justify="space-between" align="flex-start" wrap="nowrap">
        <div style={{ minWidth: 0 }}>
          <Group gap={8}>
            <Title order={4} style={{ wordBreak: "break-word" }}>
              {doc.title || "Untitled"}
            </Title>
            <StatusMark status={page.status} />
            {dirty && (
              <Badge size="xs" color="yellow" variant="filled">
                unsaved
              </Badge>
            )}
          </Group>
          <Text size="xs" c="dimmed">
            {path}
            {page.revision ? ` · r${page.revision.number} by ${page.revision.author}, ${ago(page.revision.created_at)}` : ""}
            {page.live_url && (
              <>
                {" · "}
                <Anchor href={page.live_url} target="_blank" rel="noreferrer noopener" size="xs">
                  on the site <IconExternalLink size={11} />
                </Anchor>
              </>
            )}
          </Text>
        </div>
        <Group gap="xs" wrap="nowrap">
          <Button title="Ctrl+S" leftSection={<IconDeviceFloppy size={16} />} disabled={!canSave} loading={save.isPending} onClick={() => save.mutate()}>
            Save draft
          </Button>
          {canPublish && (
            <Tooltip label={source.approval} multiline w={300}>
              <Button
                color="teal"
                leftSection={<IconRocket size={16} />}
                disabled={dirty || !hasDraft}
                loading={publish.isPending}
                onClick={() => window.confirm(`Publish ${path}? ${source.approval}`) && publish.mutate()}
              >
                Publish
              </Button>
            </Tooltip>
          )}
          <Tooltip label="The site with the saved drafts">
            <ActionIcon variant="light" size="lg" loading={openPreview.isPending} onClick={() => openPreview.mutate()} aria-label="Preview">
              <IconEye size={18} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Change this page by asking in words: a proposal to review, applied as a draft">
            <Button variant="light" color="violet" leftSection={<IconSparkles size={16} />} onClick={() => setAi(true)}>
              AI Editor
            </Button>
          </Tooltip>
          <Tooltip label="History">
            <ActionIcon variant="light" size="lg" onClick={() => setHistory(true)} aria-label="History">
              <IconHistory size={18} />
            </ActionIcon>
          </Tooltip>
          <Menu position="bottom-end">
            <Menu.Target>
              <ActionIcon variant="subtle" size="lg" aria-label="More">
                <IconDots size={18} />
              </ActionIcon>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item leftSection={<IconRefresh size={14} />} disabled={!dirty} onClick={() => (setDoc(page.document), setEditorKey((k) => k + 1))}>
                Undo unsaved changes
              </Menu.Item>
              {source.discard && (
                <Menu.Item leftSection={<IconTrashX size={14} />} disabled={!hasDraft || !page.published} onClick={() => window.confirm("Drop the draft and keep what is published?") && discard.mutate()}>
                  Drop the draft
                </Menu.Item>
              )}
              {source.revert && (
                <Menu.Item leftSection={<IconArrowBackUp size={14} />} color="red" disabled={!page.revision} onClick={() => window.confirm("Back to the page as restored? It becomes a draft to publish.") && revert.mutate()}>
                  Back to the restored page
                </Menu.Item>
              )}
            </Menu.Dropdown>
          </Menu>
        </Group>
      </Group>

      {page.notes.length > 0 && (
        <Alert color="yellow" variant="light" p="xs">
          <List size="sm" spacing={2}>
            {page.notes.map((n) => (
              <List.Item key={n}>{n}</List.Item>
            ))}
          </List>
        </Alert>
      )}

      {page.placements.length > 0 && (
        <Alert color="blue" variant="light" p="xs" icon={<IconLink size={16} />}>
          <Text size="sm">
            {page.placements.length === 1 ? "A link placement is" : `${page.placements.length} link placements are`} added to this page when the site is built, so
            it is not in the text here; the preview and the site show it. Change or take it out in Link Placement:{" "}
            {page.placements.map((p, i) => (
              <span key={p.id}>
                {i > 0 && ", "}
                <Anchor component={Link} to={`/link-placement?placement=${p.id}`} size="sm">
                  #{p.id} «{p.anchor}»
                </Anchor>
              </span>
            ))}
          </Text>
        </Alert>
      )}

      <Grid gutter="md">
        <Grid.Col span={{ base: 12, lg: 8 }} order={{ base: 2, lg: 1 }}>
          <RichEditor
            key={editorKey}
            site={site}
            kind={source.kind}
            nodes={source.nodes}
            htmlMode={source.html_mode}
            initial={doc.body}
            onChange={(body) => setDoc((d) => (d ? { ...d, body } : d))}
            onSave={() => canSave && save.mutate()}
          />
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 4 }} order={{ base: 1, lg: 2 }}>
          <Stack gap="sm">
            <SeoFields doc={doc} fields={source.fields} url={page.live_url ?? `${siteUrl}${path}`} onChange={setDoc} />
            {page.seo_notes.length > 0 && (
              <List size="xs" c="dimmed" spacing={2}>
                {page.seo_notes.map((n) => (
                  <List.Item key={n}>{n}</List.Item>
                ))}
              </List>
            )}
            {source.notes.map((n) => (
              <Text key={n} size="xs" c="dimmed">
                {n}
              </Text>
            ))}
          </Stack>
        </Grid.Col>
      </Grid>

      <AiEditor
        site={site}
        path={path}
        current={page.document}
        dirty={dirty}
        opened={aiOpen}
        onClose={() => setAi(false)}
        onApplied={(p, run) => loaded(p, p.revision ? `AI edit #${run.id} saved as a draft (r${p.revision.number}): publish it to put it live` : "Nothing changed")}
      />
      <History site={site} path={path} current={doc} original={page.original} opened={history} onClose={() => setHistory(false)} onRestore={(r) => restore.mutate(r)} restoring={restore.isPending} />
      <Drawer opened={!!preview} onClose={() => setPreview(null)} position="right" size="70%" title="Preview: the site with the saved drafts">
        {preview && (
          <iframe title="Preview" src={preview} sandbox="allow-scripts allow-popups" style={{ width: "100%", height: "calc(100vh - 90px)", border: "1px solid var(--mantine-color-default-border)", borderRadius: 6 }} />
        )}
      </Drawer>
    </Stack>
  );
}

export default function ContentPage() {
  const id = Number(useParams().id);
  const [params, setParams] = useSearchParams();
  const qc = useQueryClient();
  const site = useQuery({ queryKey: ["site", id], queryFn: () => api<SiteDetail>(`/sites/${id}/`) });
  const listing = useQuery({ queryKey: ["content", id, "list", "", "", 1], queryFn: () => contentApi.list(id, {}), retry: false });
  const [dirty, setDirty] = useState(false);
  const [cssOpen, setCssOpen] = useState(false);
  const path = params.get("path") ?? listing.data?.pages[0]?.path ?? "";
  const publishAll = useMutation({
    mutationFn: () => contentApi.publish(id, []),
    onSuccess: (r) => (qc.invalidateQueries({ queryKey: ["content", id] }), notifyOk(`Publishing ${r.published.length} page(s)${r.job ? `: job #${r.job}` : ""}`)),
    onError: notifyError,
  });

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const open = (p: string) => {
    if (p === path || (dirty && !window.confirm("Leave this page? Its unsaved changes are lost."))) return;
    setDirty(false);
    setParams({ path: p }, { replace: false });
  };

  const name = site.data?.domain_name ?? `site #${id}`;
  if (listing.isError) {
    const detail = listing.error instanceof Error ? listing.error.message : null;
    return (
      <Stack>
        <Breadcrumbs>
          <Anchor component={Link} to={`/sites/${id}`}>
            {name}
          </Anchor>
          <Text>Content</Text>
        </Breadcrumbs>
        <Alert color="gray">{detail ?? "This site has no content to edit."}</Alert>
      </Stack>
    );
  }
  if (!listing.data) return <Loading />;
  const { source, can_publish } = listing.data;

  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Breadcrumbs>
            <Anchor component={Link} to={`/sites/${id}`}>
              {name}
            </Anchor>
            <Text>Content</Text>
          </Breadcrumbs>
          <Text size="sm" c="dimmed" mt={4}>
            {source.kind === "wayback" ? "Restored pages: edits are drafts until published, the archive itself never changes." : "AI Generator pages: an edit is the page's next revision, published as an approved release."}
          </Text>
        </div>
        <Group gap="xs">
          {source.kind === "wayback" && (
            <Button variant="default" leftSection={<IconBrush size={16} />} onClick={() => setCssOpen(true)}>
              Site CSS
            </Button>
          )}
          {can_publish && (
            <Button variant="light" color="teal" leftSection={<IconRocket size={16} />} loading={publishAll.isPending} onClick={() => window.confirm(`Publish every draft of ${name}? ${source.approval}`) && publishAll.mutate()}>
              Publish all drafts
            </Button>
          )}
        </Group>
      </Group>
      {source.kind === "wayback" && <SiteCss site={id} opened={cssOpen} onClose={() => setCssOpen(false)} canPublish={can_publish} />}
      <Grid gutter="md">
        <Grid.Col span={{ base: 12, md: 4, xl: 3 }}>
          <PageList site={id} kind={source.kind} path={path} onOpen={open} dirty={dirty} />
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 8, xl: 9 }}>
          {path ? (
            <PageEditor key={path} site={id} path={path} source={source} canPublish={can_publish} siteUrl={`https://${name}`} onDirty={setDirty} />
          ) : (
            <Text c="dimmed">No pages</Text>
          )}
        </Grid.Col>
      </Grid>
    </Stack>
  );
}
