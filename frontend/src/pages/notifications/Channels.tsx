/** Admin: the Telegram bot, the SMTP account and the Notification Center's settings. Secrets are write-only. */
import { Alert, Badge, Button, Card, Group, NumberInput, PasswordInput, SimpleGrid, Stack, Switch, Text, TextInput, Title } from "@mantine/core";
import { IconPlugConnected } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, post, put, type NotifyChannelConfig, type NotifySettings } from "../../api";
import { QueryState, ago } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";

function useSaveChannel(channel: string, onSaved: () => void) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Record<string, unknown>) => put<NotifyChannelConfig[]>(`/notifications/channels/${channel}/`, body),
    onSuccess: (data) => (qc.setQueryData(["notifications-channels"], data), notifyOk("Saved"), onSaved()),
    onError: notifyError,
  });
}

function useCheck(channel: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<NotifyChannelConfig>(`/notifications/channels/${channel}/check/`),
    onSuccess: (c) => {
      qc.invalidateQueries({ queryKey: ["notifications-channels"] });
      if (c.last_check.ok) notifyOk("The credentials work");
      else notifyError(new Error(c.last_check.error ?? "Check failed"));
    },
    onError: notifyError,
  });
}

function Status({ c }: { c: NotifyChannelConfig }) {
  return (
    <Group gap={6}>
      <Badge color={c.enabled && c.configured ? "teal" : "gray"}>{c.enabled ? (c.configured ? "on" : "on, not set up") : "off"}</Badge>
      {c.last_check.checked_at && (
        <Badge variant="light" color={c.last_check.ok ? "teal" : "red"}>
          {c.last_check.ok ? "checked" : "check failed"} {ago(c.last_check.checked_at)}
        </Badge>
      )}
    </Group>
  );
}

function TelegramCard({ c }: { c: NotifyChannelConfig }) {
  const [tokenValue, setToken] = useState("");
  const save = useSaveChannel("telegram", () => setToken(""));
  const check = useCheck("telegram");
  return (
    <Card withBorder>
      <Stack gap="sm">
        <Group justify="space-between">
          <Title order={4}>Telegram bot</Title>
          <Status c={c} />
        </Group>
        <Text size="sm" c="dimmed">
          Create a bot with @BotFather and paste its token. People then connect their own chat in Preferences: no chat ids to copy.
        </Text>
        {c.token_from_env && (
          <Alert color="yellow" variant="light" p="xs">
            The token comes from TELEGRAM_BOT_TOKEN in the environment. Save one here to keep it encrypted in the database.
          </Alert>
        )}
        <PasswordInput
          label="Bot token"
          placeholder={c.token_hint ? `Set: ${c.token_hint} — paste a new one to replace it` : "123456789:AA…"}
          value={tokenValue}
          onChange={(e) => setToken(e.currentTarget.value)}
          autoComplete="off"
        />
        {c.bot_username && (
          <Text size="sm">
            Bot: <b>@{c.bot_username}</b>
          </Text>
        )}
        <Switch label="Send notifications over Telegram" checked={c.enabled} onChange={(e) => save.mutate({ enabled: e.currentTarget.checked })} />
        <Group>
          <Button onClick={() => save.mutate({ bot_token: tokenValue })} disabled={!tokenValue} loading={save.isPending}>
            Save token
          </Button>
          <Button variant="default" leftSection={<IconPlugConnected size={16} />} onClick={() => check.mutate()} loading={check.isPending} disabled={!c.configured}>
            Check
          </Button>
        </Group>
      </Stack>
    </Card>
  );
}

function EmailCard({ c }: { c: NotifyChannelConfig }) {
  const [form, setForm] = useState({
    host: c.host ?? "",
    port: c.port ?? 587,
    username: c.username ?? "",
    from_email: c.from_email ?? "",
    use_tls: c.use_tls ?? true,
    use_ssl: c.use_ssl ?? false,
  });
  const [password, setPassword] = useState("");
  const save = useSaveChannel("email", () => setPassword(""));
  const check = useCheck("email");
  return (
    <Card withBorder>
      <Stack gap="sm">
        <Group justify="space-between">
          <Title order={4}>Email (SMTP)</Title>
          <Status c={c} />
        </Group>
        <Group grow>
          <TextInput label="SMTP host" value={form.host} onChange={(e) => setForm({ ...form, host: e.currentTarget.value })} />
          <NumberInput label="Port" min={1} max={65535} value={form.port} onChange={(v) => setForm({ ...form, port: Number(v) || 587 })} maw={120} />
        </Group>
        <Group grow>
          <TextInput label="Username" value={form.username} onChange={(e) => setForm({ ...form, username: e.currentTarget.value })} autoComplete="off" />
          <PasswordInput
            label="Password"
            placeholder={c.password_set ? "Set — type to replace" : ""}
            value={password}
            onChange={(e) => setPassword(e.currentTarget.value)}
            autoComplete="new-password"
          />
        </Group>
        <TextInput label="From" placeholder="PBNify <alerts@example.com>" value={form.from_email} onChange={(e) => setForm({ ...form, from_email: e.currentTarget.value })} />
        <Group>
          <Switch
            label="STARTTLS"
            checked={form.use_tls}
            onChange={(e) =>
              setForm({
                ...form,
                use_tls: e.currentTarget.checked,
                use_ssl: e.currentTarget.checked ? false : form.use_ssl,
              })
            }
          />
          <Switch
            label="SSL (port 465)"
            checked={form.use_ssl}
            onChange={(e) =>
              setForm({
                ...form,
                use_ssl: e.currentTarget.checked,
                use_tls: e.currentTarget.checked ? false : form.use_tls,
              })
            }
          />
        </Group>
        <Switch label="Send notifications by email" checked={c.enabled} onChange={(e) => save.mutate({ enabled: e.currentTarget.checked })} />
        <Group>
          <Button onClick={() => save.mutate({ ...form, ...(password ? { password } : {}) })} loading={save.isPending}>
            Save
          </Button>
          <Button variant="default" leftSection={<IconPlugConnected size={16} />} onClick={() => check.mutate()} loading={check.isPending} disabled={!c.configured}>
            Check
          </Button>
        </Group>
      </Stack>
    </Card>
  );
}

function SettingsCard() {
  const qc = useQueryClient();
  const settings = useQuery({
    queryKey: ["notifications-settings"],
    queryFn: () => api<NotifySettings>("/notifications/settings/"),
  });
  const [form, setForm] = useState<NotifySettings | null>(null);
  const save = useMutation({
    mutationFn: (body: NotifySettings) => put<NotifySettings>("/notifications/settings/", body),
    onSuccess: (data) => (qc.setQueryData(["notifications-settings"], data), setForm(null), notifyOk("Settings saved")),
    onError: notifyError,
  });
  if (!settings.data) return <QueryState query={settings} what="settings" />;
  const f = form ?? settings.data;
  const set = <K extends keyof NotifySettings>(k: K, v: NotifySettings[K]) => setForm({ ...f, [k]: v });
  return (
    <Card withBorder>
      <Stack gap="sm">
        <Title order={4}>Rules for everyone</Title>
        <SimpleGrid cols={{ base: 1, sm: 3 }}>
          <NumberInput label="Group repeats within, min" min={1} max={1440} value={f.group_window_minutes} onChange={(v) => set("group_window_minutes", Number(v))} />
          <NumberInput
            label="Escalate unacknowledged Critical after, min"
            description="0 = never"
            min={0}
            max={1440}
            value={f.escalation_minutes}
            onChange={(v) => set("escalation_minutes", Number(v))}
          />
          <NumberInput
            label="Messages per person an hour"
            description="The rest go to the digest (Critical always goes)"
            min={0}
            max={1000}
            value={f.max_per_user_hour}
            onChange={(v) => set("max_per_user_hour", Number(v))}
          />
          <NumberInput label="Attempts before a dead letter" min={1} max={20} value={f.max_attempts} onChange={(v) => set("max_attempts", Number(v))} />
          <NumberInput label="Keep events and logs, days" min={1} max={3650} value={f.retention_days} onChange={(v) => set("retention_days", Number(v))} />
          <TextInput
            label="Console address for links"
            description={
              f.public_url
                ? "Fixed here: links keep it even when the console moves to a domain"
                : `Empty: the console's own address, now ${f.console_url || "unknown"} (a domain set with deploy.sh --domain takes over by itself)`
            }
            placeholder={f.console_url || "https://pbnify.example"}
            value={f.public_url}
            onChange={(e) => set("public_url", e.currentTarget.value)}
          />
        </SimpleGrid>
        <Button w="fit-content" onClick={() => save.mutate(f)} loading={save.isPending} disabled={!form}>
          Save
        </Button>
      </Stack>
    </Card>
  );
}

export default function Channels() {
  const channels = useQuery({
    queryKey: ["notifications-channels"],
    queryFn: () => api<NotifyChannelConfig[]>("/notifications/channels/"),
  });
  if (!channels.data) return <QueryState query={channels} what="channels" />;
  const by = Object.fromEntries(channels.data.map((c) => [c.channel, c]));
  return (
    <Stack>
      <SimpleGrid cols={{ base: 1, lg: 2 }}>
        {by.telegram && <TelegramCard c={by.telegram} />}
        {by.email && <EmailCard key={by.email.updated_at} c={by.email} />}
      </SimpleGrid>
      <SettingsCard />
    </Stack>
  );
}
