/** Response Templates: the page each answering status responds with. Saving makes a new version (the old ones stay,
 * any can be made current again); the sites that use a template become pending and get it with the next apply. */
import {
  ActionIcon,
  Alert,
  Badge,
  Box,
  Button,
  Card,
  Code,
  FileButton,
  Group,
  Loader,
  Modal,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Tabs,
  Text,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconCopy, IconEye, IconHistory, IconPencil, IconPlus, IconStar, IconStarOff, IconTrash, IconUpload } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Suspense, lazy, useState } from "react";

import { api, patch, post, type CrawlerOverview, type ResponseTemplate, type TemplatePreview, type TemplateVersion } from "../../api";
import { Loading, fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { ActionBadge, QueryState, useInvalidate, useTemplates } from "./shared";

const CodeEditor = lazy(() => import("../../files/editors").then((m) => ({ default: m.CodeEditor })));
const DiffView = lazy(() => import("../../files/editors").then((m) => ({ default: m.DiffView })));

type Header = { name: string; value: string };
type Draft = { id?: number; name: string; status: number; description: string; html: string; css: string; headers: Header[]; note: string };

const toHeaders = (h: Record<string, string>): Header[] => Object.entries(h).map(([name, value]) => ({ name, value }));
const fromHeaders = (h: Header[]) => Object.fromEntries(h.filter((x) => x.name.trim()).map((x) => [x.name.trim(), x.value.trim()]));

const STARTER = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Access denied</title>
</head>
<body>
<main>
<h1>Access denied</h1>
<p>Your client is not allowed to access this site.</p>
</main>
</body>
</html>`;

/** The page as a client gets it, rendered in a sandbox with nothing allowed (no scripts, no forms, no navigation). */
function PageFrame({ body, height = 320 }: { body: string; height?: number }) {
  return (
    <Box style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 6, overflow: "hidden", background: "white" }}>
      <iframe title="Template preview" sandbox="" srcDoc={body} style={{ width: "100%", height, border: 0, display: "block" }} />
    </Box>
  );
}

function PreviewPanel({ preview, loading, error }: { preview?: TemplatePreview; loading: boolean; error?: string }) {
  const [view, setView] = useState("page");
  return (
    <Stack gap="xs">
      <Group justify="space-between">
        <Group gap="xs">
          <Text fw={500} size="sm">
            Preview
          </Text>
          {loading && <Loader size="xs" />}
          {preview && (
            <Badge variant="light" color="red" radius="sm">
              HTTP {preview.status}
            </Badge>
          )}
          {preview && (
            <Text size="xs" c="dimmed">
              {(preview.bytes / 1024).toFixed(1)} KiB
            </Text>
          )}
        </Group>
        <SegmentedControl
          size="xs"
          value={view}
          onChange={setView}
          data={[
            { value: "page", label: "Page" },
            { value: "headers", label: "Headers" },
            { value: "caddy", label: "Caddy" },
          ]}
        />
      </Group>
      {error ? (
        <Alert color="red" variant="light">
          {error}
        </Alert>
      ) : !preview ? (
        <Text size="sm" c="dimmed">
          The page appears here as you type.
        </Text>
      ) : view === "page" ? (
        <PageFrame body={preview.body} />
      ) : view === "headers" ? (
        <Code block>
          {`HTTP/1.1 ${preview.status}\n` + Object.entries(preview.headers).map(([k, v]) => `${k}: ${v}`).join("\n") + "\n+ the site's security headers (HSTS, X-Frame-Options, …)"}
        </Code>
      ) : (
        <Code block style={{ maxHeight: 320, overflow: "auto", fontSize: 11 }}>
          {preview.caddy}
        </Code>
      )}
    </Stack>
  );
}

function TemplateEditor({ draft, overview, onClose }: { draft: Draft; overview: CrawlerOverview; onClose: () => void }) {
  const invalidate = useInvalidate();
  const [form, setForm] = useState<Draft>(draft);
  // the editors are uncontrolled: a file upload remounts them with the new content
  const [seed, setSeed] = useState(0);
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setForm((f) => ({ ...f, [k]: v }));
  const [debounced] = useDebouncedValue({ html: form.html, css: form.css, headers: form.headers, status: form.status }, 400);
  const preview = useQuery({
    queryKey: ["crawler-template-preview", debounced],
    queryFn: () => post<TemplatePreview>("/crawler/templates/preview/", { ...debounced, headers: fromHeaders(debounced.headers) }),
    enabled: debounced.html.trim().length > 0,
    retry: false,
  });
  const save = useMutation({
    mutationFn: () => {
      const body = { name: form.name, description: form.description, html: form.html, css: form.css, headers: fromHeaders(form.headers), note: form.note };
      return form.id ? patch<ResponseTemplate>(`/crawler/templates/${form.id}/`, body) : post<ResponseTemplate>("/crawler/templates/", { ...body, status: form.status });
    },
    onSuccess: (t) => (notifyOk(`${t.name}: version ${t.current?.number} is current`), invalidate(), onClose()),
  });
  const load = (key: "html" | "css") => async (file: File | null) => {
    if (!file) return;
    if (file.size > 64 * 1024) return notifyError(`${file.name} is over 64 KiB: a page is inlined in every site's config`);
    set(key, await file.text());
    setSeed((n) => n + 1);
  };
  const statusOptions = overview.template_statuses.map((s) => ({ value: String(s.value), label: s.label }));
  const answering = overview.template_statuses.find((s) => s.value === form.status)?.action;
  return (
    <Modal opened onClose={onClose} title={form.id ? `Edit ${draft.name}` : "New response template"} size="95%">
      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        <Stack>
          <Group grow align="end">
            <TextInput label="Name" value={form.name} onChange={(e) => set("name", e.currentTarget.value)} required />
            <Select
              label="HTTP status"
              description={answering ? <>answers the action <ActionBadge action={answering} /></> : undefined}
              data={statusOptions}
              value={String(form.status)}
              onChange={(v) => v && set("status", Number(v))}
              allowDeselect={false}
              disabled={!!form.id}
            />
          </Group>
          <TextInput label="Description" value={form.description} onChange={(e) => set("description", e.currentTarget.value)} />
          <Tabs defaultValue="html">
            <Tabs.List>
              <Tabs.Tab value="html">HTML</Tabs.Tab>
              <Tabs.Tab value="css">CSS</Tabs.Tab>
              <Tabs.Tab value="headers">Headers ({form.headers.filter((h) => h.name.trim()).length})</Tabs.Tab>
            </Tabs.List>
            {(["html", "css"] as const).map((key) => (
              <Tabs.Panel key={key} value={key} pt="xs">
                <Group justify="space-between" mb={4}>
                  <Text size="xs" c="dimmed">
                    {key === "html"
                      ? "The whole page. Braces are served as written; “{$” is refused (Caddy would read an environment variable)."
                      : "Put in a <style> in the head. The page may use inline styles and data: images only: nothing else loads."}
                  </Text>
                  <FileButton onChange={load(key)} accept={key === "html" ? ".html,.htm,text/html" : ".css,text/css"}>
                    {(props) => (
                      <Button {...props} size="compact-xs" variant="default" leftSection={<IconUpload size={12} />}>
                        Upload .{key}
                      </Button>
                    )}
                  </FileButton>
                </Group>
                <Box h={380} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 6, overflow: "hidden" }}>
                  <Suspense fallback={<Loading />}>
                    <CodeEditor key={`${key}-${seed}`} initial={form[key]} language={key} onChange={(v) => set(key, v)} onSave={() => save.mutate()} />
                  </Suspense>
                </Box>
              </Tabs.Panel>
            ))}
            <Tabs.Panel value="headers" pt="xs">
              <Stack gap={6}>
                <Text size="xs" c="dimmed">
                  Added to the answer. Content-Type (text/html; charset=utf-8), a locked-down Content-Security-Policy and Cache-Control: no-store are set unless given here; the
                  site's security headers and Retry-After (from the rule) cannot be changed.
                </Text>
                {form.headers.map((h, i) => (
                  <Group key={i} wrap="nowrap">
                    <TextInput
                      placeholder="X-Robots-Tag"
                      w={220}
                      ff="monospace"
                      value={h.name}
                      onChange={(e) => set("headers", form.headers.map((x, j) => (j === i ? { ...x, name: e.currentTarget.value } : x)))}
                    />
                    <TextInput
                      placeholder="noindex"
                      style={{ flex: 1 }}
                      ff="monospace"
                      value={h.value}
                      onChange={(e) => set("headers", form.headers.map((x, j) => (j === i ? { ...x, value: e.currentTarget.value } : x)))}
                    />
                    <ActionIcon variant="subtle" color="red" onClick={() => set("headers", form.headers.filter((_, j) => j !== i))} aria-label="Remove header">
                      <IconTrash size={16} />
                    </ActionIcon>
                  </Group>
                ))}
                <Button variant="subtle" size="xs" w="fit-content" leftSection={<IconPlus size={14} />} onClick={() => set("headers", [...form.headers, { name: "", value: "" }])}>
                  Header
                </Button>
              </Stack>
            </Tabs.Panel>
          </Tabs>
          <TextInput label="What changed" placeholder="shown in the version history" value={form.note} onChange={(e) => set("note", e.currentTarget.value)} />
          <Group justify="end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!form.name.trim() || !form.html.trim() || preview.isError}>
              {form.id ? "Save as a new version" : "Create"}
            </Button>
          </Group>
        </Stack>
        <PreviewPanel preview={preview.data} loading={preview.isFetching} error={preview.error?.message} />
      </SimpleGrid>
    </Modal>
  );
}

function Versions({ template, onClose }: { template: ResponseTemplate; onClose: () => void }) {
  const invalidate = useInvalidate();
  const versions = useQuery({ queryKey: ["crawler-templates", template.id, "versions"], queryFn: () => api<TemplateVersion[]>(`/crawler/templates/${template.id}/versions/`) });
  const [picked, setPicked] = useState<number | null>(null);
  const [mode, setMode] = useState("page");
  const rollback = useMutation({
    mutationFn: (version: number) => post<ResponseTemplate>(`/crawler/templates/${template.id}/rollback/`, { version }),
    onSuccess: (t) => (notifyOk(`${t.name}: v${t.current?.number} is current (a copy of v${picked})`), invalidate(), onClose()),
  });
  const list = versions.data ?? [];
  const current = list.find((v) => v.id === template.current?.id);
  const chosen = list.find((v) => v.number === picked) ?? list[0];
  const preview = useQuery({
    queryKey: ["crawler-templates", template.id, "preview", chosen?.number],
    queryFn: () => post<TemplatePreview>("/crawler/templates/preview/", { template: template.id, version: chosen!.number }),
    enabled: !!chosen,
  });
  return (
    <Modal opened onClose={onClose} title={`${template.name}: versions`} size="95%">
      {!versions.data ? (
        <QueryState query={versions} what="the versions" />
      ) : (
        <SimpleGrid cols={{ base: 1, lg: 2 }}>
          <Table verticalSpacing="xs" highlightOnHover>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Version</Table.Th>
                <Table.Th>What changed</Table.Th>
                <Table.Th>By</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {list.map((v) => (
                <Table.Tr key={v.id} onClick={() => setPicked(v.number)} style={{ cursor: "pointer" }} bg={chosen?.id === v.id ? "var(--mantine-primary-color-light)" : undefined}>
                  <Table.Td>
                    <Group gap={6}>
                      <Text fw={600}>v{v.number}</Text>
                      {v.id === template.current?.id && (
                        <Badge size="xs" color="teal">
                          current
                        </Badge>
                      )}
                    </Group>
                  </Table.Td>
                  <Table.Td>{v.note || "—"}</Table.Td>
                  <Table.Td>
                    <Text size="sm">{v.created_by ?? "system"}</Text>
                    <Text size="xs" c="dimmed">
                      {fmtDate(v.created_at)}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    {v.id !== template.current?.id && (
                      <Button
                        size="compact-xs"
                        variant="light"
                        onClick={(e) => (e.stopPropagation(), setPicked(v.number), rollback.mutate(v.number))}
                        loading={rollback.isPending && rollback.variables === v.number}
                      >
                        Make current
                      </Button>
                    )}
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          <Stack gap="xs">
            <Group justify="space-between">
              <Text fw={500} size="sm">
                v{chosen?.number}
              </Text>
              <SegmentedControl
                size="xs"
                value={mode}
                onChange={setMode}
                data={[
                  { value: "page", label: "Page" },
                  { value: "diff", label: "Changes against current" },
                ]}
              />
            </Group>
            {mode === "page" ? (
              preview.data ? (
                <PageFrame body={preview.data.body} height={420} />
              ) : (
                <Loading />
              )
            ) : (
              <Box h={420}>
                <Suspense fallback={<Loading />}>
                  <DiffView a={current?.html ?? ""} b={chosen?.html ?? ""} language="html" unified />
                </Suspense>
              </Box>
            )}
          </Stack>
        </SimpleGrid>
      )}
    </Modal>
  );
}

export default function TemplatesTab({ overview }: { overview: CrawlerOverview }) {
  const templates = useTemplates();
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState<Draft | null>(null);
  const [history, setHistory] = useState<ResponseTemplate | null>(null);
  const [previewing, setPreviewing] = useState<ResponseTemplate | null>(null);
  const setDefault = useMutation({
    mutationFn: ({ t, on }: { t: ResponseTemplate; on: boolean }) => post<ResponseTemplate>(`/crawler/templates/${t.id}/default/`, { is_default: on }),
    onSuccess: (t) => (notifyOk(t.is_default ? `${t.name} now answers every ${t.status}: apply to send it to the sites` : `${t.status} answers with the bare status again`), invalidate()),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/crawler/templates/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Template deleted"), invalidate()),
  });
  if (!templates.data) return <QueryState query={templates} what="the templates" />;
  const edit = (t: ResponseTemplate, copy = false) =>
    setEditing({
      id: copy ? undefined : t.id,
      name: copy ? `${t.name} (copy)` : t.name,
      status: t.status,
      description: t.description,
      html: t.current?.html ?? "",
      css: t.current?.css ?? "",
      headers: toHeaders(t.current?.headers ?? {}),
      note: copy ? `copied from ${t.name} v${t.current?.number}` : "",
    });
  return (
    <Stack>
      <Group justify="space-between" align="start">
        <Text size="sm" c="dimmed" maw={760}>
          The page an answering action responds with; the HTTP status is always the action's (a 403 page answers 403 only). A status answers with a page once one of its templates is
          the default, or an A/B variant names one; otherwise it is the bare status, as before. A change makes the sites using it pending until the next apply, which validates
          the config, checks the answers and rolls back a site that stops working.
        </Text>
        <Button leftSection={<IconPlus size={16} />} onClick={() => setEditing({ name: "", status: 403, description: "", html: STARTER, css: "", headers: [], note: "" })}>
          New template
        </Button>
      </Group>
      {overview.template_statuses.map((st) => {
        const list = templates.data.filter((t) => t.status === st.value);
        const current = list.find((t) => t.is_default);
        return (
          <Card withBorder key={st.value} padding="sm">
            <Group justify="space-between" mb="xs">
              <Group gap="xs">
                <Text fw={600}>{st.label}</Text>
                {st.action && <ActionBadge action={st.action} />}
              </Group>
              <Text size="xs" c={current ? undefined : "dimmed"}>
                {current ? `Default: ${current.name} v${current.current?.number}` : "No default: answers with the bare status"}
              </Text>
            </Group>
            {list.length === 0 ? (
              <Text size="sm" c="dimmed">
                No templates for {st.value}
              </Text>
            ) : (
              <Table verticalSpacing={4}>
                <Table.Tbody>
                  {list.map((t) => (
                    <Table.Tr key={t.id}>
                      <Table.Td>
                        <Group gap={6}>
                          <Text size="sm" fw={500}>
                            {t.name}
                          </Text>
                          {t.is_default && (
                            <Badge size="xs" color="teal">
                              default
                            </Badge>
                          )}
                          {t.builtin && (
                            <Badge size="xs" variant="outline" color="gray">
                              shipped
                            </Badge>
                          )}
                        </Group>
                        {t.description && (
                          <Text size="xs" c="dimmed">
                            {t.description}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td w={160}>
                        <Text size="xs" c="dimmed">
                          v{t.current?.number ?? "—"} · {t.versions} version{t.versions === 1 ? "" : "s"}
                          {t.variants ? ` · ${t.variants} A/B variant${t.variants === 1 ? "" : "s"}` : ""}
                        </Text>
                      </Table.Td>
                      <Table.Td w={240}>
                        <Group gap={2} wrap="nowrap" justify="end">
                          <Tooltip label="Preview">
                            <ActionIcon variant="subtle" onClick={() => setPreviewing(t)} aria-label={`Preview ${t.name}`}>
                              <IconEye size={16} />
                            </ActionIcon>
                          </Tooltip>
                          <Tooltip label="Edit (saves a new version)">
                            <ActionIcon variant="subtle" onClick={() => edit(t)} aria-label={`Edit ${t.name}`}>
                              <IconPencil size={16} />
                            </ActionIcon>
                          </Tooltip>
                          <Tooltip label="Copy into a new template">
                            <ActionIcon variant="subtle" onClick={() => edit(t, true)} aria-label={`Copy ${t.name}`}>
                              <IconCopy size={16} />
                            </ActionIcon>
                          </Tooltip>
                          <Tooltip label="Versions and rollback">
                            <ActionIcon variant="subtle" onClick={() => setHistory(t)} aria-label={`Versions of ${t.name}`}>
                              <IconHistory size={16} />
                            </ActionIcon>
                          </Tooltip>
                          <Tooltip label={t.is_default ? "Stop using it for every answer" : `Answer every ${t.status} with it`}>
                            <ActionIcon variant="subtle" color={t.is_default ? "orange" : "teal"} onClick={() => setDefault.mutate({ t, on: !t.is_default })} aria-label={`Default ${t.name}`}>
                              {t.is_default ? <IconStarOff size={16} /> : <IconStar size={16} />}
                            </ActionIcon>
                          </Tooltip>
                          <Tooltip label={t.is_default ? "Choose another default first" : t.variants ? "An A/B variant answers with it" : "Delete"}>
                            <ActionIcon
                              variant="subtle"
                              color="red"
                              disabled={t.is_default || t.variants > 0}
                              onClick={() => window.confirm(`Delete ${t.name} and its ${t.versions} versions?`) && remove.mutate(t.id)}
                              aria-label={`Delete ${t.name}`}
                            >
                              <IconTrash size={16} />
                            </ActionIcon>
                          </Tooltip>
                        </Group>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Card>
        );
      })}
      {editing && <TemplateEditor draft={editing} overview={overview} onClose={() => setEditing(null)} />}
      {history && <Versions template={history} onClose={() => setHistory(null)} />}
      {previewing && <SavedPreview template={previewing} onClose={() => setPreviewing(null)} />}
    </Stack>
  );
}

function SavedPreview({ template, onClose }: { template: ResponseTemplate; onClose: () => void }) {
  const preview = useQuery({
    queryKey: ["crawler-templates", template.id, "preview", "current"],
    queryFn: () => post<TemplatePreview>("/crawler/templates/preview/", { template: template.id }),
  });
  return (
    <Modal opened onClose={onClose} title={`${template.name} v${template.current?.number}`} size="xl">
      <PreviewPanel preview={preview.data} loading={preview.isFetching} error={preview.error?.message} />
    </Modal>
  );
}
