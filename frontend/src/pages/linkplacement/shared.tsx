/** What every Link Placement screen shares: the queries, how to refresh them, the status colours and labels. */
import { Badge } from "@mantine/core";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, qs, type Acceptor, type AnchorPlan, type LpDonor, type LpMeta, type LpStatus, type LpType } from "../../api";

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
