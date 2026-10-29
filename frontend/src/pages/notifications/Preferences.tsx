/** Your channels, hours and rules: what reaches you where, per module or per event type, and a test message. */
import { ActionIcon, Alert, Anchor, Badge, Button, Card, Checkbox, Group, Select, SimpleGrid, Stack, Switch, Table, Text, TextInput, Title } from "@mantine/core";
import { IconBrandTelegram, IconChevronDown, IconChevronRight, IconSend } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, useMemo, useState } from "react";

import { ApiError, api, post, put, type NotifyChannel, type NotifyPreferences, type NotifyProfile, type NotifyRule, type Severity } from "../../api";
import { QueryState, fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { useNotificationsMeta } from "./shared";

const CHANNELS: { value: NotifyChannel; label: string }[] = [
  { value: "in_app", label: "In-app" },
  { value: "telegram", label: "Telegram" },
  { value: "email", label: "Email" },
];
type Level = "inherit" | "off" | Severity;
type Cell = { level: Level; mode: "immediate" | "digest" };
const LEVELS = [
  { value: "info", label: "Everything" },
  { value: "warning", label: "Warning and up" },
  { value: "critical", label: "Critical only" },
  { value: "off", label: "Off" },
];
const key = (eventType: string, channel: NotifyChannel) => `${eventType}|${channel}`;

function toCells(rules: NotifyRule[]): Record<string, Cell> {
  return Object.fromEntries(rules.map((r) => [key(r.event_type, r.channel), { level: r.enabled ? r.minimum_severity : "off", mode: r.mode }]));
}

function toRules(cells: Record<string, Cell>): Partial<NotifyRule>[] {
  return Object.entries(cells)
    .filter(([, c]) => c.level !== "inherit")
    .map(([k, c]) => {
      const [event_type, channel] = k.split("|") as [string, NotifyChannel];
      return {
        event_type,
        channel,
        enabled: c.level !== "off",
        minimum_severity: c.level === "off" ? "info" : (c.level as Severity),
        mode: channel === "in_app" ? "immediate" : c.mode,
      };
    });
}

function CellEditor({ cell, channel, inherit, onChange }: { cell: Cell; channel: NotifyChannel; inherit: string | null; onChange: (c: Cell) => void }) {
  const data = inherit ? [{ value: "inherit", label: inherit }, ...LEVELS] : LEVELS;
  return (
    <Group gap={4} wrap="nowrap">
      <Select size="xs" w={150} data={data} value={cell.level} allowDeselect={false} onChange={(v) => onChange({ ...cell, level: (v ?? "inherit") as Level })} />
      {channel !== "in_app" && cell.level !== "inherit" && cell.level !== "off" && (
        <Select
          size="xs"
          w={100}
          data={[
            { value: "immediate", label: "Now" },
            { value: "digest", label: "Digest" },
          ]}
          value={cell.mode}
          allowDeselect={false}
          onChange={(v) => onChange({ ...cell, mode: (v ?? "immediate") as Cell["mode"] })}
        />
      )}
    </Group>
  );
}

function RulesCard({ prefs }: { prefs: NotifyPreferences }) {
  const qc = useQueryClient();
  const meta = useNotificationsMeta();
  const [cells, setCells] = useState(() => toCells(prefs.rules));
  const [open, setOpen] = useState<string[]>([]);
  const cell = (eventType: string, channel: NotifyChannel): Cell => {
    const own = cells[key(eventType, channel)];
    if (own) return own;
    if (eventType !== "*") return { level: "inherit", mode: "immediate" };
    const d = prefs.defaults[channel];
    return { level: d.enabled ? d.minimum_severity : "off", mode: d.mode };
  };
  const set = (eventType: string, channel: NotifyChannel, c: Cell) => setCells((all) => ({ ...all, [key(eventType, channel)]: c }));
  const save = useMutation({
    // "All events" is always saved explicitly, so what the table shows is what applies
    mutationFn: () => {
      const all = { ...cells };
      for (const ch of CHANNELS) all[key("*", ch.value)] = cell("*", ch.value);
      return put<NotifyPreferences>("/notifications/preferences/", {
        rules: toRules(all),
      });
    },
    onSuccess: (data) => (notifyOk("Preferences saved"), qc.setQueryData(["notifications-prefs"], data)),
    onError: notifyError,
  });
  const row = (eventType: string, label: React.ReactNode, inherit: string | null, toggle?: () => void, expanded?: boolean) => (
    <Table.Tr key={eventType}>
      <Table.Td>
        <Group gap={4} wrap="nowrap">
          {toggle ? (
            <ActionIcon variant="subtle" size="sm" onClick={toggle} aria-label="Event types">
              {expanded ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
            </ActionIcon>
          ) : (
            <span style={{ width: 22 }} />
          )}
          {label}
        </Group>
      </Table.Td>
      {CHANNELS.map((ch) => (
        <Table.Td key={ch.value}>
          <CellEditor cell={cell(eventType, ch.value)} channel={ch.value} inherit={inherit} onChange={(c) => set(eventType, ch.value, c)} />
        </Table.Td>
      ))}
    </Table.Tr>
  );
  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs">
        <div>
          <Title order={4}>Rules</Title>
          <Text size="sm" c="dimmed">
            The most specific rule wins: an event type, then its module, then all events. Critical skips the digest and quiet hours.
          </Text>
        </div>
        <Button onClick={() => save.mutate()} loading={save.isPending}>
          Save rules
        </Button>
      </Group>
      <Table.ScrollContainer minWidth={820}>
        <Table verticalSpacing={6}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Events</Table.Th>
              {CHANNELS.map((ch) => (
                <Table.Th key={ch.value}>{ch.label}</Table.Th>
              ))}
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {row(
              "*",
              <Text fw={600} size="sm">
                All events
              </Text>,
              null,
            )}
            {(meta.data?.modules ?? []).map((m) => {
              const expanded = open.includes(m.module);
              return (
                <Fragment key={m.module}>
                  {row(
                    `${m.module}.*`,
                    <Text size="sm">{m.label}</Text>,
                    "As all events",
                    () => setOpen((o) => (expanded ? o.filter((x) => x !== m.module) : [...o, m.module])),
                    expanded,
                  )}
                  {expanded &&
                    m.events.map((e) =>
                      row(
                        e.key,
                        <Text size="xs" c="dimmed" pl="md">
                          {e.label}
                        </Text>,
                        "As the module",
                      ),
                    )}
                </Fragment>
              );
            })}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Card>
  );
}

function TelegramLink({ profile }: { profile: NotifyProfile }) {
  const qc = useQueryClient();
  const [link, setLink] = useState<string | null>(null);
  const done = (p: NotifyProfile) => qc.setQueryData<NotifyPreferences>(["notifications-prefs"], (old) => (old ? { ...old, profile: p } : old));
  const start = useMutation({
    mutationFn: () => post<{ url: string }>("/notifications/telegram/link/"),
    onSuccess: (r) => setLink(r.url),
    onError: notifyError,
  });
  const check = useMutation({
    mutationFn: () => post<NotifyProfile>("/notifications/telegram/link/check/"),
    onSuccess: (p) => {
      done(p);
      if (p.telegram_linked) {
        setLink(null);
        notifyOk("Telegram connected");
      } else notifyError(new Error("Not yet: press Start in the bot, then check again"));
    },
  });
  const unlink = useMutation({
    mutationFn: () => api<NotifyProfile>("/notifications/telegram/link/", { method: "DELETE" }),
    onSuccess: done,
    onError: notifyError,
  });
  if (profile.telegram_linked)
    return (
      <Group justify="space-between">
        <Text size="sm">
          Connected
          {profile.telegram_username ? ` as @${profile.telegram_username}` : ""} · {fmtDate(profile.telegram_linked_at)}
        </Text>
        <Button size="xs" variant="default" color="red" loading={unlink.isPending} onClick={() => unlink.mutate()}>
          Disconnect
        </Button>
      </Group>
    );
  return link ? (
    <Stack gap="xs">
      <Text size="sm">
        Open{" "}
        <Anchor href={link} target="_blank" rel="noreferrer noopener">
          the bot in Telegram
        </Anchor>{" "}
        and press Start (the link works once, for 15 minutes), then:
      </Text>
      <Button size="xs" w="fit-content" onClick={() => check.mutate()} loading={check.isPending}>
        I pressed Start
      </Button>
    </Stack>
  ) : (
    <Button size="xs" w="fit-content" leftSection={<IconBrandTelegram size={16} />} loading={start.isPending} onClick={() => start.mutate()}>
      Connect Telegram
    </Button>
  );
}

function ProfileCard({ profile }: { profile: NotifyProfile }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({
    email: profile.email,
    quiet_start: profile.quiet_start ?? "",
    quiet_end: profile.quiet_end ?? "",
    digest_hour: String(profile.digest_hour),
    daily_report: profile.daily_report,
  });
  // what the person has connected: a test only to the bell said nothing about Telegram or email
  const [channels, setChannels] = useState<string[]>(() => [
    "in_app",
    ...(profile.telegram_linked ? ["telegram"] : []),
    ...(profile.email || profile.account_email ? ["email"] : []),
  ]);
  const save = useMutation({
    mutationFn: () =>
      put<NotifyPreferences>("/notifications/preferences/", {
        profile: {
          email: form.email,
          quiet_start: form.quiet_start || null,
          quiet_end: form.quiet_end || null,
          digest_hour: Number(form.digest_hour),
          daily_report: form.daily_report,
        },
      }),
    onSuccess: (data) => (notifyOk("Saved"), qc.setQueryData(["notifications-prefs"], data)),
    onError: notifyError,
  });
  const test = useMutation({
    mutationFn: () => post("/notifications/test/", { channels }),
    onSuccess: () => (notifyOk("Test sent: see Delivery Logs for each channel"), qc.invalidateQueries({ queryKey: ["notifications"] })),
    onError: (e) => notifyError(e instanceof ApiError && e.status === 429 ? new Error("Wait a little before the next test") : e),
  });
  const hours = useMemo(
    () =>
      Array.from({ length: 24 }, (_, h) => ({
        value: String(h),
        label: `${String(h).padStart(2, "0")}:00`,
      })),
    [],
  );
  return (
    <SimpleGrid cols={{ base: 1, md: 2 }}>
      <Card withBorder>
        <Stack gap="sm">
          <Title order={4}>Where</Title>
          <Text size="sm" fw={500}>
            Telegram
          </Text>
          <TelegramLink profile={profile} />
          <TextInput
            label="Email"
            description={profile.account_email ? `Empty: your account's ${profile.account_email}` : "Your account has no email: set one here"}
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.currentTarget.value })}
          />
          <Group grow>
            <TextInput type="time" label="Quiet hours from" value={form.quiet_start} onChange={(e) => setForm({ ...form, quiet_start: e.currentTarget.value })} />
            <TextInput type="time" label="to" value={form.quiet_end} onChange={(e) => setForm({ ...form, quiet_end: e.currentTarget.value })} />
          </Group>
          <Select label="Daily digest at" data={hours} value={form.digest_hour} allowDeselect={false} onChange={(v) => setForm({ ...form, digest_hour: v ?? "9" })} />
          <Switch
            label="Daily report in Telegram"
            description="At that hour: the last 24 hours in sum (what came, by severity and module) and every incident still open"
            checked={form.daily_report}
            disabled={!profile.telegram_linked}
            onChange={(e) => setForm({ ...form, daily_report: e.currentTarget.checked })}
          />
          <Text size="xs" c="dimmed">
            In quiet hours only Critical comes through; the rest waits until they end. Times are the platform's (Kyiv).
          </Text>
          <Button w="fit-content" onClick={() => save.mutate()} loading={save.isPending}>
            Save
          </Button>
        </Stack>
      </Card>
      <Card withBorder>
        <Stack gap="sm">
          <Title order={4}>Test</Title>
          <Text size="sm" c="dimmed">
            A test notification to you over the channels you pick, through the whole pipeline, whatever your rules and quiet hours say.
          </Text>
          <Checkbox.Group value={channels} onChange={setChannels}>
            <Group>
              {CHANNELS.map((c) => (
                <Checkbox key={c.value} value={c.value} label={c.label} />
              ))}
            </Group>
          </Checkbox.Group>
          {!profile.telegram_linked && channels.includes("telegram") && (
            <Alert color="orange" variant="light" p="xs">
              Connect Telegram first, or the test has nowhere to go there.
            </Alert>
          )}
          <Button w="fit-content" leftSection={<IconSend size={16} />} disabled={!channels.length} loading={test.isPending} onClick={() => test.mutate()}>
            Send a test
          </Button>
          <Group gap={6}>
            {profile.telegram_linked && <Badge color="teal">Telegram connected</Badge>}
            {(profile.email || profile.account_email) && <Badge color="teal">Email address set</Badge>}
          </Group>
        </Stack>
      </Card>
    </SimpleGrid>
  );
}

export default function Preferences() {
  const prefs = useQuery({
    queryKey: ["notifications-prefs"],
    queryFn: () => api<NotifyPreferences>("/notifications/preferences/"),
  });
  if (!prefs.data) return <QueryState query={prefs} what="your preferences" />;
  return (
    <Stack>
      <ProfileCard profile={prefs.data.profile} />
      <Mutes mutes={prefs.data.mutes} />
      <RulesCard prefs={prefs.data} />
    </Stack>
  );
}

/** Event types silenced with 🔕 under a Telegram message: until when, and undo. */
function Mutes({ mutes }: { mutes: NotifyPreferences["mutes"] }) {
  const qc = useQueryClient();
  const unmute = useMutation({
    mutationFn: (id: number) => api<NotifyPreferences>(`/notifications/mutes/${id}/`, { method: "DELETE" }),
    onSuccess: (data) => (notifyOk("Unmuted"), qc.setQueryData(["notifications-prefs"], data)),
    onError: notifyError,
  });
  if (!mutes.length) return null;
  return (
    <Card withBorder>
      <Title order={4}>Muted</Title>
      <Text size="sm" c="dimmed" mb="xs">
        Silenced with 🔕 in Telegram: no Telegram or email for them until then (the bell still shows them, Critical still comes).
      </Text>
      <Stack gap={4}>
        {mutes.map((m) => (
          <Group key={m.id} justify="space-between">
            <Text size="sm">
              <Badge variant="light" tt="none" mr={6}>
                {m.event_type}
              </Badge>
              until {fmtDate(m.until)}
            </Text>
            <Button size="xs" variant="subtle" loading={unmute.isPending && unmute.variables === m.id} onClick={() => unmute.mutate(m.id)}>
              Unmute
            </Button>
          </Group>
        ))}
      </Stack>
    </Card>
  );
}
