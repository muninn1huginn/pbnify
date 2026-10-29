import type { Choice } from "./models";

// --- Notification Center ------------------------------------------------------------------
export type Severity = "info" | "success" | "warning" | "critical";
export type NotifyChannel = "in_app" | "telegram" | "email";

export interface NotificationItem {
  id: number;
  event_type: string;
  event_label: string;
  module: string;
  severity: Severity;
  title: string;
  message: string;
  object: string;
  target_url: string;
  occurrences: number;
  created_at: string;
  last_seen_at: string;
  read_at: string | null;
  acknowledged_at: string | null;
  is_incident: boolean;
  resolved_at: string | null;
  needs_ack: boolean;
}

export interface UnreadCount {
  unread: number;
  critical: number;
  latest: NotificationItem[];
}

export interface NotifyEventType {
  key: string;
  label: string;
  severity: Severity;
  incident: boolean;
}

export interface NotificationsMeta {
  modules: { module: string; label: string; events: NotifyEventType[] }[];
  severities: Choice[];
  channels: Choice[];
  delivery_statuses: Choice[];
  modes: Choice[];
  is_admin: boolean;
}

export interface NotifyRule {
  event_type: string;
  channel: NotifyChannel;
  enabled: boolean;
  minimum_severity: Severity;
  mode: "immediate" | "digest";
}

export interface NotifyProfile {
  email: string;
  account_email: string;
  digest_hour: number;
  quiet_start: string | null;
  quiet_end: string | null;
  telegram_linked: boolean;
  telegram_username: string;
  telegram_linked_at: string | null;
  /** a summary of the last day over Telegram, at the digest hour */
  daily_report: boolean;
}

export interface NotifyPreferences {
  rules: NotifyRule[];
  defaults: Record<NotifyChannel, Omit<NotifyRule, "event_type" | "channel">>;
  profile: NotifyProfile;
  /** event types silenced with the 🔕 button under a Telegram message, until a time */
  mutes: { id: number; event_type: string; until: string }[];
}

export interface NotifyChannelConfig {
  channel: "telegram" | "email";
  enabled: boolean;
  configured: boolean;
  last_check: { ok?: boolean; error?: string; checked_at?: string; bot_username?: string };
  updated_at: string;
  // telegram
  bot_username?: string;
  token_hint?: string;
  token_from_env?: boolean;
  // email
  host?: string;
  port?: number;
  username?: string;
  from_email?: string;
  use_tls?: boolean;
  use_ssl?: boolean;
  password_set?: boolean;
}

export interface NotifyDelivery {
  id: number;
  channel: "telegram" | "email";
  purpose: "notify" | "escalation";
  status: string;
  attempts: number;
  last_error: string;
  next_attempt_at: string | null;
  delivered_at: string | null;
  created_at: string;
  updated_at: string;
  recipient: string;
  notification: number;
  title: string;
  severity: Severity;
  event_type: string;
}

export interface NotifySettings {
  retention_days: number;
  group_window_minutes: number;
  escalation_minutes: number;
  max_attempts: number;
  max_per_user_hour: number;
  /** empty: links follow console_url */
  public_url: string;
  /** read-only: the console's own address (SITE_ADDRESS, set by deploy.sh --domain / --ip) */
  console_url?: string;
}
