/**
 * Files on one server (admins): a directory browser over SFTP inside the server's allowed directories, with
 * search, sorting, create / rename / copy / move / delete (one or many), uploads, downloads and the editor.
 */
import {
  ActionIcon,
  Alert,
  Anchor,
  Breadcrumbs,
  Button,
  Card,
  Checkbox,
  Code,
  FileButton,
  Group,
  List,
  Menu,
  Modal,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Title,
  Tooltip,
  UnstyledButton,
} from "@mantine/core";
import {
  IconArrowUp,
  IconChevronDown,
  IconChevronUp,
  IconCopy,
  IconDots,
  IconDownload,
  IconFile,
  IconFilePlus,
  IconFolder,
  IconFolderPlus,
  IconLink,
  IconPencil,
  IconRefresh,
  IconSearch,
  IconSettings,
  IconTransfer,
  IconTrash,
  IconUpload,
  IconX,
} from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";

import { api, type Server } from "../api";
import { Loading, ago, fmtDate } from "../components/common";
import { CsvButton } from "../components/Export";
import { notifyOk } from "../components/notify";
import { filesApi, fmtSize, isDir, isFile, type Entry, type FilesApi } from "../files/api";
import FileEditor from "../files/FileEditor";
import type { CsvColumn } from "../lib/csv";

const ENTRY_CSV: CsvColumn<Entry>[] = [
  { label: "Name", value: (e) => e.name },
  { label: "Path", value: (e) => e.path },
  { label: "Type", value: (e) => e.type },
  { label: "Size, bytes", value: (e) => e.size },
  { label: "Permissions", value: (e) => e.mode },
  { label: "Modified", value: (e) => e.mtime },
];

type SortKey = "name" | "size" | "mtime";
type Dialog =
  | { kind: "make"; type: "file" | "dir" }
  | { kind: "rename"; entry: Entry }
  | { kind: "transfer"; op: "move" | "copy"; items: string[] }
  | { kind: "remove"; items: string[] }
  | { kind: "roots" };

const base = (p: string) => p.split("/").pop() || p;

function EntryIcon({ e }: { e: Entry }) {
  if (e.type === "link") return <IconLink size={16} color="var(--mantine-color-dimmed)" />;
  return e.type === "dir" ? <IconFolder size={16} color="var(--mantine-color-yellow-6)" /> : <IconFile size={16} color="var(--mantine-color-dimmed)" />;
}

function NameDialog({ title, label, initial, onSubmit, onClose, pending }: {
  title: string;
  label: string;
  initial: string;
  onSubmit: (name: string) => void;
  onClose: () => void;
  pending: boolean;
}) {
  const [name, setName] = useState(initial);
  return (
    <Modal opened onClose={onClose} title={title}>
      <form onSubmit={(ev) => (ev.preventDefault(), name.trim() && onSubmit(name.trim()))}>
        <Stack>
          <TextInput label={label} value={name} onChange={(e) => setName(e.currentTarget.value)} data-autofocus />
          <Group justify="end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" loading={pending} disabled={!name.trim()}>
              OK
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function RootsDialog({ serverId, files, onClose }: { serverId: string; files: FilesApi; onClose: () => void }) {
  const qc = useQueryClient();
  const roots = useQuery({ queryKey: ["file-roots", serverId], queryFn: files.roots });
  const [text, setText] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (list: string[]) => files.setRoots(list),
    onSuccess: () => {
      notifyOk("Allowed directories saved");
      qc.invalidateQueries({ queryKey: ["files", serverId] });
      qc.invalidateQueries({ queryKey: ["file-roots", serverId] });
      onClose();
    },
  });
  if (!roots.data) return null;
  const value = text ?? (roots.data.custom ? roots.data.roots.join("\n") : "");
  return (
    <Modal opened onClose={onClose} title="Allowed directories" size="lg">
      <Stack>
        <Text size="sm" c="dimmed">
          The file manager opens only these directories and what is inside them (links leading out are not followed). It logs in as the deploy user, so the
          server's own permissions apply as well. Empty: the default, <Code>{roots.data.default.join(", ")}</Code>.
        </Text>
        <Textarea label="One directory per line" autosize minRows={3} value={value} onChange={(e) => setText(e.currentTarget.value)} ff="monospace" />
        <Text size="xs" c="dimmed">
          System directories cannot be added: {roots.data.system.join(", ")}.
        </Text>
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate(value.split("\n").map((l) => l.trim()).filter(Boolean))} loading={save.isPending}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export default function ServerFilesPage() {
  const { id = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const path = params.get("path") ?? undefined;
  const files = useMemo(() => filesApi(id), [id]);
  const qc = useQueryClient();
  const server = useQuery({ queryKey: ["server", id], queryFn: () => api<Server>(`/servers/${id}/`) });
  const listing = useQuery({ queryKey: ["files", id, path ?? ""], queryFn: () => files.list(path), retry: false });

  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const [searched, setSearched] = useState<string | null>(null);
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "name", desc: false });
  const [picked, setPicked] = useState<string[]>([]);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [overwrite, setOverwrite] = useState(false);

  const here = listing.data?.path ?? path ?? "";
  const search = useQuery({
    queryKey: ["files-search", id, here, searched],
    queryFn: () => files.search(here, searched!),
    enabled: searched != null,
    retry: false,
  });

  const go = (to: string) => {
    setPicked([]);
    setSearched(null);
    setFilter("");
    setParams({ path: to });
  };
  const refresh = () => qc.invalidateQueries({ queryKey: ["files", id] });
  const done = (message: string) => {
    notifyOk(message);
    setPicked([]);
    setDialog(null);
    refresh();
  };

  const make = useMutation({
    mutationFn: ({ name, type }: { name: string; type: "file" | "dir" }) => files.make(here, name, type),
    onSuccess: (r, v) => (done(`Created ${base(r.path)}`), v.type === "file" && setEditing(r.path)),
  });
  const rename = useMutation({ mutationFn: ({ path, name }: { path: string; name: string }) => files.rename(path, name), onSuccess: (r) => done(`Renamed to ${base(r.path)}`) });
  const transfer = useMutation({
    mutationFn: ({ op, items, destination }: { op: "move" | "copy"; items: string[]; destination: string }) => files[op](items, destination),
    onSuccess: (r, v) => done(`${v.op === "move" ? "Moved" : "Copied"} ${r.paths.length} item${r.paths.length === 1 ? "" : "s"}`),
  });
  const remove = useMutation({ mutationFn: (items: string[]) => files.remove(items), onSuccess: (r) => done(`Deleted ${r.deleted.length} item${r.deleted.length === 1 ? "" : "s"}`) });
  const upload = useMutation({
    mutationFn: (list: File[]) => files.upload(here, list, overwrite),
    onSuccess: (r) => done(`Uploaded ${r.uploaded.length} file${r.uploaded.length === 1 ? "" : "s"}`),
    onError: () => refresh(), // some files may have gone up before the failure
  });

  const rows = useMemo(() => {
    const source = searched != null ? (search.data?.results ?? []) : (listing.data?.entries ?? []);
    const f = filter.trim().toLowerCase();
    const shown = f ? source.filter((e) => e.name.toLowerCase().includes(f)) : source;
    const dirsFirst = (a: Entry, b: Entry) => Number(isDir(b)) - Number(isDir(a));
    const cmp = {
      name: (a: Entry, b: Entry) => a.name.localeCompare(b.name, undefined, { numeric: true }),
      size: (a: Entry, b: Entry) => (a.size ?? -1) - (b.size ?? -1),
      mtime: (a: Entry, b: Entry) => (a.mtime ?? "").localeCompare(b.mtime ?? ""),
    }[sort.key];
    return [...shown].sort((a, b) => dirsFirst(a, b) || (sort.desc ? -cmp(a, b) : cmp(a, b)));
  }, [listing.data, search.data, searched, filter, sort]);

  const open = (e: Entry) => (isDir(e) ? go(e.path) : isFile(e) ? setEditing(e.path) : undefined);
  const toggle = (p: string) => setPicked((x) => (x.includes(p) ? x.filter((y) => y !== p) : [...x, p]));
  const header = (key: SortKey, label: string) => (
    <UnstyledButton onClick={() => setSort((s) => ({ key, desc: s.key === key ? !s.desc : false }))}>
      <Group gap={2} wrap="nowrap">
        <Text size="sm" fw={600}>
          {label}
        </Text>
        {sort.key === key && (sort.desc ? <IconChevronDown size={14} /> : <IconChevronUp size={14} />)}
      </Group>
    </UnstyledButton>
  );

  const data = listing.data;
  const crumbs = data ? [data.root, ...data.path.slice(data.root.length).split("/").filter(Boolean)] : [];

  return (
    <Stack>
      <Group justify="space-between" align="flex-end">
        <div>
          <Anchor component={Link} to="/servers" size="sm">
            ← Servers
          </Anchor>
          <Title order={2}>Files · {server.data?.name ?? "…"}</Title>
          <Text size="sm" c="dimmed">
            Over SFTP as the deploy user, inside the allowed directories. Every change is in the audit log; saved files keep their previous versions.
          </Text>
        </div>
        <Button variant="subtle" leftSection={<IconSettings size={16} />} onClick={() => setDialog({ kind: "roots" })}>
          Allowed directories
        </Button>
      </Group>

      {listing.error && (
        <Alert color="red" icon={<IconX size={18} />} title="Cannot open this directory">
          {listing.error.message}
          {path && (
            <Anchor size="sm" ml="xs" onClick={() => setParams({})}>
              Back to the start
            </Anchor>
          )}
        </Alert>
      )}

      {data && (
        <Card withBorder padding="sm">
          <Group justify="space-between" wrap="wrap" gap="xs">
            <Group gap="xs" wrap="nowrap" style={{ minWidth: 0 }}>
              {data.roots.length > 1 && (
                <Select size="xs" w={200} data={data.roots} value={data.root} allowDeselect={false} onChange={(r) => r && go(r)} aria-label="Allowed directory" />
              )}
              <Tooltip label="Up">
                <ActionIcon variant="subtle" disabled={!data.parent} onClick={() => data.parent && go(data.parent)} aria-label="Up">
                  <IconArrowUp size={16} />
                </ActionIcon>
              </Tooltip>
              <Breadcrumbs separator="/" style={{ flexWrap: "wrap" }}>
                {crumbs.map((c, i) => {
                  const to = i === 0 ? data.root : `${data.root}/${crumbs.slice(1, i + 1).join("/")}`;
                  return i === crumbs.length - 1 ? (
                    <Text key={to} size="sm" fw={600}>
                      {c}
                    </Text>
                  ) : (
                    <Anchor key={to} size="sm" onClick={() => go(to)}>
                      {c}
                    </Anchor>
                  );
                })}
              </Breadcrumbs>
            </Group>
            <Group gap="xs">
              <Button size="xs" variant="light" leftSection={<IconFilePlus size={14} />} onClick={() => setDialog({ kind: "make", type: "file" })}>
                New file
              </Button>
              <Button size="xs" variant="light" leftSection={<IconFolderPlus size={14} />} onClick={() => setDialog({ kind: "make", type: "dir" })}>
                New folder
              </Button>
              <FileButton multiple onChange={(list) => list.length && upload.mutate(list)}>
                {(props) => (
                  <Button {...props} size="xs" variant="light" leftSection={<IconUpload size={14} />} loading={upload.isPending}>
                    Upload
                  </Button>
                )}
              </FileButton>
              <Tooltip label="Upload replaces files of the same name (the old one is kept as a version if it is text)">
                <Switch size="xs" label="overwrite" checked={overwrite} onChange={(e) => setOverwrite(e.currentTarget.checked)} />
              </Tooltip>
              <Tooltip label="Refresh">
                <ActionIcon variant="subtle" onClick={refresh} loading={listing.isFetching} aria-label="Refresh">
                  <IconRefresh size={16} />
                </ActionIcon>
              </Tooltip>
            </Group>
          </Group>
          <Group mt="xs" gap="xs">
            <TextInput size="xs" placeholder="Filter this list" value={filter} onChange={(e) => setFilter(e.currentTarget.value)} w={200} />
            <form onSubmit={(e) => (e.preventDefault(), query.trim().length >= 2 && setSearched(query.trim()))}>
              <TextInput
                size="xs"
                placeholder="Search names below here, Enter"
                leftSection={<IconSearch size={14} />}
                value={query}
                onChange={(e) => setQuery(e.currentTarget.value)}
                w={260}
                rightSection={
                  searched != null ? (
                    <ActionIcon size="xs" variant="subtle" onClick={() => (setSearched(null), setQuery(""))} aria-label="Clear search">
                      <IconX size={12} />
                    </ActionIcon>
                  ) : null
                }
              />
            </form>
            {searched != null && (
              <Text size="xs" c="dimmed">
                {search.isFetching ? "searching…" : `${search.data?.results.length ?? 0} found for “${searched}”${search.data?.truncated ? " (stopped early: narrow it down)" : ""}`}
              </Text>
            )}
            <div style={{ marginLeft: "auto" }}>
              <CsvButton name={`files-${server.data?.name ?? id}`} columns={ENTRY_CSV} rows={rows} />
            </div>
          </Group>
        </Card>
      )}

      {picked.length > 0 && (
        <Card withBorder padding="xs">
          <Group gap="xs">
            <Text size="sm">{picked.length} selected</Text>
            <Button size="xs" variant="light" leftSection={<IconTransfer size={14} />} onClick={() => setDialog({ kind: "transfer", op: "move", items: picked })}>
              Move to…
            </Button>
            <Button size="xs" variant="light" leftSection={<IconCopy size={14} />} onClick={() => setDialog({ kind: "transfer", op: "copy", items: picked })}>
              Copy to…
            </Button>
            <Button size="xs" variant="light" color="red" leftSection={<IconTrash size={14} />} onClick={() => setDialog({ kind: "remove", items: picked })}>
              Delete
            </Button>
            <Button size="xs" variant="subtle" onClick={() => setPicked([])}>
              Clear
            </Button>
          </Group>
        </Card>
      )}

      {listing.isLoading ? (
        <Loading />
      ) : (
        data && (
          <Card withBorder padding={0}>
            <Table.ScrollContainer minWidth={720}>
              <Table highlightOnHover verticalSpacing={6} horizontalSpacing="md">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th w={36}>
                      <Checkbox
                        aria-label="Select all"
                        checked={rows.length > 0 && rows.every((e) => picked.includes(e.path))}
                        onChange={(ev) => setPicked(ev.currentTarget.checked ? rows.map((e) => e.path) : [])}
                      />
                    </Table.Th>
                    <Table.Th>{header("name", "Name")}</Table.Th>
                    <Table.Th w={100}>{header("size", "Size")}</Table.Th>
                    <Table.Th w={120}>Permissions</Table.Th>
                    <Table.Th w={150}>{header("mtime", "Modified")}</Table.Th>
                    <Table.Th w={44} />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((e) => (
                    <Table.Tr key={e.path}>
                      <Table.Td>
                        <Checkbox aria-label={`Select ${e.name}`} checked={picked.includes(e.path)} onChange={() => toggle(e.path)} />
                      </Table.Td>
                      <Table.Td>
                        <UnstyledButton onClick={() => open(e)} disabled={e.type === "link" && !e.target_type}>
                          <Group gap={8} wrap="nowrap">
                            <EntryIcon e={e} />
                            <div style={{ minWidth: 0 }}>
                              <Text size="sm" truncate>
                                {e.name}
                              </Text>
                              {searched != null && (
                                <Text size="xs" c="dimmed" truncate>
                                  {e.path}
                                </Text>
                              )}
                              {e.type === "link" && !e.target_type && (
                                <Text size="xs" c="dimmed">
                                  link out of the allowed directories
                                </Text>
                              )}
                            </div>
                          </Group>
                        </UnstyledButton>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm" c="dimmed">
                          {fmtSize(e.size)}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <Code>{e.mode}</Code>
                      </Table.Td>
                      <Table.Td>
                        <Tooltip label={e.mtime ? fmtDate(e.mtime) : ""} disabled={!e.mtime}>
                          <Text size="sm" c="dimmed">
                            {e.mtime ? ago(e.mtime) : ""}
                          </Text>
                        </Tooltip>
                      </Table.Td>
                      <Table.Td>
                        <Menu position="bottom-end" withinPortal>
                          <Menu.Target>
                            <ActionIcon variant="subtle" aria-label={`Actions for ${e.name}`}>
                              <IconDots size={16} />
                            </ActionIcon>
                          </Menu.Target>
                          <Menu.Dropdown>
                            {isFile(e) && (
                              <Menu.Item leftSection={<IconPencil size={14} />} onClick={() => setEditing(e.path)}>
                                Edit
                              </Menu.Item>
                            )}
                            {isFile(e) && (
                              <Menu.Item leftSection={<IconDownload size={14} />} component="a" href={files.downloadUrl(e.path)}>
                                Download
                              </Menu.Item>
                            )}
                            <Menu.Item leftSection={<IconPencil size={14} />} onClick={() => setDialog({ kind: "rename", entry: e })}>
                              Rename
                            </Menu.Item>
                            <Menu.Item leftSection={<IconCopy size={14} />} onClick={() => setDialog({ kind: "transfer", op: "copy", items: [e.path] })}>
                              Copy to…
                            </Menu.Item>
                            <Menu.Item leftSection={<IconTransfer size={14} />} onClick={() => setDialog({ kind: "transfer", op: "move", items: [e.path] })}>
                              Move to…
                            </Menu.Item>
                            <Menu.Divider />
                            <Menu.Item color="red" leftSection={<IconTrash size={14} />} onClick={() => setDialog({ kind: "remove", items: [e.path] })}>
                              Delete
                            </Menu.Item>
                          </Menu.Dropdown>
                        </Menu>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                  {rows.length === 0 && (
                    <Table.Tr>
                      <Table.Td colSpan={6}>
                        <Text size="sm" c="dimmed" ta="center" py="md">
                          {searched != null ? (search.isFetching ? "Searching…" : "Nothing found") : filter ? "Nothing matches the filter" : "Empty directory"}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  )}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Card>
        )
      )}

      {dialog?.kind === "make" && (
        <NameDialog
          title={dialog.type === "dir" ? "New folder" : "New file"}
          label={`Name, in ${here}`}
          initial=""
          pending={make.isPending}
          onClose={() => setDialog(null)}
          onSubmit={(name) => make.mutate({ name, type: dialog.type })}
        />
      )}
      {dialog?.kind === "rename" && (
        <NameDialog
          title={`Rename ${dialog.entry.name}`}
          label="New name"
          initial={dialog.entry.name}
          pending={rename.isPending}
          onClose={() => setDialog(null)}
          onSubmit={(name) => rename.mutate({ path: dialog.entry.path, name })}
        />
      )}
      {dialog?.kind === "transfer" && (
        <NameDialog
          title={`${dialog.op === "move" ? "Move" : "Copy"} ${dialog.items.length === 1 ? base(dialog.items[0]) : `${dialog.items.length} items`}`}
          label="Into the directory (absolute path)"
          initial={here}
          pending={transfer.isPending}
          onClose={() => setDialog(null)}
          onSubmit={(destination) => transfer.mutate({ op: dialog.op, items: dialog.items, destination })}
        />
      )}
      {dialog?.kind === "remove" && (
        <Modal opened onClose={() => setDialog(null)} title="Delete for good?">
          <Stack>
            <Text size="sm">
              {dialog.items.length === 1 ? "This" : `These ${dialog.items.length} items`} will be deleted from the server, folders with everything in them. Links are removed,
              not what they point to. This cannot be undone.
            </Text>
            <List size="sm" spacing={2} mah={200} style={{ overflow: "auto" }}>
              {dialog.items.map((p) => (
                <List.Item key={p}>
                  <Code>{p}</Code>
                </List.Item>
              ))}
            </List>
            <Group justify="end">
              <Button variant="default" onClick={() => setDialog(null)}>
                Cancel
              </Button>
              <Button color="red" onClick={() => remove.mutate(dialog.items)} loading={remove.isPending}>
                Delete
              </Button>
            </Group>
          </Stack>
        </Modal>
      )}
      {dialog?.kind === "roots" && <RootsDialog serverId={id} files={files} onClose={() => setDialog(null)} />}
      {editing && <FileEditor files={files} path={editing} onClose={() => (setEditing(null), refresh())} />}
    </Stack>
  );
}
