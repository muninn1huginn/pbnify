/** The proposals of a site: approved, rejected, edited, previewed, applied, taken out of their pages or deleted. */
import { ActionIcon, Alert, Badge, Button, Checkbox, Code, Group, Modal, SegmentedControl, Stack, Switch, Table, Text, TextInput, Tooltip } from "@mantine/core";
import { IconTrash } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, patch, post, qs } from "../../api";
import BulkBar from "../../components/BulkBar";
import { Pager } from "../../components/common";
import { notifyBulk, notifyError, notifyOk } from "../../components/notify";
import { STATUS_COLOR, key, useRun, type Suggestion } from "./shared";

/** The words of the sentence with the anchor marked: text only, never the page's markup. */
export function InContext({ context, anchor }: { context: string; anchor: string }) {
  const at = context.toLowerCase().indexOf(anchor.toLowerCase());
  if (at < 0) return <Text size="xs">{context}</Text>;
  return (
    <Text size="xs">
      {context.slice(0, at)}
      <Text span fw={700} td="underline" c="blue">
        {context.slice(at, at + anchor.length)}
      </Text>
      {context.slice(at + anchor.length)}
    </Text>
  );
}

function EditModal({ s, onClose }: { s: Suggestion; onClose: () => void }) {
  const qc = useQueryClient();
  const [anchor, setAnchor] = useState(s.anchor);
  const [target, setTarget] = useState(s.target);
  const save = useMutation({
    mutationFn: () => patch<Suggestion>(`/interlinking/suggestions/${s.id}/`, { ...(anchor !== s.anchor ? { anchor } : {}), ...(target !== s.target ? { target } : {}) }),
    onSuccess: () => (notifyOk("Proposal changed"), qc.invalidateQueries({ queryKey: ["interlinking"] }), onClose()),
    onError: notifyError,
  });
  return (
    <Modal opened onClose={onClose} title="Edit the proposal" size="lg">
      <Stack>
        <TextInput label="Target page" description="Another page of the last scan: its score and anchor are found again" value={target} onChange={(e) => setTarget(e.currentTarget.value)} />
        <TextInput label="Anchor" description={`Words ${s.source} already has, in a place that may take a link`} value={anchor} onChange={(e) => setAnchor(e.currentTarget.value)} />
        <Group justify="flex-end">
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={anchor === s.anchor && target === s.target}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function PreviewModal({ s, onClose }: { s: Suggestion; onClose: () => void }) {
  const { data, error, isLoading } = useQuery({ queryKey: ["interlinking", "preview", s.id], queryFn: () => api<{ before?: string; after?: string; already?: boolean }>(`/interlinking/suggestions/${s.id}/preview/`) });
  // the whole page is a build for an AI site: made only when asked for
  const page = useMutation({
    mutationFn: () => api<{ url: string | null }>(`/interlinking/suggestions/${s.id}/page-preview/`),
    onSuccess: (r) => (r.url ? window.open(r.url, "_blank", "noopener") : notifyError(new Error("The site has no preview yet"))),
    onError: notifyError,
  });
  return (
    <Modal opened onClose={onClose} title={`${s.source} → ${s.target}`} size="xl">
      {isLoading && <Text size="sm">Reading the page…</Text>}
      {error && <Alert color="red">{(error as Error).message}</Alert>}
      {data?.already && <Alert>The page links to the target already.</Alert>}
      {data?.before !== undefined && (
        <Stack>
          <Text size="sm" fw={600}>
            Before
          </Text>
          <Code block>{data.before}</Code>
          <Text size="sm" fw={600}>
            After (only the link is added)
          </Text>
          <Code block>{data.after}</Code>
          <Group>
            <Button variant="light" loading={page.isPending} onClick={() => page.mutate()}>
              Open the whole page with the link
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

type Action = "approve" | "reject" | "reopen" | "take_out" | "delete";
type BulkAnswer = { changed: number; asked: number; deleted?: number; runs?: number[]; skipped?: { id: number; reason: string }[] };
type SuggestionPage = { count: number; results: Suggestion[] };
const DONE: Record<Action, string> = { approve: "Approved", reject: "Rejected", reopen: "Proposed again", take_out: "Being taken out", delete: "Deleted" };

export default function SuggestionsPanel({ siteId }: { siteId: number }) {
  const qc = useQueryClient();
  const [status, setStatus] = useState<string>("proposed");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [chosen, setChosen] = useState<number[]>([]);
  const [editing, setEditing] = useState<Suggestion | null>(null);
  const [previewing, setPreviewing] = useState<Suggestion | null>(null);
  const [dry, setDry] = useState(false);
  const params = { site: siteId, status: status === "all" ? undefined : status, q: q || undefined, page };
  const { data } = useQuery({ queryKey: key(siteId, "suggestions", params), queryFn: () => api<SuggestionPage>(`/interlinking/suggestions/${qs(params)}`), placeholderData: keepPreviousData, refetchInterval: 10_000 });
  const listKey = key(siteId, "suggestions", params);
  const decide = useMutation({
    mutationFn: ({ ids, action }: { ids: number[]; action: Action }) => post<BulkAnswer>("/interlinking/suggestions/bulk/", { ids, action }),
    // a delete takes the rows off the list at once; those it could not delete come back with the refresh
    onMutate: async ({ ids, action }) => {
      if (action !== "delete") return { before: undefined };
      await qc.cancelQueries({ queryKey: listKey });
      const before = qc.getQueryData<SuggestionPage>(listKey);
      qc.setQueryData<SuggestionPage>(listKey, (d) => d && { count: d.count - d.results.filter((r) => ids.includes(r.id)).length, results: d.results.filter((r) => !ids.includes(r.id)) });
      return { before };
    },
    onSuccess: (r, { action }) => {
      const out = r.runs?.length ? " (the links come out of their pages in a run: see History)" : "";
      notifyBulk(`${DONE[action]}${out}`, r.changed, r.skipped ?? []);
      setChosen((c) => c.filter((id) => r.skipped?.some((x) => x.id === id)));
    },
    onError: (e, _v, ctx) => (notifyError(e), ctx?.before && qc.setQueryData(listKey, ctx.before)),
    onSettled: () => qc.invalidateQueries({ queryKey: ["interlinking", siteId] }),
  });
  const run = useRun(siteId);
  const rows = data?.results ?? [];
  const picked = rows.filter((r) => chosen.includes(r.id)); // only what is on the list now
  const all = rows.length > 0 && picked.length === rows.length;
  const ids = (test: (s: Suggestion) => boolean) => picked.filter(test).map((s) => s.id);
  const approved = ids((s) => s.status === "approved");
  const remove = (list: Suggestion[]) => {
    const applied = list.filter((s) => s.status === "applied").length;
    const what = list.length === 1 ? "this proposal" : `${list.length} proposals`;
    const out = applied ? ` ${applied} applied: taken out of their pages first (a run).` : "";
    if (confirm(`Delete ${what}?${out} A later run may propose a deleted one again: reject it to keep it from coming back.`)) decide.mutate({ ids: list.map((s) => s.id), action: "delete" });
  };
  const bulkButton = (action: Action, label: string, list: number[], color?: string) => (
    <Button size="xs" variant="light" color={color} disabled={!list.length} loading={decide.isPending && decide.variables?.action === action} onClick={() => decide.mutate({ ids: list, action })}>
      {label} {list.length ? `(${list.length})` : ""}
    </Button>
  );
  return (
    <Stack>
      <Group justify="space-between">
        <Group>
          <SegmentedControl value={status} onChange={(v) => (setStatus(v), setPage(1), setChosen([]))} data={["proposed", "approved", "applied", "rejected", "failed", "rolled_back", "all"].map((v) => ({ value: v, label: v.replace("_", " ") }))} />
          <TextInput placeholder="A page or an anchor" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} />
        </Group>
        <Group gap="xs">
          <Switch size="xs" label="Dry run" checked={dry} onChange={(e) => setDry(e.currentTarget.checked)} />
          <Button loading={run.isPending} onClick={() => run.mutate({ kind: "apply", dry_run: dry, ids: approved.length ? approved : undefined })}>
            Apply approved {approved.length ? `(${approved.length} selected)` : ""}
          </Button>
        </Group>
      </Group>
      <BulkBar count={picked.length} onClear={() => setChosen([])}>
        {bulkButton("approve", "Approve", ids((s) => ["proposed", "rejected", "failed"].includes(s.status)))}
        {bulkButton("reject", "Reject", ids((s) => ["proposed", "approved", "failed"].includes(s.status)), "gray")}
        {bulkButton("reopen", "Propose again", ids((s) => ["rejected", "failed", "rolled_back"].includes(s.status)), "gray")}
        {bulkButton("take_out", "Take out of the pages", ids((s) => s.status === "applied"), "orange")}
        <Button size="xs" variant="light" color="red" leftSection={<IconTrash size={14} />} loading={decide.isPending && decide.variables?.action === "delete"} onClick={() => remove(picked)}>
          Delete ({picked.length})
        </Button>
      </BulkBar>
      <Text size="xs" c="dimmed">
        Applying puts each link into its page as a Content revision: a draft until it is published (from Content, or by the run when the site's settings say so).
      </Text>
      <Table.ScrollContainer minWidth={900}>
        <Table striped verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>
                <Checkbox aria-label="Select all" checked={all} indeterminate={!all && picked.length > 0} onChange={() => setChosen(all ? [] : rows.map((r) => r.id))} />
              </Table.Th>
              <Table.Th>From → to</Table.Th>
              <Table.Th>Anchor in its sentence</Table.Th>
              <Table.Th>Score</Table.Th>
              <Table.Th>Why</Table.Th>
              <Table.Th>Status</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {rows.map((s) => (
              <Table.Tr key={s.id}>
                <Table.Td>
                  <Checkbox checked={chosen.includes(s.id)} onChange={() => setChosen((c) => (c.includes(s.id) ? c.filter((x) => x !== s.id) : [...c, s.id]))} />
                </Table.Td>
                <Table.Td>
                  <Text size="sm">{s.source}</Text>
                  <Text size="sm" c="blue">
                    → {s.target}
                  </Text>
                </Table.Td>
                <Table.Td maw={420}>
                  <Group gap={4} mb={2}>
                    <Badge size="xs" variant="outline">
                      {s.anchor_type}
                    </Badge>
                    <Text size="sm" fw={600}>
                      {s.anchor}
                    </Text>
                  </Group>
                  <InContext context={s.context} anchor={s.anchor} />
                </Table.Td>
                <Table.Td>
                  <Tooltip label={Object.entries(s.signals).map(([k, v]) => `${k}: ${v.toFixed(3)}`).join("\n")} multiline style={{ whiteSpace: "pre-line" }}>
                    <Badge variant="light">{s.score.toFixed(2)}</Badge>
                  </Tooltip>
                </Table.Td>
                <Table.Td maw={260}>
                  <Text size="xs">{s.reasons.join("; ")}</Text>
                  {s.warnings.map((w) => (
                    <Text key={w} size="xs" c="orange">
                      ! {w}
                    </Text>
                  ))}
                  {s.error && (
                    <Text size="xs" c="red">
                      {s.error}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Badge color={STATUS_COLOR[s.status]} variant="light">
                    {s.status.replace("_", " ")}
                  </Badge>
                  {s.live && (
                    <Badge ml={4} color="teal" variant="dot">
                      live
                    </Badge>
                  )}
                </Table.Td>
                <Table.Td>
                  <Group gap={4} wrap="nowrap">
                    {["proposed", "approved", "failed"].includes(s.status) && (
                      <>
                        <Button size="compact-xs" variant="subtle" onClick={() => setPreviewing(s)}>
                          Preview
                        </Button>
                        <Button size="compact-xs" variant="subtle" onClick={() => setEditing(s)}>
                          Edit
                        </Button>
                      </>
                    )}
                    {s.status !== "approved" && s.status !== "applied" && (
                      <Button size="compact-xs" variant="subtle" onClick={() => decide.mutate({ ids: [s.id], action: "approve" })}>
                        Approve
                      </Button>
                    )}
                    {["proposed", "approved", "failed"].includes(s.status) && (
                      <Button size="compact-xs" variant="subtle" color="gray" onClick={() => decide.mutate({ ids: [s.id], action: "reject" })}>
                        Reject
                      </Button>
                    )}
                    {s.status === "applied" && (
                      <Button size="compact-xs" variant="subtle" color="orange" onClick={() => confirm(`Take the link to ${s.target} out of ${s.source}? (a run)`) && decide.mutate({ ids: [s.id], action: "take_out" })}>
                        Take out
                      </Button>
                    )}
                    <Tooltip label={s.status === "applied" ? "Delete: the link is taken out of the page first" : "Delete"}>
                      <ActionIcon size="sm" variant="subtle" color="red" onClick={() => remove([s])} aria-label="Delete">
                        <IconTrash size={14} />
                      </ActionIcon>
                    </Tooltip>
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {data && data.count === 0 && <Text c="dimmed">Nothing here. Suggest links to find some.</Text>}
      {data && <Pager count={data.count} page={page} onChange={setPage} size={100} />}
      {editing && <EditModal s={editing} onClose={() => setEditing(null)} />}
      {previewing && <PreviewModal s={previewing} onClose={() => setPreviewing(null)} />}
    </Stack>
  );
}
