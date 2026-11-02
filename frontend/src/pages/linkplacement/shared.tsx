/** What every Link Placement screen shares: the queries, how to refresh them, the status colours and labels. */
import { Badge } from "@mantine/core";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, post, qs, type Acceptor, type AnchorPlan, type LpDonor, type LpMeta, type LpStatus, type LpType, type Placement } from "../../api";
import { notifyBulk } from "../../components/notify";

export const STATUS_COLORS: Record<LpStatus, string> = {
  draft: "gray",
  queued: "gray",
  analyzing: "blue",
  generating: "blue",
  ready_for_review: "orange",
  approved: "cyan",
  deploying: "blue",
  published: "teal",
  failed: "red",
  rolled_back: "dark",
};

export const TYPE_LABELS: Record<LpType, string> = { homepage: "Homepage", existing_page: "Existing page", new_page: "New page" };

/** Statuses in which a job is working on the placement: the screens poll while one is shown. */
export const WORKING: LpStatus[] = ["queued", "analyzing", "generating", "deploying"];

export function LpStatusBadge({ status, label }: { status: LpStatus; label?: string }) {
  return (
    <Badge variant="light" color={STATUS_COLORS[status]} radius="sm">
      {label ?? status.replace(/_/g, " ")}
    </Badge>
  );
}

export function useLpMeta() {
  return useQuery({ queryKey: ["lp-meta"], queryFn: () => api<LpMeta>("/link-placement/meta/"), staleTime: 5 * 60_000 });
}

export function useAcceptors() {
  return useQuery({ queryKey: ["lp-acceptors"], queryFn: () => api<Acceptor[]>("/link-placement/acceptors/") });
}

/** Donor sites matching `q` (the first 50: a network has thousands), every one with why it cannot be picked, and
 * the chosen one (`id`) whatever the search. */
export function useDonors(q: string, id?: number) {
  return useQuery({
    queryKey: ["lp-donors", q, id],
    queryFn: () => api<LpDonor[]>(`/link-placement/donors/${qs({ all: 1, limit: 50, q, id })}`),
    placeholderData: keepPreviousData,
  });
}

export function usePlans() {
  return useQuery({ queryKey: ["lp-plans"], queryFn: () => api<AnchorPlan[]>("/link-placement/plans/") });
}

/** Every Link Placement query: a change to one placement changes its plan's counts, the jobs and the lists. */
export function useInvalidate() {
  const qc = useQueryClient();
  return () => {
    for (const key of ["lp-acceptors", "lp-plans", "lp-placements", "lp-placement", "lp-jobs", "lp-donors", "lp-diff"]) qc.invalidateQueries({ queryKey: [key] });
  };
}

/** What a delete of these placements does, to confirm: the live ones are taken out of their sites first. */
export function deleteQuestion(placements: Placement[]): string {
  const live = placements.filter((p) => p.in_site);
  const what = placements.length === 1 ? `placement #${placements[0].id}` : `${placements.length} placements`;
  if (!live.length) return `Delete ${what}?`;
  const sites = [...new Set(live.map((p) => p.donor_domain))].join(", ");
  const which = placements.length === 1 ? "It is live" : live.length === 1 ? "One of them is live" : `${live.length} of them are live`;
  return `Delete ${what}? ${which}: the link comes out of ${sites}, which is rebuilt and redeployed without it.`;
}

export type BulkAction = "delete" | "unpublish" | "prepare" | "submit" | "deploy" | "verify";
export type BulkResult = { done: number[]; skipped: { id: number; reason: string }[]; redeploys: number[] };

const BULK_DONE: Record<BulkAction, string> = {
  delete: "Deleted",
  unpublish: "Taken out of their sites",
  prepare: "Queued for Claude",
  submit: "Sent for approval",
  deploy: "Deploying",
  verify: "Checking live",
};

/** One action on several placements (or one). A delete takes the rows off every list at once, before the server
 * answers; those it could not delete come back with the refresh, and the reasons are shown. */
export function usePlacementBulk(onDone?: (r: BulkResult) => void) {
  const qc = useQueryClient();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: ({ action, ids }: { action: BulkAction; ids: number[] }) => post<BulkResult>("/link-placement/placements/bulk/", { action, ids }),
    onMutate: async ({ action, ids }): Promise<{ before: [readonly unknown[], Placement[] | undefined][] }> => {
      if (action !== "delete") return { before: [] };
      await qc.cancelQueries({ queryKey: ["lp-placements"] });
      const before = qc.getQueriesData<Placement[]>({ queryKey: ["lp-placements"] });
      qc.setQueriesData<Placement[]>({ queryKey: ["lp-placements"] }, (rows) => rows?.filter((p) => !ids.includes(p.id)));
      return { before };
    },
    onSuccess: (r, { action }) => {
      const redeploys = r.redeploys.length ? ` (${r.redeploys.length} site(s) redeploying without them)` : "";
      notifyBulk(BULK_DONE[action] + redeploys, r.done.length, r.skipped);
      onDone?.(r);
    },
    onError: (_e, _v, ctx) => ctx?.before.forEach(([key, data]) => qc.setQueryData<Placement[]>(key, data)),
    onSettled: invalidate,
  });
}
