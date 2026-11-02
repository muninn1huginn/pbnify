/** A site's pages as the last scan found them: the table, the graph and one page's links in and out. */
import { Alert, Badge, Group, Modal, Select, SimpleGrid, Stack, Switch, Table, Text, TextInput } from "@mantine/core";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { api, qs } from "../../api";
import { Pager } from "../../components/common";
import { ISSUE_FILTERS, key, type Edge, type Graph, type GraphNode, type PageRow } from "./shared";

function PageLinksModal({ siteId, path, onClose }: { siteId: number; path: string; onClose: () => void }) {
  const { data } = useQuery({ queryKey: key(siteId, "page-links", path), queryFn: () => api<{ title: string; out: Edge[]; in: Edge[] }>(`/interlinking/page-links/${qs({ site: siteId, path })}`) });
  const list = (edges: Edge[]) => (
    <Table verticalSpacing={2}>
      <Table.Tbody>
        {edges.map((e, i) => (
          <Table.Tr key={i}>
            <Table.Td>
              <Text size="xs">{e.page}</Text>
            </Table.Td>
            <Table.Td>
              <Text size="xs" c="dimmed">
                {e.anchor || "—"}
              </Text>
            </Table.Td>
            <Table.Td>
              <Badge size="xs" variant="light" color={e.in_content ? "teal" : "gray"}>
                {e.in_content ? "text" : "menu"}
              </Badge>
            </Table.Td>
            <Table.Td>
              <Badge size="xs" color={e.status === 200 ? "gray" : e.status === 404 || !e.final ? "red" : "orange"} variant="outline">
                {e.status ?? "?"}
                {e.hops > 1 ? ` ×${e.hops}` : ""}
              </Badge>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
  return (
    <Modal opened onClose={onClose} title={`${path} ${data?.title ? `— ${data.title}` : ""}`} size="xl">
      {data && (
        <SimpleGrid cols={{ base: 1, md: 2 }}>
          <div>
            <Text fw={600} size="sm">
              Links on it ({data.out.length})
            </Text>
            {list(data.out)}
          </div>
          <div>
            <Text fw={600} size="sm">
              Pages linking to it ({data.in.length})
            </Text>
            {list(data.in)}
          </div>
        </SimpleGrid>
      )}
    </Modal>
  );
}

export function PagesPanel({ siteId }: { siteId: number }) {
  const [issue, setIssue] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  const params = { site: siteId, issue: issue || undefined, q: q || undefined, page };
  const { data } = useQuery({ queryKey: key(siteId, "pages", params), queryFn: () => api<{ count: number; results: PageRow[] }>(`/interlinking/pages/${qs(params)}`), placeholderData: keepPreviousData });
  return (
    <Stack>
      <Group>
        <Select data={ISSUE_FILTERS} value={issue} onChange={(v) => (setIssue(v ?? ""), setPage(1))} w={240} />
        <TextInput placeholder="A path or a title" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} />
      </Group>
      <Table.ScrollContainer minWidth={800}>
        <Table striped verticalSpacing={4} highlightOnHover>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Page</Table.Th>
              <Table.Th>Type</Table.Th>
              <Table.Th>In (text)</Table.Th>
              <Table.Th>Out (text)</Table.Th>
              <Table.Th>Clicks from home</Table.Th>
              <Table.Th>Words</Table.Th>
              <Table.Th>Notes</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(data?.results ?? []).map((p) => (
              <Table.Tr key={p.path} style={{ cursor: "pointer" }} onClick={() => setOpen(p.path)}>
                <Table.Td>
                  <Text size="sm">{p.path}</Text>
                  <Text size="xs" c="dimmed" lineClamp={1}>
                    {p.title}
                  </Text>
                </Table.Td>
                <Table.Td>{p.page_type}</Table.Td>
                <Table.Td c={p.inbound === 0 && p.path !== "/" ? "orange" : undefined}>
                  {p.inbound} ({p.content_inbound})
                </Table.Td>
                <Table.Td>
                  {p.outbound} ({p.content_outbound})
                </Table.Td>
                <Table.Td>{p.depth ?? <Text span c="orange">unreachable</Text>}</Table.Td>
                <Table.Td>{p.words}</Table.Td>
                <Table.Td>
                  <Group gap={4}>
                    {p.noindex && <Badge size="xs">noindex</Badge>}
                    {p.canonical && <Badge size="xs">canonical {p.canonical}</Badge>}
                    {!p.in_sitemap && <Badge size="xs" color="gray">not in sitemap</Badge>}
                    {!p.editable && <Badge size="xs" color="gray">read only</Badge>}
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {data && <Pager count={data.count} page={page} onChange={setPage} size={100} />}
      {open && <PageLinksModal siteId={siteId} path={open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}

/** The most linked pages by their distance from the home page (a column a click), links among them as lines. */
export function GraphPanel({ siteId }: { siteId: number }) {
  const { data } = useQuery({ queryKey: key(siteId, "graph"), queryFn: () => api<Graph>(`/interlinking/graph/${qs({ site: siteId })}`) });
  const [open, setOpen] = useState<string | null>(null);
  const [textOnly, setTextOnly] = useState(true);
  const layout = useMemo(() => {
    const cols = new Map<number, GraphNode[]>();
    for (const n of data?.nodes ?? []) {
      const c = n.depth ?? -1;
      cols.set(c, [...(cols.get(c) ?? []), n]);
    }
    const order = [...cols.keys()].sort((a, b) => (a < 0 ? 1 : b < 0 ? -1 : a - b));
    const at = new Map<string, { x: number; y: number }>();
    order.forEach((c, i) => cols.get(c)!.forEach((n, j) => at.set(n.id, { x: 90 + i * 220, y: 30 + j * 26 })));
    const height = Math.max(120, ...[...cols.values()].map((v) => 40 + v.length * 26));
    return { at, order, width: 180 + order.length * 220, height };
  }, [data]);
  if (!data) return null;
  if (!data.nodes.length) return <Alert variant="light">Not scanned yet.</Alert>;
  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm" c="dimmed">
          {data.nodes.length} of {data.total} pages (the most linked), by clicks from the home page; the last column cannot be reached from it. Click a page for its links.
        </Text>
        <Switch size="xs" label="Links in the text only" checked={textOnly} onChange={(e) => setTextOnly(e.currentTarget.checked)} />
      </Group>
      <div style={{ overflow: "auto", border: "1px solid var(--mantine-color-default-border)", borderRadius: 8, maxHeight: 640 }}>
        <svg width={layout.width} height={layout.height} role="img" aria-label="Internal links">
          {data.edges
            .filter((e) => !textOnly || e.content)
            .map((e, i) => {
              const a = layout.at.get(e.source);
              const b = layout.at.get(e.target);
              return a && b ? <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke={e.content ? "var(--mantine-color-blue-4)" : "var(--mantine-color-gray-4)"} strokeOpacity={0.5} /> : null;
            })}
          {data.nodes.map((n) => {
            const p = layout.at.get(n.id)!;
            return (
              <g key={n.id} onClick={() => setOpen(n.id)} style={{ cursor: "pointer" }}>
                <circle cx={p.x} cy={p.y} r={5 + Math.min(6, n.inbound / 3)} fill={n.orphan ? "var(--mantine-color-orange-6)" : n.depth === null ? "var(--mantine-color-red-6)" : "var(--mantine-color-blue-6)"} />
                <text x={p.x + 12} y={p.y + 4} fontSize={11} fill="var(--mantine-color-text)">
                  {n.id.length > 26 ? `${n.id.slice(0, 25)}…` : n.id}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
      {open && <PageLinksModal siteId={siteId} path={open} onClose={() => setOpen(null)} />}
    </Stack>
  );
}
