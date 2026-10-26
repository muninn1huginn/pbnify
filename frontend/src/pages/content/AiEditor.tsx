/** AI Site Editor: one page changed as asked in words. Claude proposes validated operations; the proposal is shown with
 * what changed, the checks and a preview (desktop and mobile); Apply saves it as the page's next draft revision, which
 * is published like any edit. Nothing here publishes, and nothing is offered that the site's format cannot take. */
import { Alert, Badge, Button, Card, Drawer, Group, Loader, Modal, ScrollArea, SegmentedControl, Stack, Text, Textarea, Tooltip, UnstyledButton } from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconEye, IconGitCompare, IconInfoCircle, IconRefresh, IconSparkles, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Suspense, lazy, useState } from "react";

import { ago, Loading } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { aiEditorApi, type Doc, type EditChange, type EditRun, type EditStatus, type PageState } from "./api";
import { asText } from "./History";

const DiffView = lazy(() => import("../../files/editors").then((m) => ({ default: m.DiffView })));

const WORKING: EditStatus[] = ["queued", "planning"];
const OPEN: EditStatus[] = [...WORKING, "proposed", "clarify", "failed", "stale"];
const COLOR: Record<EditStatus, string> = {
  queued: "gray",
  planning: "blue",
  proposed: "violet",
  clarify: "yellow",
  failed: "red",
  applied: "teal",
  discarded: "gray",
  stale: "orange",
  cancelled: "gray",
};
const EXAMPLES = [
  "Rewrite the introduction in a professional tone, keep every fact",
  "Make the first section shorter, keep the heading",
  "Move the FAQ to the end of the page",
  "Write a meta description under 155 characters, do not change the address",
];
const LEVEL = {
  blocker: { color: "red", icon: <IconX size={14} /> },
  warning: { color: "orange", icon: <IconAlertTriangle size={14} /> },
  info: { color: "gray", icon: <IconInfoCircle size={14} /> },
} as const;

/** The words of a piece of HTML, read without running or loading anything (an inert document). */
const words = (html: string) => (html ? (new DOMParser().parseFromString(html, "text/html").body.textContent ?? "").trim() : "");
const newKey = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);

function Change({ c }: { c: EditChange }) {
  const before = c.kind === "field" ? c.before : words(c.before);
  const after = c.kind === "field" ? c.after : words(c.after);
  return (
    <Card withBorder padding="xs">
      <Group gap={6} mb={4}>
        <Badge size="xs" variant="light" color={c.status.includes("removed") ? "red" : c.status.includes("added") ? "teal" : "violet"}>
          {c.status.replace("+", " + ")}
        </Badge>
        <Text size="xs" c="dimmed">
          {c.kind === "field" ? c.id : `block ${c.id}`}
        </Text>
      </Group>
      {before && c.status !== "moved" && (
        <Text size="sm" c="dimmed" td={after ? "line-through" : undefined} lineClamp={4}>
          {before}
        </Text>
      )}
      {after && (c.status !== "moved" || !before) && (
        <Text size="sm" lineClamp={8}>
          {after}
        </Text>
      )}
      {c.status === "moved" && (
        <Text size="sm" lineClamp={2}>
          {after}
        </Text>
      )}
    </Card>
  );
}

function Proposal({ run, current, dirty, onPreview, onApply, applying }: {
  run: EditRun;
  current: Doc;
  dirty: boolean;
  onPreview: () => void;
  onApply: () => void;
  applying: boolean;
}) {
  const [compare, setCompare] = useState(false);
  const stale = run.current === false;
  const why = run.blockers.length ? "The checks found problems that keep it from being applied" : stale ? "The page changed after this proposal: regenerate it" : dirty ? "Save or undo your own changes first" : "";
  return (
    <Stack gap="xs">
      {run.summary && <Text size="sm">{run.summary}</Text>}
      {stale && (
        <Alert color="orange" variant="light" p="xs">
          The page was saved after this proposal was made: it cannot be applied. Regenerate it on the page as it is now.
        </Alert>
      )}
      {run.checks.length > 0 && (
        <Stack gap={4}>
          {run.checks.map((c, i) => (
            <Group key={i} gap={6} wrap="nowrap" align="flex-start">
              <Badge size="xs" color={LEVEL[c.level].color} variant="light" leftSection={LEVEL[c.level].icon} style={{ flexShrink: 0 }}>
                {c.level}
              </Badge>
              <Text size="xs">{c.message}</Text>
            </Group>
          ))}
        </Stack>
      )}
      <Text size="xs" c="dimmed">
        {run.changes.length} change(s): everything else on the page stays as it is.
      </Text>
      <Stack gap={6}>
        {run.changes.map((c) => (
          <Change key={`${c.kind}:${c.id}:${c.status}`} c={c} />
        ))}
      </Stack>
      <Group gap="xs">
        <Button size="xs" variant="light" leftSection={<IconEye size={14} />} onClick={onPreview}>
          Preview
        </Button>
        <Button size="xs" variant="subtle" leftSection={<IconGitCompare size={14} />} onClick={() => setCompare(true)}>
          Compare
        </Button>
        <Tooltip label={why} disabled={!why} multiline w={260}>
          <span>
            <Button size="xs" color="teal" leftSection={<IconCheck size={14} />} disabled={!!why} loading={applying} onClick={onApply}>
              Apply changes
            </Button>
          </span>
        </Tooltip>
      </Group>
      <Modal opened={compare} onClose={() => setCompare(false)} size="90%" title="The page now (left) and with the proposal (right)">
        <div style={{ height: "70vh", border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }}>
          <Suspense fallback={<Loading />}>{run.proposed && <DiffView a={asText(current)} b={asText(run.proposed)} language="html" />}</Suspense>
        </div>
      </Modal>
    </Stack>
  );
}

export default function AiEditor({ site, path, current, dirty, opened, onClose, onApplied }: {
  site: number;
  path: string;
  /** the page as saved, what a proposal is compared with */
  current: Doc;
  dirty: boolean;
  opened: boolean;
  onClose: () => void;
  onApplied: (page: PageState, run: EditRun) => void;
}) {
  const qc = useQueryClient();
  const info = useQuery({ queryKey: ["ai-editor", site, path], queryFn: () => aiEditorApi.info(site, path), enabled: opened });
  const [picked, setPicked] = useState<number | null>(null);
  const [prompt, setPrompt] = useState("");
  const [preview, setPreview] = useState<string | null>(null);
  const [device, setDevice] = useState("desktop");
  const shownId = picked ?? info.data?.runs.find((r) => OPEN.includes(r.status))?.id ?? null;
  const run = useQuery({
    queryKey: ["ai-editor-run", site, shownId],
    queryFn: () => aiEditorApi.run(site, shownId!),
    enabled: opened && shownId !== null,
    refetchInterval: (q) => (WORKING.includes(q.state.data?.status ?? "applied") ? 2000 : false),
  });
  const r = run.data;
  const refresh = (next?: EditRun) => {
    if (next) {
      setPicked(next.id);
      qc.setQueryData(["ai-editor-run", site, next.id], next);
    }
    qc.invalidateQueries({ queryKey: ["ai-editor", site, path] });
  };
  const start = useMutation({ mutationFn: () => aiEditorApi.start(site, path, prompt.trim(), newKey()), onSuccess: (x) => (refresh(x), setPrompt("")), onError: notifyError });
  const regenerate = useMutation({ mutationFn: (id: number) => aiEditorApi.regenerate(site, id, newKey()), onSuccess: (x) => refresh(x), onError: notifyError });
  const discard = useMutation({ mutationFn: (id: number) => aiEditorApi.discard(site, id), onSuccess: (x) => (refresh(x), notifyOk("Proposal discarded")), onError: notifyError });
  const cancel = useMutation({ mutationFn: (id: number) => aiEditorApi.cancel(site, id), onSuccess: (x) => refresh(x), onError: notifyError });
  const apply = useMutation({
    mutationFn: (id: number) => aiEditorApi.apply(site, id),
    onSuccess: (x) => (refresh(x.run), onApplied(x.page, x.run)),
    onError: (e) => (notifyError(e), run.refetch(), refresh()),
  });
  const openPreview = useMutation({
    mutationFn: (id: number) => aiEditorApi.preview(site, id),
    onSuccess: (x) => (x.url ? setPreview(`${x.url}${path.replace(/^\//, "")}`) : notifyOk("Nothing to preview")),
    onError: notifyError,
  });

  const caps = info.data?.capabilities;
  const estimate = info.data?.estimate;
  const busy = !!r && WORKING.includes(r.status);
  return (
    <Drawer opened={opened} onClose={onClose} position="right" size="xl" title={<Group gap={6}><IconSparkles size={18} /><Text fw={600}>AI Editor · {path}</Text></Group>}>
      {!info.data ? (
        <Loading />
      ) : !caps?.available ? (
        <Alert color="gray">{caps?.reason}</Alert>
      ) : (
        <Stack gap="sm">
          <Text size="xs" c="dimmed">
            Changes this page only: {Object.keys(caps.modes).join(", ")}.{" "}
            <Tooltip multiline w={340} label={Object.entries(caps.not_supported).map(([k, v]) => `${k}: ${v}`).join(" · ")}>
              <Text span size="xs" td="underline" style={{ cursor: "help" }}>
                Not here yet
              </Text>
            </Tooltip>
            . A proposal is never published by itself: Apply saves it as a draft, Publish in Content puts it live.
          </Text>
          {dirty && (
            <Alert color="yellow" variant="light" p="xs">
              Save or undo your own changes first: a proposal is made on the page as saved.
            </Alert>
          )}
          <Textarea
            placeholder="What should change on this page?"
            autosize
            minRows={3}
            maxRows={8}
            maxLength={2000}
            value={prompt}
            onChange={(e) => setPrompt(e.currentTarget.value)}
            onKeyDown={(e) => e.key === "Enter" && (e.ctrlKey || e.metaKey) && prompt.trim() && !dirty && start.mutate()}
          />
          <Group gap={6}>
            {EXAMPLES.map((x) => (
              <Badge key={x} variant="outline" color="gray" style={{ cursor: "pointer", textTransform: "none" }} onClick={() => setPrompt(x)}>
                {x}
              </Badge>
            ))}
          </Group>
          <Group justify="space-between">
            <Text size="xs" c="dimmed">
              {estimate?.too_large ? "This page is too large to edit with AI." : estimate ? `About $${estimate.usd} (at most $${estimate.usd_max})` : ""}
            </Text>
            <Button leftSection={<IconSparkles size={16} />} disabled={!prompt.trim() || dirty || busy || !!estimate?.too_large} loading={start.isPending} onClick={() => start.mutate()}>
              Propose
            </Button>
          </Group>

          {r && (
            <Card withBorder>
              <Stack gap="xs">
                <Group justify="space-between" wrap="nowrap">
                  <Group gap={6}>
                    <Badge color={COLOR[r.status]}>{r.status_label}</Badge>
                    <Text size="xs" c="dimmed">
                      #{r.id} · {r.created_by} · {ago(r.created_at)} · ${r.usd}
                    </Text>
                  </Group>
                  <Group gap={4}>
                    {busy && (
                      <Button size="compact-xs" variant="subtle" color="gray" loading={cancel.isPending} onClick={() => cancel.mutate(r.id)}>
                        Cancel
                      </Button>
                    )}
                    {!busy && r.status !== "applied" && (
                      <Button size="compact-xs" variant="subtle" leftSection={<IconRefresh size={12} />} disabled={dirty} loading={regenerate.isPending} onClick={() => regenerate.mutate(r.id)}>
                        Regenerate
                      </Button>
                    )}
                    {["proposed", "clarify", "failed", "stale"].includes(r.status) && (
                      <Button size="compact-xs" variant="subtle" color="red" loading={discard.isPending} onClick={() => discard.mutate(r.id)}>
                        Discard
                      </Button>
                    )}
                  </Group>
                </Group>
                <Text size="sm" fs="italic">
                  “{r.prompt}”
                </Text>
                {busy && (
                  <Group gap="xs">
                    <Loader size="xs" />
                    <Text size="sm" c="dimmed">
                      Claude is writing the plan…
                    </Text>
                  </Group>
                )}
                {r.status === "clarify" && (
                  <Alert color="yellow" variant="light" p="xs">
                    <Text size="sm">{r.clarification || r.error}</Text>
                    <Button size="compact-xs" variant="light" mt={6} onClick={() => setPrompt(`${r.prompt}\n`)}>
                      Make the request clearer
                    </Button>
                  </Alert>
                )}
                {r.status === "failed" && (
                  <Alert color="red" variant="light" p="xs">
                    {r.error}
                  </Alert>
                )}
                {r.status === "stale" && (
                  <Alert color="orange" variant="light" p="xs">
                    {r.error || "The page changed after this proposal was made"}: regenerate it on the page as it is now.
                  </Alert>
                )}
                {r.status === "proposed" && (
                  <Proposal run={r} current={current} dirty={dirty} applying={apply.isPending} onPreview={() => openPreview.mutate(r.id)} onApply={() => apply.mutate(r.id)} />
                )}
                {r.status === "applied" && (
                  <Alert color="teal" variant="light" p="xs">
                    Applied by {r.applied_by} as a draft revision of the page. Publish it in Content to put it on the site; History restores the earlier version.
                  </Alert>
                )}
              </Stack>
            </Card>
          )}

          {info.data.runs.length > 0 && (
            <>
              <Text size="xs" fw={600} c="dimmed" mt="xs">
                Earlier requests for this page
              </Text>
              <ScrollArea.Autosize mah={220}>
                <Stack gap={2}>
                  {info.data.runs.map((x) => (
                    <UnstyledButton key={x.id} onClick={() => setPicked(x.id)} p={4} style={{ borderRadius: 4, background: x.id === shownId ? "var(--mantine-color-default-hover)" : undefined }}>
                      <Group gap={6} wrap="nowrap">
                        <Badge size="xs" color={COLOR[x.status]} variant="light" style={{ flexShrink: 0 }}>
                          {x.status}
                        </Badge>
                        <Text size="xs" truncate style={{ flex: 1 }}>
                          {x.prompt}
                        </Text>
                        <Text size="xs" c="dimmed" style={{ flexShrink: 0 }}>
                          {ago(x.created_at)}
                        </Text>
                      </Group>
                    </UnstyledButton>
                  ))}
                </Stack>
              </ScrollArea.Autosize>
            </>
          )}
        </Stack>
      )}
      <Modal opened={!!preview} onClose={() => setPreview(null)} size="95%" title="Preview: the site with this proposal in the page (nothing saved)">
        <Stack gap="xs">
          <SegmentedControl size="xs" value={device} onChange={setDevice} data={[{ value: "desktop", label: "Desktop" }, { value: "mobile", label: "Mobile" }]} w={200} />
          {preview && (
            <div style={{ display: "flex", justifyContent: "center" }}>
              <iframe
                title="Proposal preview"
                src={preview}
                sandbox="allow-scripts allow-popups"
                style={{ width: device === "mobile" ? 390 : "100%", height: "75vh", border: "1px solid var(--mantine-color-default-border)", borderRadius: 6 }}
              />
            </div>
          )}
        </Stack>
      </Modal>
    </Drawer>
  );
}
