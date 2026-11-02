/** One placement: what it will change (before/after preview, the diff, the text and where it goes), the checks,
 * its revisions and live checks, and the next step for whoever is looking (operator, approver, admin). */
import {
  Alert,
  Anchor,
  Badge,
  Button,
  Code,
  Drawer,
  Group,
  Loader,
  Modal,
  ScrollArea,
  SegmentedControl,
  Select,
  Stack,
  Table,
  Tabs,
  Text,
  Textarea,
  TextInput,
  ThemeIcon,
  Title,
} from "@mantine/core";
import { IconAlertTriangle, IconCheck, IconExternalLink, IconX } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { api, post, type LpBlock, type LpCheck, type LpDiff, type LpNav, type PlacementDetail } from "../../api";
import { QueryState, fmtDate } from "../../components/common";
import { notifyOk } from "../../components/notify";
import { LpStatusBadge, TYPE_LABELS, WORKING, deleteQuestion, useInvalidate, useLpMeta, usePlacementBulk } from "./shared";

/** The body of a new page as the operator edits it: "## Heading" (### / ####), "- item" lines, paragraphs
 * separated by a blank line. */
export function blocksToText(blocks: LpBlock[]): string {
  return blocks
    .map((b) => (b.type === "heading" ? `${"#".repeat(b.level)} ${b.text}` : b.type === "list" ? b.items.map((i) => `- ${i}`).join("\n") : b.text))
    .join("\n\n");
}

export function textToBlocks(text: string): LpBlock[] {
  return text
    .split(/\n\s*\n/)
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part): LpBlock => {
      const heading = part.match(/^(#{2,4})\s+(.+)$/);
      if (heading) return { type: "heading", level: heading[1].length, text: heading[2].trim(), items: [] };
      const lines = part.split("\n");
      if (lines.every((l) => /^\s*[-*]\s+/.test(l))) return { type: "list", level: 0, text: "", items: lines.map((l) => l.replace(/^\s*[-*]\s+/, "").trim()) };
      return { type: "paragraph", level: 0, text: lines.join(" ").trim(), items: [] };
    });
}

function CheckList({ checks }: { checks: LpCheck[] }) {
  return (
    <Stack gap={4}>
      {checks.map((c, i) => (
        <Group key={`${c.code}-${i}`} gap="xs" wrap="nowrap" align="start">
          <ThemeIcon size="sm" variant="light" color={c.ok ? "teal" : c.severity === "warning" ? "yellow" : "red"}>
            {c.ok ? <IconCheck size={12} /> : c.severity === "warning" ? <IconAlertTriangle size={12} /> : <IconX size={12} />}
          </ThemeIcon>
          <Text size="sm">
            <Code>{c.code}</Code> {c.detail}
          </Text>
        </Group>
      ))}
    </Stack>
  );
}

function DiffView({ id }: { id: number }) {
  const diff = useQuery({ queryKey: ["lp-diff", id], queryFn: () => api<LpDiff>(`/link-placement/placements/${id}/diff/`) });
  if (!diff.data) return <QueryState query={diff} what="the changes" />;
  if (!diff.data.available) return <Text size="sm" c="dimmed">The preview is gone: rebuild it to see the changes.</Text>;
  return (
    <Stack>
      {diff.data.files.map((f) => (
        <div key={f.file}>
          <Text size="sm" fw={600} mb={4}>
            {f.file} {f.new && <Badge size="xs">new</Badge>}
          </Text>
          <ScrollArea.Autosize mah={420} type="auto">
            <pre style={{ margin: 0, fontSize: 12, lineHeight: 1.45 }}>
              {f.lines.map((line, i) => (
                <div
                  key={i}
                  style={{
                    whiteSpace: "pre-wrap",
                    wordBreak: "break-all",
                    background: line.startsWith("+") && !line.startsWith("+++") ? "var(--mantine-color-teal-light)" : line.startsWith("-") && !line.startsWith("---") ? "var(--mantine-color-red-light)" : undefined,
                    color: line.startsWith("@@") ? "var(--mantine-color-dimmed)" : undefined,
                  }}
                >
                  {line}
                </div>
              ))}
            </pre>
          </ScrollArea.Autosize>
          {f.truncated && (
            <Text size="xs" c="dimmed">
              … cut short
            </Text>
          )}
        </div>
      ))}
      {diff.data.more > 0 && (
        <Text size="sm" c="dimmed">
          and {diff.data.more} more file(s) with the same menu link
        </Text>
      )}
    </Stack>
  );
}

function Preview({ p }: { p: PlacementDetail }) {
  const [side, setSide] = useState<"after" | "before">("after");
  const live = p.live_url ? (
    <Anchor href={p.live_url} target="_blank" rel="noreferrer noopener" size="sm" fw={600}>
      Open on the site <IconExternalLink size={12} />
    </Anchor>
  ) : null;
  if (!p.preview.url) return live ?? <Text size="sm" c="dimmed">No preview yet.</Text>;
  const base = side === "after" ? p.preview.url : p.preview.before_url;
  const src = `${base}${p.preview.path.replace(/^\//, "")}`;
  return (
    <Stack gap="xs">
      <Group justify="space-between">
        <SegmentedControl size="xs" data={[{ value: "after", label: "With the placement" }, { value: "before", label: "Now (without it)" }]} value={side} onChange={(v) => setSide(v as "after" | "before")} />
        <Group gap="xs">
          {!p.preview.available && <Badge color="orange">older revision</Badge>}
          {live}
          <Anchor href={src} target="_blank" size="sm" c={live ? "dimmed" : undefined}>
            {live ? "Open preview" : "Open"} <IconExternalLink size={12} />
          </Anchor>
        </Group>
      </Group>
      <iframe title="Preview" src={src} sandbox="allow-scripts allow-popups" style={{ width: "100%", height: 560, border: "1px solid var(--mantine-color-default-border)", borderRadius: 6 }} />
      {p.preview.notes.map((n) => (
        <Text key={n} size="xs" c="orange">
          {n}
        </Text>
      ))}
    </Stack>
  );
}

function Editor({ p, onSaved }: { p: PlacementDetail; onSaved: () => void }) {
  const change = p.current!.change;
  const sections = p.current!.analysis.sections ?? [];
  const [text, setText] = useState(change.text ?? "");
  // a place: "section-2" (after the section) or "section-2:1" (after its first paragraph)
  const [section, setSection] = useState(change.section ? change.section.id + (change.section.after ? `:${change.section.after}` : "") : "end");
  const [title, setTitle] = useState(change.title ?? "");
  const [meta, setMeta] = useState(change.meta_description ?? "");
  const [navLabel, setNavLabel] = useState(change.nav_label ?? "");
  const [nav, setNav] = useState<LpNav>(change.nav ?? "footer");
  const [body, setBody] = useState(blocksToText(change.blocks ?? []));
  const [note, setNote] = useState("");
  const lpMeta = useLpMeta();
  const save = useMutation({
    mutationFn: () => {
      const fields =
        change.kind === "insert"
          ? { text, section: { id: section.split(":")[0], after: section.includes(":") ? Number(section.split(":")[1]) : undefined } }
          : { title, meta_description: meta, nav_label: navLabel, nav, blocks: textToBlocks(body) };
      return post(`/link-placement/placements/${p.id}/edit/`, { ...fields, note });
    },
    onSuccess: () => (notifyOk("Saved as a new revision: its preview is being built"), onSaved()),
  });
  const anchorCount = (change.kind === "insert" ? text : body).split(change.anchor).length - 1;
  return (
    <Stack>
      <Group gap="xs">
        <Text size="sm">
          Link: <b>{change.anchor}</b> → {change.url}
        </Text>
        {change.rel && <Badge variant="light">rel="{change.rel}"</Badge>}
        {change.label && (
          <Badge variant="light" color="grape">
            {change.label}
          </Badge>
        )}
      </Group>
      {change.kind === "insert" ? (
        <>
          <Select
            label="Where"
            searchable
            data={[
              ...sections.map((s) => {
                const name = s.heading || "Start of the text";
                const twice = sections.filter((x) => (x.heading || "Start of the text") === name).length > 1;
                return {
                  group: twice ? `${name} (${s.id})` : name,
                  items: [
                    ...(s.points ?? []).map((p) => ({ value: `${s.id}:${p.after}`, label: `After «${p.excerpt.slice(0, 70)}${p.excerpt.length > 70 ? "…" : ""}»` })),
                    { value: s.id, label: `At the end of «${name}» (${s.words} words)` },
                  ],
                };
              }),
              { group: "End", items: [{ value: "end", label: "End of the main text" }] },
            ]}
            value={section}
            onChange={(v) => setSection(v ?? "end")}
            allowDeselect={false}
          />
          <Textarea label="Text" description="Plain text, 2–4 sentences, with the anchor exactly once" autosize minRows={3} value={text} onChange={(e) => setText(e.currentTarget.value)} />
        </>
      ) : (
        <>
          <TextInput label="Title (H1)" value={title} onChange={(e) => setTitle(e.currentTarget.value)} />
          <Textarea label="Meta description" autosize value={meta} onChange={(e) => setMeta(e.currentTarget.value)} />
          <Group grow>
            <TextInput label="Menu label" value={navLabel} onChange={(e) => setNavLabel(e.currentTarget.value)} />
            <Select label="Menu" data={lpMeta.data?.navs ?? []} value={nav} onChange={(v) => setNav((v ?? "footer") as LpNav)} allowDeselect={false} />
          </Group>
          <Text size="xs" c="dimmed">
            Address: {change.path} · built from {change.template_file}
          </Text>
          <Textarea
            label="Text"
            description="## Heading (### and #### below it), - list items, paragraphs separated by a blank line; the anchor in one paragraph"
            autosize
            minRows={12}
            maxRows={30}
            value={body}
            onChange={(e) => setBody(e.currentTarget.value)}
            styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 13 } }}
          />
        </>
      )}
      <Text size="xs" c={anchorCount === 1 ? "dimmed" : "red"}>
        The anchor appears {anchorCount} time(s)
      </Text>
      <TextInput label="Note" placeholder="What you changed (optional)" value={note} onChange={(e) => setNote(e.currentTarget.value)} />
      <Group justify="end">
        <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!p.can.prepare}>
          Save as a new revision
        </Button>
      </Group>
    </Stack>
  );
}

function Steps({ job }: { job: NonNullable<PlacementDetail["job"]> }) {
  return (
    <Group gap={6}>
      {(job.steps ?? []).map((s) => (
        <Badge
          key={s.name}
          variant={s.status === "done" ? "light" : "outline"}
          color={s.status === "done" ? "teal" : s.status === "failed" ? "red" : s.status === "running" ? "blue" : s.status === "skipped" ? "gray" : "gray"}
          leftSection={s.status === "running" ? <Loader size={8} /> : undefined}
          title={s.error || undefined}
        >
          {s.name.replace(/_/g, " ")}
        </Badge>
      ))}
      <Anchor component={Link} to={`/jobs/${job.id}`} size="xs">
        job #{job.id} · {job.status}
      </Anchor>
    </Group>
  );
}

function Ask({ title, label, onSubmit, onClose, required, loading }: { title: string; label: string; onSubmit: (v: string) => void; onClose: () => void; required?: boolean; loading?: boolean }) {
  const [value, setValue] = useState("");
  return (
    <Modal opened onClose={onClose} title={title}>
      <Stack>
        <Textarea label={label} autosize minRows={3} value={value} onChange={(e) => setValue(e.currentTarget.value)} data-autofocus />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => onSubmit(value)} disabled={required && !value.trim()} loading={loading}>
            {title}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export default function PlacementDrawer({ id, onClose }: { id: number | null; onClose: () => void }) {
  const invalidate = useInvalidate();
  const meta = useLpMeta();
  const [asking, setAsking] = useState<"regenerate" | "send-back" | null>(null);
  const detail = useQuery({
    queryKey: ["lp-placement", id],
    queryFn: () => api<PlacementDetail>(`/link-placement/placements/${id}/`),
    enabled: id !== null,
    refetchInterval: (q) => {
      const d = q.state.data;
      return d && (WORKING.includes(d.status) || ["pending", "running", "waiting"].includes(d.job?.status ?? "")) ? 2500 : false;
    },
  });
  const act = useMutation({
    mutationFn: ({ action, body }: { action: string; body?: unknown }) => post<PlacementDetail>(`/link-placement/placements/${id}/${action}/`, body ?? {}),
    onSuccess: (_d, v) => {
      notifyOk(DONE[v.action] ?? "Done");
      setAsking(null);
      invalidate();
    },
  });
  const remove = usePlacementBulk((r) => r.done.includes(id ?? -1) && onClose());
  const p = detail.data;
  const run = (action: string, body?: unknown) => act.mutate({ action, body });
  const busy = act.isPending;
  let content: ReactNode = <QueryState query={detail} what="the placement" />;
  if (p) {
    const working = WORKING.includes(p.status);
    const where = p.placement_type === "existing_page" ? p.source_page_url : p.placement_type === "new_page" ? p.new_page_topic : "home page";
    content = (
      <Stack>
        <div>
          <Group gap="xs">
            <LpStatusBadge status={p.status} label={meta.data?.statuses.find((s) => s.value === p.status)?.label} />
            {p.in_site && (
              <Badge variant="dot" color="teal">
                in the site (r{p.published_revision_number})
              </Badge>
            )}
            {p.submitted_at && p.status === "ready_for_review" && <Badge color="orange">sent for approval</Badge>}
            <Text size="sm" c="dimmed">
              {TYPE_LABELS[p.placement_type]}: {where} · plan {p.plan_name} · ${Number(p.cost_usd).toFixed(4)}
            </Text>
          </Group>
          <Text size="sm" mt={4}>
            {p.donor_domain} → <Anchor href={p.target_url} target="_blank" rel="noreferrer noopener" size="sm">{p.acceptor_name}</Anchor> «{p.anchor_text}»
          </Text>
          <Group gap={6} mt={4}>
            <Code>{p.link.page || "—"}</Code>
            {p.link.rel && <Code>rel="{p.link.rel}"</Code>}
            {p.link.label && <Code>label “{p.link.label}”</Code>}
            {p.duplicate_confirmed_at && (
              <Badge variant="light" color="orange">
                duplicate confirmed {fmtDate(p.duplicate_confirmed_at)}
              </Badge>
            )}
          </Group>
        </div>
        {p.job && (working || p.job.status !== "succeeded") && <Steps job={p.job} />}
        {p.error && (
          <Alert color={p.status === "failed" ? "red" : "orange"} variant="light">
            {p.error}
          </Alert>
        )}
        {p.status === "failed" && (p.suggestion.alternative_page || p.suggestion.new_page_topic) && (
          <Alert color="blue" variant="light" title="Claude suggests">
            <Stack gap="xs">
              {p.suggestion.reason && <Text size="sm">{p.suggestion.reason}</Text>}
              <Group>
                {p.suggestion.alternative_page && (
                  <Button size="xs" variant="light" onClick={() => run("use-suggestion", { use: "page" })} loading={busy}>
                    Place on {p.suggestion.alternative_page}
                  </Button>
                )}
                {p.suggestion.new_page_topic && (
                  <Button size="xs" variant="light" onClick={() => run("use-suggestion", { use: "new_page" })} loading={busy}>
                    New page: {p.suggestion.new_page_topic}
                  </Button>
                )}
              </Group>
            </Stack>
          </Alert>
        )}
        <Group gap="xs">
          {p.can.prepare && (
            <Button size="xs" variant={p.current ? "light" : "filled"} onClick={() => (p.current ? setAsking("regenerate") : run("prepare"))} loading={busy}>
              {p.current ? "Regenerate…" : "Prepare"}
            </Button>
          )}
          {p.current && !p.preview.available && p.can.prepare && (
            <Button size="xs" variant="light" onClick={() => run("rebuild-preview")} loading={busy}>
              Rebuild preview
            </Button>
          )}
          {p.can.submit && (
            <Button size="xs" onClick={() => run("submit")} loading={busy}>
              Send for approval
            </Button>
          )}
          {p.can.approve && (
            <>
              <Button size="xs" color="teal" onClick={() => run("approve", { content_hash: p.current?.content_hash })} loading={busy} disabled={!p.current || !p.preview.available}>
                Approve r{p.current?.number}
              </Button>
              <Button size="xs" variant="light" color="orange" onClick={() => setAsking("send-back")}>
                Send back…
              </Button>
            </>
          )}
          {p.can.deploy && (
            <Button size="xs" color="violet" onClick={() => confirm(`Deploy r${p.approved_revision_number} to ${p.donor_domain}?`) && run("deploy")} loading={busy}>
              Deploy
            </Button>
          )}
          {p.can.verify && (
            <Button size="xs" variant="light" onClick={() => run("verify")} loading={busy}>
              Check live
            </Button>
          )}
          {p.can.rollback && (
            <Button size="xs" variant="light" color="red" onClick={() => confirm("Switch the site back to the release before this deploy?") && run("rollback")} loading={busy}>
              Roll back
            </Button>
          )}
          {p.can.unpublish && (
            <Button size="xs" variant="subtle" color="red" onClick={() => confirm(`Take the placement out of ${p.donor_domain}? The site is rebuilt and redeployed without it.`) && run("unpublish")} loading={busy}>
              Take out of the site
            </Button>
          )}
          {p.can.delete && (
            <Button size="xs" variant="subtle" color="red" onClick={() => confirm(deleteQuestion([p])) && remove.mutate({ action: "delete", ids: [p.id] })} loading={remove.isPending}>
              Delete
            </Button>
          )}
        </Group>
        {asking === "regenerate" && <Ask title="Regenerate" label="What to do differently (optional, Claude reads it)" onClose={() => setAsking(null)} onSubmit={(notes) => run("prepare", { notes })} loading={busy} />}
        {asking === "send-back" && <Ask title="Send back" label="What to change" required onClose={() => setAsking(null)} onSubmit={(notes) => run("send-back", { notes })} loading={busy} />}
        {p.current ? (
          <Tabs defaultValue="preview" keepMounted={false}>
            <Tabs.List>
              <Tabs.Tab value="preview">Preview</Tabs.Tab>
              <Tabs.Tab value="diff">Changes</Tabs.Tab>
              <Tabs.Tab value="text">Text</Tabs.Tab>
              <Tabs.Tab value="checks">
                Checks {p.current.checks.some((c) => !c.ok) && <Badge size="xs" color={p.current.checks.some((c) => !c.ok && c.severity === "blocker") ? "red" : "yellow"}>!</Badge>}
              </Tabs.Tab>
              <Tabs.Tab value="history">History</Tabs.Tab>
            </Tabs.List>
            <Tabs.Panel value="preview" pt="sm">
              <Preview p={p} />
            </Tabs.Panel>
            <Tabs.Panel value="diff" pt="sm">
              <DiffView id={p.id} />
            </Tabs.Panel>
            <Tabs.Panel value="text" pt="sm">
              <Stack>
                {p.current.analysis.reason && (
                  <Text size="sm" c="dimmed">
                    Claude: {p.current.analysis.reason}
                    {p.current.analysis.relevance !== undefined && ` (relevance ${p.current.analysis.relevance})`}
                  </Text>
                )}
                <Editor key={p.current.id} p={p} onSaved={invalidate} />
              </Stack>
            </Tabs.Panel>
            <Tabs.Panel value="checks" pt="sm">
              <CheckList checks={p.current.checks} />
            </Tabs.Panel>
            <Tabs.Panel value="history" pt="sm">
              <Stack>
                <Title order={6}>Revisions</Title>
                <Table verticalSpacing={4}>
                  <Table.Tbody>
                    {p.revisions.map((r) => (
                      <Table.Tr key={r.id}>
                        <Table.Td>r{r.number}</Table.Td>
                        <Table.Td>{r.author_kind === "ai" ? "Claude" : r.author}</Table.Td>
                        <Table.Td>{r.note}</Table.Td>
                        <Table.Td>
                          {r.number === p.published_revision_number && <Badge size="xs" color="teal">in the site</Badge>}{" "}
                          {r.number === p.approved_revision_number && <Badge size="xs" color="cyan">approved</Badge>}
                        </Table.Td>
                        <Table.Td>{fmtDate(r.created_at)}</Table.Td>
                        <Table.Td>
                          {r.number !== p.current?.number && p.can.prepare && (
                            <Button size="compact-xs" variant="subtle" onClick={() => run("restore", { revision: r.number })} loading={busy}>
                              Restore
                            </Button>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
                <Title order={6}>Live checks</Title>
                {p.verifications.length === 0 && (
                  <Text size="sm" c="dimmed">
                    Not deployed yet.
                  </Text>
                )}
                {p.verifications.map((v) => (
                  <div key={v.id}>
                    <Group gap="xs">
                      <Badge color={v.ok ? "teal" : "red"}>{v.ok ? "ok" : "failed"}</Badge>
                      <Text size="sm">
                        {v.url} · HTTP {v.http_status ?? "—"} · release {v.release} · {fmtDate(v.checked_at)}
                      </Text>
                    </Group>
                    {!v.ok && <CheckList checks={v.checks.filter((c) => !c.ok)} />}
                  </div>
                ))}
              </Stack>
            </Tabs.Panel>
          </Tabs>
        ) : (
          !working && <Text size="sm" c="dimmed">Not prepared yet: Prepare asks Claude for the text and builds a preview.</Text>
        )}
      </Stack>
    );
  }
  return (
    <Drawer opened={id !== null} onClose={onClose} position="right" size="xl" title={p ? `Placement #${p.id}` : "Placement"}>
      {content}
    </Drawer>
  );
}

const DONE: Record<string, string> = {
  prepare: "Queued: Claude is writing it",
  "rebuild-preview": "The preview is being built",
  submit: "Sent for approval",
  "send-back": "Sent back to the operator",
  approve: "Approved: an admin can deploy it",
  deploy: "Deploying: the site is rebuilt with it and checked live",
  rollback: "Rolled back",
  unpublish: "Taken out: the site is being redeployed without it",
  verify: "Checking the live page",
  "use-suggestion": "Changed as suggested and queued",
  restore: "Brought back as a new revision: review and approve it",
};
