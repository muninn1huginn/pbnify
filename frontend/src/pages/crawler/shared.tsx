/** What every Crawler Access screen shares: the actions (as apps.crawlers.models.Action), their colours, the
 * queries and how to refresh them after a change. */
import { Alert, Badge, Button, Group, Text } from "@mantine/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Loading } from "../../components/common";
import { api, type CrawlerAction, type CrawlerOverview, type CrawlerRule, type NetworkSource, type ResponseTemplate } from "../../api";

export const ACTION_COLORS: Record<CrawlerAction, string> = {
  allow: "teal",
  log: "blue",
  throttle: "orange",
  forbid: "red",
  not_found: "grape",
  gone: "pink",
  error: "dark",
  unavailable: "yellow",
};

export const ACTIONS: { value: CrawlerAction; label: string }[] = [
  { value: "allow", label: "Allow" },
  { value: "log", label: "Log Only" },
  { value: "throttle", label: "429 Too Many Requests" },
  { value: "forbid", label: "403 Forbidden" },
  { value: "not_found", label: "404 Not Found" },
  { value: "gone", label: "410 Gone" },
  { value: "error", label: "500 Internal Server Error" },
  { value: "unavailable", label: "503 Service Unavailable" },
];

/** Actions that answer instead of the site (the server refuses them for search engines). */
export const isAnswering = (a: CrawlerAction) => a !== "allow" && a !== "log";

/** The action list for a rule's client: search engines can only be allowed or logged. */
export const actionsFor = (category: string | undefined) => ACTIONS.map((a) => ({ ...a, disabled: category === "search_engines" && isAnswering(a.value) }));

export const actionLabel = (a: CrawlerAction) => ACTIONS.find((x) => x.value === a)?.label ?? a;

export function ActionBadge({ action }: { action: CrawlerAction }) {
  return (
    <Badge variant="light" color={ACTION_COLORS[action]} radius="sm">
      {actionLabel(action)}
    </Badge>
  );
}

export function useOverview() {
  return useQuery({ queryKey: ["crawler"], queryFn: () => api<CrawlerOverview>("/crawler/") });
}

export function useRules() {
  return useQuery({ queryKey: ["crawler-rules"], queryFn: () => api<CrawlerRule[]>("/crawler/rules/") });
}

/** Every Crawler Access query: a change to rules, sources or templates can change what is pending anywhere. */
export function useInvalidate() {
  const qc = useQueryClient();
  return () => {
    for (const key of ["crawler", "crawler-rules", "crawler-rollouts", "crawler-experiments", "crawler-changes", "crawler-sources", "crawler-templates", "crawler-simulate"])
      qc.invalidateQueries({ queryKey: [key] });
  };
}

export function useSources() {
  return useQuery({ queryKey: ["crawler-sources"], queryFn: () => api<NetworkSource[]>("/crawler/sources/") });
}

export function useTemplates() {
  return useQuery({ queryKey: ["crawler-templates"], queryFn: () => api<ResponseTemplate[]>("/crawler/templates/") });
}

/** Templates a variant or rule with this action may answer with: the ones for its status. */
export function templatesFor(templates: ResponseTemplate[] | undefined, overview: CrawlerOverview, action: CrawlerAction) {
  const status = overview.action_statuses[action];
  return status ? (templates ?? []).filter((t) => t.status === status && t.current) : [];
}

/** Until a query has data: its error with a retry, or the loader (never an endless spinner on a failed request). */
export function QueryState({ query, what }: { query: { isError: boolean; error: Error | null; refetch: () => unknown }; what: string }) {
  if (!query.isError) return <Loading />;
  return (
    <Alert color="red" variant="light" title={`Could not load ${what}`}>
      <Group justify="space-between">
        <Text size="sm">{query.error?.message}</Text>
        <Button size="xs" variant="light" color="red" onClick={() => query.refetch()}>
          Retry
        </Button>
      </Group>
    </Alert>
  );
}
