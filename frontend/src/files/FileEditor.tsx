/**
 * Editing one file: CodeMirror, Mod-S to save, a review of the changes before saving, the file's versions
 * with restore. A save carries the hash of what was opened; if the file changed on the server meanwhile (409)
 * the operator compares, overwrites or reloads, never loses either side silently.
 */
import { Alert, Badge, Button, Group, Kbd, Loader, Modal, ScrollArea, SegmentedControl, Stack, Text, Tooltip, UnstyledButton } from "@mantine/core";
import { IconAlertTriangle, IconDeviceFloppy, IconGitCompare, IconHistory, IconRefresh } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Suspense, lazy, useState } from "react";

import { ApiError } from "../api";
import { ago, fmtDate } from "../components/common";
import { notifyOk } from "../components/notify";
import { fmtSize, type FilesApi, type OpenedFile } from "./api";

const CodeEditor = lazy(() => import("./editors").then((m) => ({ default: m.CodeEditor })));
const DiffView = lazy(() => import("./editors").then((m) => ({ default: m.DiffView })));

type Panel = "edit" | "changes" | "versions";

function Loading() {
  return (
    <Group justify="center" p="xl">
      <Loader size="sm" />
    </Group>
  );
}

function Versions({ files, file, doc, onRestored }: { files: FilesApi; file: OpenedFile; doc: string; onRestored: () => void }) {
  const versions = useQuery({ queryKey: ["file-versions", file.path], queryFn: () => files.versions(file.path) });
  const [picked, setPicked] = useState<number | null>(null);
  const version = useQuery({ queryKey: ["file-version", picked], queryFn: () => files.version(picked!), enabled: picked != null });
  const restore = useMutation({
    mutationFn: () => files.restore(picked!, file.sha256),
    meta: { handles: [409] },
    onSuccess: () => (notifyOk("Version restored; what it replaced is kept as a version too"), onRestored()),
  });
  if (!versions.data) return <Loading />;
  if (!versions.data.length)
    return (
      <Text c="dimmed" p="md">
        No earlier versions yet: one is kept each time the file is saved, restored or uploaded over from here.
      </Text>
    );
  return (
    <Group align="stretch" gap={0} wrap="nowrap" h="100%">
      <ScrollArea w={260} style={{ borderRight: "1px solid var(--mantine-color-default-border)" }}>
        {versions.data.map((v) => (
          <UnstyledButton key={v.id} onClick={() => setPicked(v.id)} p="xs" w="100%" bg={picked === v.id ? "var(--mantine-color-default-hover)" : undefined}>
            <Text size="sm">{fmtDate(v.created_at)}</Text>
            <Text size="xs" c="dimmed">
              before a {v.reason} by {v.saved_by ?? "system"} · {fmtSize(v.size)}
            </Text>
          </UnstyledButton>
        ))}
      </ScrollArea>
      <Stack gap={0} style={{ flex: 1, minWidth: 0 }}>
        {picked == null ? (
          <Text c="dimmed" p="md">
            Pick a version to compare it with the editor's content.
          </Text>
        ) : !version.data ? (
          <Loading />
        ) : version.data.content == null ? (
          <Text c="dimmed" p="md">
            That version is not UTF-8 text.
          </Text>
        ) : (
          <>
            <Group justify="space-between" p="xs">
              <Text size="sm" c="dimmed">
                Left: the version · right: the editor now
              </Text>
              <Button size="xs" onClick={() => restore.mutate()} loading={restore.isPending}>
                Restore this version
              </Button>
            </Group>
            {restore.error instanceof ApiError && restore.error.status === 409 && (
              <Alert color="orange" mx="xs">
                The file changed on the server: reload it first.
              </Alert>
            )}
            <div style={{ flex: 1, minHeight: 0 }}>
              <Suspense fallback={<Loading />}>
                <DiffView a={version.data.content} b={doc} language={file.language} />
              </Suspense>
            </div>
          </>
        )}
      </Stack>
    </Group>
  );
}

function Editor({ files, opened, onClose }: { files: FilesApi; opened: OpenedFile; onClose: () => void }) {
  const qc = useQueryClient();
  // What the server has as far as we know: the editor saves against this hash.
  const [base, setBase] = useState({ content: opened.content, sha256: opened.sha256 });
  const [doc, setDoc] = useState(opened.content);
  const [panel, setPanel] = useState<Panel>("edit");
  const [conflict, setConflict] = useState<OpenedFile | null>(null);
  const [generation, setGeneration] = useState(0); // a new value remounts the editor with fresh content
  const dirty = doc !== base.content;

  const save = useMutation({
    mutationFn: (expected: string) => files.save({ path: opened.path, content: doc, expected_sha256: expected, bom: opened.bom }),
    meta: { handles: [409] },
    onSuccess: (r) => {
      setBase({ content: doc, sha256: r.sha256 });
      setConflict(null);
      notifyOk(r.unchanged ? "No changes to save" : `Saved ${opened.path.split("/").pop()}`);
      qc.invalidateQueries({ queryKey: ["files"] });
      qc.invalidateQueries({ queryKey: ["file-versions", opened.path] });
    },
    onError: async (e) => {
      if (e instanceof ApiError && e.status === 409) setConflict(await files.read(opened.path));
    },
  });
  const doSave = () => !save.isPending && dirty && save.mutate(base.sha256);

  const reload = async () => {
    const fresh = await files.read(opened.path);
    setBase({ content: fresh.content, sha256: fresh.sha256 });
    setDoc(fresh.content);
    setConflict(null);
    setPanel("edit");
    setGeneration((g) => g + 1);
  };

  const close = () => (!dirty || window.confirm("Close without saving your changes?")) && onClose();

  return (
    <Modal
      opened
      onClose={close}
      fullScreen
      padding={0}
      withCloseButton={false}
      styles={{ body: { height: "100dvh", display: "flex", flexDirection: "column" } }}
    >
      <Group justify="space-between" px="md" py="xs" wrap="nowrap" style={{ borderBottom: "1px solid var(--mantine-color-default-border)" }}>
        <div style={{ minWidth: 0 }}>
          <Group gap="xs" wrap="nowrap">
            <Text fw={600} truncate>
              {opened.path.split("/").pop()}
            </Text>
            {dirty && (
              <Badge size="sm" color="orange" variant="light">
                unsaved
              </Badge>
            )}
          </Group>
          <Text size="xs" c="dimmed" truncate>
            {opened.path} · {opened.language} · UTF-8{opened.bom ? " with BOM" : ""} · opened {ago(opened.mtime)}
          </Text>
        </div>
        <Group gap="xs" wrap="nowrap">
          <SegmentedControl
            size="xs"
            value={panel}
            onChange={(v) => setPanel(v as Panel)}
            data={[
              { value: "edit", label: "Edit" },
              { value: "changes", label: "Changes", disabled: !dirty },
              { value: "versions", label: "Versions" },
            ]}
          />
          <Tooltip label={<>Save <Kbd size="xs">Ctrl/⌘ S</Kbd></>}>
            <Button size="xs" leftSection={<IconDeviceFloppy size={14} />} onClick={doSave} disabled={!dirty} loading={save.isPending}>
              Save
            </Button>
          </Tooltip>
          <Button size="xs" variant="default" onClick={close}>
            Close
          </Button>
        </Group>
      </Group>

      {conflict && (
        <Alert color="orange" icon={<IconAlertTriangle size={18} />} radius={0} title="The file changed on the server since you opened it">
          <Group gap="xs" mt={4}>
            <Button size="xs" variant="light" leftSection={<IconGitCompare size={14} />} onClick={() => setPanel("changes")}>
              Compare with the server
            </Button>
            <Button size="xs" color="orange" onClick={() => save.mutate(conflict.sha256)}>
              Overwrite with mine
            </Button>
            <Button size="xs" variant="default" leftSection={<IconRefresh size={14} />} onClick={() => window.confirm("Discard your changes?") && reload()}>
              Discard mine, reload
            </Button>
          </Group>
        </Alert>
      )}

      <div style={{ flex: 1, minHeight: 0 }}>
        <Suspense fallback={<Loading />}>
          <div style={{ display: panel === "edit" ? "block" : "none", height: "100%" }}>
            <CodeEditor key={generation} initial={doc} language={opened.language} onChange={setDoc} onSave={doSave} />
          </div>
          {panel === "changes" && (
            <Stack gap={0} h="100%">
              <Text size="xs" c="dimmed" px="md" py={4}>
                Left: {conflict ? "the server now" : "as opened"} · right: yours
              </Text>
              <div style={{ flex: 1, minHeight: 0 }}>
                <DiffView a={conflict ? conflict.content : base.content} b={doc} language={opened.language} />
              </div>
            </Stack>
          )}
          {panel === "versions" && <Versions files={files} file={{ ...opened, sha256: base.sha256 }} doc={doc} onRestored={reload} />}
        </Suspense>
      </div>
      <Group px="md" py={4} gap="md" style={{ borderTop: "1px solid var(--mantine-color-default-border)" }}>
        <Text size="xs" c="dimmed">
          <IconHistory size={12} /> every save keeps the previous content as a version · {fmtSize(new Blob([doc]).size)}
        </Text>
      </Group>
    </Modal>
  );
}

/** Opens the file, then the editor; errors (binary, too large, permission) are shown instead of an editor. */
export default function FileEditor({ files, path, onClose }: { files: FilesApi; path: string; onClose: () => void }) {
  const file = useQuery({ queryKey: ["file", path], queryFn: () => files.read(path), gcTime: 0, retry: false });
  if (file.data) return <Editor files={files} opened={file.data} onClose={onClose} />;
  return (
    <Modal opened onClose={onClose} title={path.split("/").pop()}>
      {file.error ? (
        <Alert color="red" icon={<IconAlertTriangle size={18} />}>
          {file.error.message}
        </Alert>
      ) : (
        <Loading />
      )}
    </Modal>
  );
}
