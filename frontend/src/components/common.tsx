import { Alert, Badge, Button, Group, Loader, Pagination, Select, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";

import { api, type Choice, type Me, type Meta, type Page, type Project } from "../api";

const STATUS_COLORS: Record<string, string> = {
  live: "teal",
  succeeded: "teal",
  done: "teal",
  passed: "teal",
  approved: "teal",
  verified: "teal",
  active: "teal",
  saved: "teal",
  running: "blue",
  pending: "gray",
  waiting: "yellow",
  provisioning: "blue",
  creating: "blue",
  deployed: "cyan",
  content_ready: "cyan",
  configured: "cyan",
  purchased: "cyan",
  checked: "indigo",
  candidate: "gray",
  draft: "gray",
  proposed: "yellow",
  needs_review: "orange",
  unverified: "orange",
  failed: "red",
  error: "red",
  rejected: "red",
  expired: "red",
  suspended: "orange",
  missing: "orange",
  skipped: "gray",
};

export function StatusBadge({ value, label }: { value: string; label?: string }) {
  return (
    // Never cut to "awaiting appr…": the badge is as wide as its text, the column grows instead.
    <Badge variant="light" color={STATUS_COLORS[value] ?? "gray"} radius="sm" style={{ flexShrink: 0, minWidth: "max-content" }}>
      {label ?? value.replace(/_/g, " ")}
    </Badge>
  );
}

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: () => api<Me>("/auth/me/").catch(() => ({ authenticated: false }) as Me),
    staleTime: 60_000,
  });
}

export function useMeta() {
  return useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/meta/"), staleTime: 5 * 60_000 });
}

export function useProjects() {
  return useQuery({ queryKey: ["projects"], queryFn: () => api<Page<Project>>("/projects/"), staleTime: 60_000 });
}

/** Projects the user may put domains and sites in; empty = their default project. */
export function ProjectSelect({ value, onChange, description }: { value: string | null; onChange: (v: string | null) => void; description?: string }) {
  const projects = useProjects();
  return (
    <Select
      label="Project"
      description={description ?? "Who sees the site: the project's owner and the people it is shared with"}
      data={(projects.data?.results ?? []).map((p) => ({ value: String(p.id), label: p.name }))}
      value={value}
      onChange={onChange}
      clearable
      placeholder="My default project"
    />
  );
}

export function labelOf(choices: Choice[] | undefined, value: string): string {
  return choices?.find((c) => c.value === value)?.label ?? value;
}

export function fmtDate(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** "just now", "5 min ago", "3 h ago", "2 d ago" (or "never") */
export function ago(iso?: string | null): string {
  if (!iso) return "never";
  const s = (Date.now() - Date.parse(iso)) / 1000;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

/** Wayback timestamp YYYYMMDDhhmmss -> "2016-03-01 12:00" */
export function fmtTs(ts: string | null | undefined): string {
  if (!ts) return "—";
  const p = ts.padEnd(14, "0");
  return `${p.slice(0, 4)}-${p.slice(4, 6)}-${p.slice(6, 8)} ${p.slice(8, 10)}:${p.slice(10, 12)}`;
}

export function Loading() {
  return (
    <Group justify="center" p="xl">
      <Loader size="sm" />
    </Group>
  );
}

export function Pager({ count, page, onChange, size = 50 }: { count: number; page: number; onChange: (p: number) => void; size?: number }) {
  const total = Math.max(1, Math.ceil(count / size));
  return (
    <Group justify="space-between" mt="md">
      <Text size="sm" c="dimmed">
        {count} total
      </Text>
      {total > 1 && <Pagination total={total} value={page} onChange={onChange} size="sm" />}
    </Group>
  );
}

/** A query that has not answered yet: loading, or the error with a retry. */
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
