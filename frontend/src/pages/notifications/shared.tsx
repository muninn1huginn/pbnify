/** What every Notification Center screen shares: the queries, severity colours, the mutations on notifications. */
import { Badge, ThemeIcon } from "@mantine/core";
import { IconAlertTriangle, IconCircleCheck, IconInfoCircle, IconUrgent } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, post, type NotificationItem, type NotificationsMeta, type Severity, type UnreadCount } from "../../api";
import { notifyError } from "../../components/notify";

export const SEVERITY: Record<Severity, { color: string; label: string; icon: typeof IconInfoCircle }> = {
  critical: { color: "red", label: "Critical", icon: IconUrgent },
  warning: { color: "orange", label: "Warning", icon: IconAlertTriangle },
  success: { color: "teal", label: "Success", icon: IconCircleCheck },
  info: { color: "blue", label: "Info", icon: IconInfoCircle },
};

export const DELIVERY_COLORS: Record<string, string> = {
  pending: "gray",
  scheduled: "indigo",
  digest: "grape",
  sending: "blue",
  retrying: "yellow",
  sent: "teal",
  skipped: "gray",
  dead: "red",
};

export function SeverityBadge({ value }: { value: Severity }) {
  return (
    <Badge variant="light" color={SEVERITY[value].color} radius="sm">
      {SEVERITY[value].label}
    </Badge>
  );
}

export function SeverityIcon({ value, size = 28 }: { value: Severity; size?: number }) {
  const Icon = SEVERITY[value].icon;
  return (
    <ThemeIcon variant="light" color={SEVERITY[value].color} size={size} radius="xl">
      <Icon size={size * 0.6} />
    </ThemeIcon>
  );
}

export function useNotificationsMeta() {
  return useQuery({
    queryKey: ["notifications-meta"],
    queryFn: () => api<NotificationsMeta>("/notifications/meta/"),
    staleTime: 10 * 60_000,
  });
}

/** The bell's numbers: polled while the console is open (not in a hidden tab). */
export function useUnread() {
  return useQuery({
    queryKey: ["notifications", "unread"],
    queryFn: () => api<UnreadCount>("/notifications/unread-count/"),
    refetchInterval: 30_000,
  });
}

export function useNotificationActions() {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["notifications"] });
  const read = useMutation({
    mutationFn: (ids: number[] | "all") => post("/notifications/read/", ids === "all" ? { all: true } : { ids }),
    onSuccess: refresh,
    onError: notifyError,
  });
  const acknowledge = useMutation({
    mutationFn: (id: number) => post<NotificationItem>(`/notifications/${id}/acknowledge/`),
    onSuccess: refresh,
    onError: notifyError,
  });
  return { read, acknowledge };
}

/** Only links inside the console are followed (the API already drops any other). */
export function internalPath(url: string): string | null {
  return /^\/(?![/\\])/.test(url) ? url : null;
}
