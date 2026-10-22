import { Badge, Blockquote, List, Text, Title, TypographyStylesProvider } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type AiBlock, type AiContent, type AiMediaRef, type AiMeta, type AiRunDetail, type AiSiteSpec } from "../../api";

export const RUN_ACTIVE = ["queued", "planning", "generating", "validating"];

const RUN_COLORS: Record<string, string> = {
  queued: "gray",
  planning: "blue",
  generating: "blue",
  validating: "blue",
  awaiting_blueprint_review: "yellow",
  draft_ready: "teal",
  awaiting_approval: "yellow",
  approved: "teal",
  building: "blue",
  ready_to_deploy: "teal",
  deployed: "green",
  paused: "orange",
  paused_budget: "orange",
  failed: "red",
  cancelled: "gray",
};
const PAGE_COLORS: Record<string, string> = {
  planned: "gray",
  generating: "blue",
  draft: "gray",
  qa_failed: "red",
  needs_review: "yellow",
  approved: "teal",
  published: "green",
};

export const human = (s: string) => s.replace(/_/g, " ");

export function RunBadge({ status }: { status: string }) {
  return (
    <Badge color={RUN_COLORS[status] ?? "gray"} variant="light">
      {human(status)}
    </Badge>
  );
}

export function PageBadge({ status }: { status: string }) {
  return (
    <Badge color={PAGE_COLORS[status] ?? "gray"} variant="light" size="sm">
      {human(status)}
    </Badge>
  );
}

export function useAiMeta() {
  return useQuery({ queryKey: ["ai-meta"], queryFn: () => api<AiMeta>("/ai-generator/meta/"), staleTime: 60_000 });
}

export function useSiteSpec(siteId: number) {
  return useQuery({ queryKey: ["ai-spec", siteId], queryFn: () => api<AiSiteSpec>(`/ai-generator/sites/${siteId}/spec/`) });
}

/** The run's detail; polled while it runs or waits on a batch. */
export function useRun(runId: number | null) {
  return useQuery({
    queryKey: ["ai-run", runId],
    queryFn: () => api<AiRunDetail>(`/ai-generator/runs/${runId}/`),
    enabled: runId !== null,
    refetchInterval: (q) => {
      const d = q.state.data;
      return d && (RUN_ACTIVE.includes(d.status) || d.pause_requested || d.batch_id || d.pages.some((p) => p.status === "generating")) ? 3000 : false;
    },
  });
}

export function useAiInvalidate() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["ai-run"] });
    qc.invalidateQueries({ queryKey: ["ai-spec"] });
    qc.invalidateQueries({ queryKey: ["ai-page"] });
  };
}

/** Plain text of a page, one line per block: what the diff compares. */
export function contentText(c: AiContent): string {
  const lines = [`# ${c.title}`, `slug: ${c.slug}`, `summary: ${c.summary}`, `meta: ${c.meta_description}`, ""];
  for (const b of c.blocks) {
    if (b.type === "heading") lines.push(`${"#".repeat(b.level || 2)} ${b.text}`);
    else if (b.type === "list") lines.push(b.text, ...b.items.map((i) => `- ${i}`));
    else if (b.type === "faq") lines.push(b.text, ...b.qa.flatMap((x) => [`Q: ${x.q}`, `A: ${x.a}`]));
    else if (b.type === "cta") lines.push(`[${b.text}](${b.href})`);
    else lines.push(`${b.type === "paragraph" ? "" : `(${b.type}) `}${b.text}`);
    lines.push("");
  }
  if (c.claims.length) lines.push("Claims:", ...c.claims.map((x) => `- [${x.basis}] ${x.claim}`));
  return lines.join("\n");
}

/** How the page reads: the same blocks the builder renders, as React (nothing is injected as HTML). */
export function BlocksView({ content }: { content: AiContent }) {
  return (
    <TypographyStylesProvider>
      <Title order={1}>{content.title}</Title>
      {content.summary && (
        <Text c="dimmed" mb="md">
          {content.summary}
        </Text>
      )}
      {(content.media ?? []).filter((m) => m.placement === "hero").map((m, i) => (
        <Figure key={`h${i}`} m={m} />
      ))}
      {content.blocks.map((b, i) => (
        <BlockView key={i} block={b} />
      ))}
      {(content.media ?? []).filter((m) => m.placement === "inline").map((m, i) => (
        <Figure key={`i${i}`} m={m} />
      ))}
    </TypographyStylesProvider>
  );
}

function Figure({ m }: { m: AiMediaRef }) {
  return (
    <figure>
      <img src={`/api/ai-generator/media/${m.asset}/file/`} alt={m.alt} style={{ maxWidth: "100%" }} />
      {m.caption && <figcaption>{m.caption}</figcaption>}
    </figure>
  );
}

function BlockView({ block: b }: { block: AiBlock }) {
  switch (b.type) {
    case "heading":
      return b.level === 3 ? <h3>{b.text}</h3> : <h2>{b.text}</h2>;
    case "list":
      return (
        <>
          {b.text && <p>{b.text}</p>}
          <List>
            {b.items.map((x, i) => (
              <List.Item key={i}>{x}</List.Item>
            ))}
          </List>
        </>
      );
    case "faq":
      return (
        <>
          {b.text && <h2>{b.text}</h2>}
          {b.qa.map((x, i) => (
            <div key={i}>
              <h3>{x.q}</h3>
              <p>{x.a}</p>
            </div>
          ))}
        </>
      );
    case "callout":
      return <Blockquote color="gray">{b.text}</Blockquote>;
    case "quote":
      return <blockquote>{b.text}</blockquote>;
    case "cta":
      return (
        <p>
          <a href={b.href} onClick={(e) => e.preventDefault()}>
            {b.text}
          </a>{" "}
          <Text span size="xs" c="dimmed">
            → {b.href}
          </Text>
        </p>
      );
    default:
      return (
        <>
          {b.text.split("\n\n").map((p, i) => (
            <p key={i}>{p}</p>
          ))}
        </>
      );
  }
}

export const money = (v: string | number | null | undefined) => (v === null || v === undefined || v === "" ? "—" : `$${Number(v).toFixed(Number(v) < 1 ? 4 : 2)}`);
