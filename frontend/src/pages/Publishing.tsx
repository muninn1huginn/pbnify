/**
 * Publishing: new articles on live sites, on a schedule. Each site's plan (how often, how long, how topics are
 * found, how the posts are linked) and its posts: written ahead by Claude, made from the site's own page,
 * published on their date by a redeploy and looked for on the live site.
 */
import { Alert, Anchor, Badge, Button, Card, Drawer, Group, List, Modal, NumberInput, SegmentedControl, Select, Stack, Switch, Table, TagsInput, Text, TextInput, Textarea, Title, Tooltip } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconSearch } from "@tabler/icons-react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, patch, post, put, qs } from "../api";
import { Loading, Pager, fmtDate } from "../components/common";
import { notifyError, notifyOk } from "../components/notify";
import { useCurrentProject } from "../components/project";

type Status = "planned" | "writing" | "review" | "scheduled" | "publishing" | "published" | "failed" | "skipped";
type Block = { type: "heading" | "paragraph" | "list"; level: number; text: string; items: string[] };
type Post = {
  id: number;
  status: Status;
  publish_at: string;
  keyword: string;
  title: string;
  path: string;
  url: string;
  words: number;
  cost_usd: string;
  error: string;
  published_at: string | null;
  live_at: string | null;
  approved_at: string | null;
  approved: boolean;
  meta_description?: string;
  summary?: string;
  blocks?: Block[];
  links?: { path: string; anchor: string }[];
  model?: string;
};
type Plan = {
  enabled: boolean;
  posts_per_month: number;
  words: number;
  review: boolean;
  research: "none" | "serp" | "volumes";
  seeds: string[];
  country: string;
  model: string;
  monthly_budget_usd: string;
  hub_title: string;
  latest_heading: string;
  home_latest: number;
  home_style: "list" | "paragraphs" | "single";
  home_heading: boolean;
  home_hub_link: boolean;
  nav: "footer" | "header" | "none";
  hub_path?: string;
  ideas_left?: number;
  stalled?: string;
  risk?: string;
  spent_usd?: string;
};
type Row = {
  site: number;
  domain: string;
  kind: string;
  plan: Pick<Plan, "enabled" | "posts_per_month" | "review" | "research"> | null;
  published: number;
  this_month: number;
  waiting: number;
  failing: number;
  spent_usd: string;
  risk: string;
  next: Post | null;
};
type List = { counts: Record<string, number>; count: number; can_edit: boolean; results: Row[] };
type Detail = { site: number; domain: string; base_url: string; plan: Plan | null; posts: Post[] };

const STATUS: Record<Status, { label: string; color: string }> = {
  planned: { label: "Planned", color: "gray" },
  writing: { label: "Being written", color: "blue" },
  review: { label: "Waiting for review", color: "orange" },
  scheduled: { label: "Scheduled", color: "indigo" },
  publishing: { label: "Publishing", color: "cyan" },
  published: { label: "Published", color: "teal" },
  failed: { label: "Failed", color: "red" },
  skipped: { label: "Skipped", color: "gray" },
};
const RESEARCH = [
  { value: "serp", label: "Google's suggestions (≈ $0.002 a search)" },
  { value: "volumes", label: "Suggestions and search volumes" },
  { value: "none", label: "Claude only (no DataForSEO)" },
];
const HOME = [
  { value: "list", label: "A list of links" },
  { value: "paragraphs", label: "A paragraph for each" },
  { value: "single", label: "The newest in a paragraph" },
];
const NAV = [
  { value: "footer", label: "In the footer" },
  { value: "header", label: "In the header" },
  { value: "none", label: "Not in a menu" },
];
const DEFAULT_PLAN: Plan = { enabled: false, posts_per_month: 4, words: 900, review: false, research: "serp", seeds: [], country: "", model: "", monthly_budget_usd: "5", hub_title: "", latest_heading: "", home_latest: 4, home_style: "list", home_heading: true, home_hub_link: true, nav: "footer" };

function StatusBadge({ post }: { post: Post }) {
  const st = STATUS[post.status];
  const failing = post.error && !["published", "publishing"].includes(post.status) && !post.error.startsWith("Waiting");
  const badge = (
    <Badge variant="light" color={failing ? "red" : st.color}>
      {st.label}
    </Badge>
  );
  return post.error ? <Tooltip label={post.error} multiline maw={380}>{badge}</Tooltip> : badge;
}

function money(v: string | number) {
  return `$${Number(v).toFixed(2)}`;
}

function PlanForm({ site, plan, editable }: { site: number; plan: Plan; editable: boolean }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<Plan>(plan);
  const set = <K extends keyof Plan>(k: K, v: Plan[K]) => setForm({ ...form, [k]: v });
  const save = useMutation({
    mutationFn: () => {
      const { hub_path: _h, ideas_left: _i, stalled: _s, risk: _r, spent_usd: _u, ...body } = form;
      return put<Plan>(`/publishing/sites/${site}/plan/`, body);
    },
    onSuccess: () => (notifyOk("Plan saved"), qc.invalidateQueries({ queryKey: ["publishing"] })),
    onError: notifyError,
  });
  return (
    <Stack gap="sm">
      {plan.stalled && (
        <Alert color="red" variant="light" title="Publishing stopped">
          {plan.stalled} Fix the cause (the plan, the site, the prompt) and save the plan to start again.
        </Alert>
      )}
      {!plan.stalled && plan.risk && (
        <Alert color="orange" variant="light">
          {plan.risk}
        </Alert>
      )}
      <Switch label="Publish new articles on this site" checked={form.enabled} disabled={!editable} onChange={(e) => set("enabled", e.currentTarget.checked)} />
      <Group grow align="flex-start">
        <NumberInput label="Articles a month" description="Dates vary around the mean" min={1} max={30} allowDecimal={false} value={form.posts_per_month} disabled={!editable} onChange={(v) => set("posts_per_month", Number(v) || 1)} />
        <NumberInput label="Words an article" min={300} max={3000} step={100} allowDecimal={false} value={form.words} disabled={!editable} onChange={(v) => set("words", Number(v) || 900)} />
        <NumberInput label="Budget a month" description="Claude and DataForSEO" prefix="$" min={0} max={1000} decimalScale={2} value={Number(form.monthly_budget_usd)} disabled={!editable} onChange={(v) => set("monthly_budget_usd", String(v || 0))} />
      </Group>
      <Switch label="Hold each article for an admin's approval" checked={form.review} disabled={!editable} onChange={(e) => set("review", e.currentTarget.checked)} />
      <Group grow align="flex-start">
        <Select label="Topics from" data={RESEARCH} value={form.research} disabled={!editable} allowDeselect={false} onChange={(v) => v && set("research", v as Plan["research"])} />
        <TextInput label="Country" description="For Google's results; empty: the site's" maxLength={2} value={form.country} disabled={!editable} onChange={(e) => set("country", e.currentTarget.value.toUpperCase())} />
      </Group>
      <TagsInput label="Topics to explore" description="Empty: the site's own topic. Each research explores the next one." value={form.seeds} disabled={!editable} onChange={(v) => set("seeds", v)} />
      <Group grow align="flex-start">
        <TextInput label="Articles section" description={plan.hub_path ? `At ${plan.hub_path}` : "Address chosen on the first publish"} placeholder="Named by Claude" value={form.hub_title} disabled={!editable} onChange={(e) => set("hub_title", e.currentTarget.value)} />
        <TextInput label="Heading of the newest" placeholder="Named by Claude" value={form.latest_heading} disabled={!editable} onChange={(e) => set("latest_heading", e.currentTarget.value)} />
      </Group>
      <Text size="xs" c="dimmed">
        How the posts are linked is chosen for each site when its plan is made, so no two sites look alike: change it here if needed.
      </Text>
      <Group grow align="flex-start">
        <Select label="Section in the menu" data={NAV} value={form.nav} disabled={!editable} allowDeselect={false} onChange={(v) => v && set("nav", v as Plan["nav"])} />
        <Select label="Home page shows the newest" data={HOME} value={form.home_style} disabled={!editable} allowDeselect={false} onChange={(v) => v && set("home_style", v as Plan["home_style"])} />
        <NumberInput label="How many" description="0: none on the home page" min={0} max={10} allowDecimal={false} value={form.home_latest} disabled={!editable} onChange={(v) => set("home_latest", Number(v) || 0)} />
      </Group>
      <Group>
        <Switch label="With a heading" checked={form.home_heading} disabled={!editable} onChange={(e) => set("home_heading", e.currentTarget.checked)} />
        <Switch label="With a link to the section" description={form.nav === "none" ? "Always, without a menu link" : undefined} checked={form.home_hub_link || form.nav === "none"} disabled={!editable || form.nav === "none"} onChange={(e) => set("home_hub_link", e.currentTarget.checked)} />
      </Group>
      <TextInput label="Claude model" placeholder="The account's" value={form.model} disabled={!editable} onChange={(e) => set("model", e.currentTarget.value)} />
      {editable && (
        <Group justify="space-between">
          <Text size="xs" c="dimmed">
            {plan.ideas_left !== undefined && `${plan.ideas_left} topic(s) in stock.`}
            {plan.spent_usd !== undefined && ` ${money(plan.spent_usd)} of ${money(plan.monthly_budget_usd)} spent this month.`}
          </Text>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!plan.stalled && JSON.stringify(form) === JSON.stringify(plan)}>
            Save
          </Button>
        </Group>
      )}
    </Stack>
  );
}

/** The article as plain blocks, its links marked; title, description and summary editable. */
function PostModal({ post: p, base, editable, onClose }: { post: Post; base: string; editable: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const [fields, setFields] = useState({ title: p.title, meta_description: p.meta_description ?? "", summary: p.summary ?? "" });
  const changed = fields.title !== p.title || fields.meta_description !== p.meta_description || fields.summary !== p.summary;
  const save = useMutation({
    mutationFn: () => patch<Post>(`/publishing/posts/${p.id}/`, fields),
    onSuccess: () => (notifyOk(p.status === "published" ? "Saved: the site is redeployed" : "Saved"), qc.invalidateQueries({ queryKey: ["publishing"] })),
    onError: notifyError,
  });
  const anchors = new Map((p.links ?? []).map((l) => [l.anchor, l.path]));
  const withLinks = (text: string) => {
    for (const [anchor, path] of anchors) {
      const at = text.indexOf(anchor);
      if (at >= 0)
        return (
          <>
            {text.slice(0, at)}
            <Tooltip label={path}>
              <Text span c="blue" td="underline">
                {anchor}
              </Text>
            </Tooltip>
            {text.slice(at + anchor.length)}
          </>
        );
    }
    return text;
  };
  const canEdit = editable && ["review", "scheduled", "published"].includes(p.status);
  return (
    <Modal opened onClose={onClose} size="xl" title={<Text fw={600}>{p.path ? `${base}${p.path}` : p.keyword}</Text>}>
      <Stack gap="sm">
        <TextInput label="Title" value={fields.title} disabled={!canEdit} onChange={(e) => setFields({ ...fields, title: e.currentTarget.value })} />
        <Textarea label="Meta description" autosize value={fields.meta_description} disabled={!canEdit} onChange={(e) => setFields({ ...fields, meta_description: e.currentTarget.value })} />
        <Textarea label="Summary" autosize value={fields.summary} disabled={!canEdit} onChange={(e) => setFields({ ...fields, summary: e.currentTarget.value })} />
        {canEdit && (
          <Group justify="flex-end">
            <Button size="xs" onClick={() => save.mutate()} loading={save.isPending} disabled={!changed}>
              Save
            </Button>
          </Group>
        )}
        <Text size="xs" c="dimmed">
          Keyword “{p.keyword}” · {p.words} words · {p.links?.length ?? 0} links to the site · {p.model}
        </Text>
        <Card withBorder>
          {(p.blocks ?? []).map((b, i) =>
            b.type === "heading" ? (
              <Title key={i} order={b.level === 3 ? 5 : 4} mt="sm">
                {b.text}
              </Title>
            ) : b.type === "list" ? (
              <List key={i} size="sm" my="xs">
                {b.items.map((item, j) => (
                  <List.Item key={j}>{item}</List.Item>
                ))}
              </List>
            ) : (
              <Text key={i} size="sm" my="xs">
                {withLinks(b.text)}
              </Text>
            ),
          )}
        </Card>
      </Stack>
    </Modal>
  );
}

function PostActions({ post: p, editable }: { post: Post; editable: boolean }) {
  const qc = useQueryClient();
  const act = useMutation({
    mutationFn: (action: string) => post<{ post: Post; job?: number }>(`/publishing/posts/${p.id}/${action}/`),
    onSuccess: (r, action) => (notifyOk(action === "write" ? `Writing (job #${r.job})` : `${STATUS[r.post.status].label}`), qc.invalidateQueries({ queryKey: ["publishing"] })),
    onError: notifyError,
  });
  if (!editable) return null;
  const button = (action: string, label: string, color?: string) => (
    <Button size="compact-xs" variant="light" color={color} loading={act.isPending && act.variables === action} onClick={(e) => (e.stopPropagation(), act.mutate(action))}>
      {label}
    </Button>
  );
  return (
    <Group gap={4} wrap="nowrap">
      {p.status === "review" && button("approve", "Approve", "teal")}
      {["review", "scheduled"].includes(p.status) && button("publish-now", "Publish now")}
      {["planned", "failed", "review", "scheduled"].includes(p.status) && button("write", p.title ? "Rewrite" : "Write now")}
      {!["skipped", "writing", "publishing"].includes(p.status) && button("skip", p.status === "published" ? "Take down" : "Skip", "red")}
    </Group>
  );
}

function SiteDrawer({ site, editable, onClose }: { site: number; editable: boolean; onClose: () => void }) {
  const { data } = useQuery({ queryKey: ["publishing", "site", site], queryFn: () => api<Detail>(`/publishing/sites/${site}/`), refetchInterval: 15000 });
  const [open, setOpen] = useState<Post | null>(null);
  return (
    <Drawer opened onClose={onClose} position="right" size="xl" title={data ? <Title order={4}>{data.domain}</Title> : "…"}>
      {!data ? (
        <Loading />
      ) : (
        <Stack>
          <Card withBorder>
            <PlanForm key={JSON.stringify(data.plan)} site={site} plan={data.plan ?? DEFAULT_PLAN} editable={editable} />
          </Card>
          <Table fz="sm" striped highlightOnHover>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Date</Table.Th>
                <Table.Th>State</Table.Th>
                <Table.Th>Article</Table.Th>
                <Table.Th>Cost</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.posts.map((p) => (
                <Table.Tr key={p.id} onClick={() => p.blocks?.length && setOpen(p)} style={{ cursor: p.blocks?.length ? "pointer" : undefined }}>
                  <Table.Td>{fmtDate(p.published_at ?? p.publish_at)}</Table.Td>
                  <Table.Td>
                    <StatusBadge post={p} />
                  </Table.Td>
                  <Table.Td>
                    {p.live_at ? (
                      <Anchor href={p.url} target="_blank" rel="noreferrer" size="sm" onClick={(e) => e.stopPropagation()}>
                        {p.title}
                      </Anchor>
                    ) : (
                      <Text size="sm">{p.title || <Text span c="dimmed">{p.keyword || "topic chosen when it is written"}</Text>}</Text>
                    )}
                  </Table.Td>
                  <Table.Td>{money(p.cost_usd)}</Table.Td>
                  <Table.Td>
                    <PostActions post={p} editable={editable} />
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
          {data.posts.length === 0 && (
            <Text size="sm" c="dimmed">
              No posts yet: switch the plan on and the first ones are planned.
            </Text>
          )}
        </Stack>
      )}
      {open && data && <PostModal post={open} base={data.base_url} editable={editable} onClose={() => setOpen(null)} />}
    </Drawer>
  );
}

export default function PublishingPage() {
  const project = useCurrentProject().id;
  const [state, setState] = useState("all");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const [debouncedQ] = useDebouncedValue(q, 300);
  const filters = { project, q: debouncedQ, state: state === "all" ? "" : state };
  const { data } = useQuery({
    queryKey: ["publishing", "list", filters, page],
    queryFn: () => api<List>(`/publishing/${qs({ ...filters, page })}`),
    placeholderData: keepPreviousData,
  });
  if (!data) return <Loading />;
  const c = data.counts;
  return (
    <Stack>
      <div>
        <Title order={2}>Publishing</Title>
        <Text c="dimmed" size="sm">
          New articles on live sites, on a schedule: topics from what people search for, written by Claude in the site's language, made from the site's own page and linked from its home page, an articles section and the sitemap.
        </Text>
      </div>
      {c.attention > 0 && (
        <Alert color="orange" variant="light">
          {c.attention} site(s) need attention: posts waiting for review, failed in the last month, or publishing stopped.
        </Alert>
      )}
      <Group justify="space-between">
        <SegmentedControl
          value={state}
          onChange={(v) => (setState(v), setPage(1))}
          data={[
            { value: "all", label: `All ${c.total}` },
            { value: "on", label: `Publishing ${c.on}` },
            { value: "off", label: `Off ${c.total - c.on}` },
            { value: "attention", label: `Needs attention ${c.attention}` },
          ]}
        />
        <TextInput placeholder="Domain" leftSection={<IconSearch size={14} />} value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={220} />
      </Group>
      <Card withBorder padding={0}>
        <Table.ScrollContainer minWidth={760}>
          <Table highlightOnHover verticalSpacing="sm">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Site</Table.Th>
                <Table.Th>Plan</Table.Th>
                <Table.Th>Published</Table.Th>
                <Table.Th>Next</Table.Th>
                <Table.Th>Attention</Table.Th>
                <Table.Th>Spent this month</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data.results.map((r) => (
                <Table.Tr key={r.site} onClick={() => setOpen(r.site)} style={{ cursor: "pointer" }}>
                  <Table.Td>
                    <Anchor component={Link} to={`/sites/${r.site}`} onClick={(e) => e.stopPropagation()}>
                      {r.domain}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>
                    {r.plan?.enabled ? (
                      <Badge variant="light" color="teal">
                        {r.plan.posts_per_month}/month{r.plan.review ? " · review" : ""}
                      </Badge>
                    ) : (
                      <Badge variant="light" color="gray">
                        off
                      </Badge>
                    )}
                  </Table.Td>
                  <Table.Td>
                    {r.this_month}
                    <Text span c="dimmed" size="xs">{` this month · ${r.published} in all`}</Text>
                  </Table.Td>
                  <Table.Td>
                    {r.next ? (
                      <Text size="sm">
                        {fmtDate(r.next.publish_at)}
                        <Text span c="dimmed" size="xs">{` · ${STATUS[r.next.status].label.toLowerCase()}`}</Text>
                      </Text>
                    ) : (
                      "—"
                    )}
                  </Table.Td>
                  <Table.Td>
                    {r.risk && (
                      <Tooltip label={r.risk} multiline maw={360}>
                        <Badge color={r.risk.startsWith("Stopped") ? "red" : "orange"} variant="filled" mr={4}>
                          {r.risk.startsWith("Stopped") ? "stopped" : "at risk"}
                        </Badge>
                      </Tooltip>
                    )}
                    {r.waiting > 0 && <Badge color="orange" variant="light" mr={4}>{r.waiting} to review</Badge>}
                    {r.failing > 0 && <Badge color="red" variant="light">{r.failing} failed</Badge>}
                    {!r.waiting && !r.failing && !r.risk && <Text c="dimmed">—</Text>}
                  </Table.Td>
                  <Table.Td>{money(r.spent_usd)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
        {data.results.length === 0 && (
          <Text c="dimmed" size="sm" p="md">
            No live sites match.
          </Text>
        )}
      </Card>
      <Pager count={data.count} page={page} onChange={setPage} />
      {open !== null && <SiteDrawer site={open} editable={data.can_edit} onClose={() => setOpen(null)} />}
    </Stack>
  );
}
