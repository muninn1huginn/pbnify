import {
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  CopyButton,
  Group,
  Modal,
  MultiSelect,
  PasswordInput,
  SegmentedControl,
  Select,
  Stack,
  Switch,
  Table,
  Tabs,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import { IconCheck, IconCopy, IconKey, IconTrash, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, patch, post, put, type ClaudeSettings, type DataForSeoSettings, type Invite, type Page, type UserRow } from "../api";
import { Loading, fmtDate, useProjects } from "../components/common";
import { notifyOk } from "../components/notify";

function InviteModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const projects = useProjects();
  const [role, setRole] = useState("operator");
  const [email, setEmail] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [link, setLink] = useState("");
  const create = useMutation({
    mutationFn: () => post<Invite>("/invites/", { role, email, projects: picked.map(Number) }),
    onSuccess: (inv) => {
      setLink(`${location.origin}${inv.url}`);
      qc.invalidateQueries({ queryKey: ["invites"] });
    },
  });
  const close = () => {
    setLink("");
    setEmail("");
    setPicked([]);
    onClose();
  };
  return (
    <Modal opened={opened} onClose={close} title="Invite someone">
      {link ? (
        <Stack>
          <Alert color="teal" variant="light">
            Send this link to them. It works once, for 7 days, and is shown only now: the platform keeps just a fingerprint of it.
          </Alert>
          <Group wrap="nowrap">
            <TextInput value={link} readOnly style={{ flex: 1 }} onFocus={(e) => e.currentTarget.select()} />
            <CopyButton value={link}>
              {({ copied, copy }) => (
                <Button leftSection={copied ? <IconCheck size={16} /> : <IconCopy size={16} />} onClick={copy} variant="light">
                  {copied ? "Copied" : "Copy"}
                </Button>
              )}
            </CopyButton>
          </Group>
          <Button variant="default" onClick={close}>
            Done
          </Button>
        </Stack>
      ) : (
        <Stack>
          <SegmentedControl
            value={role}
            onChange={setRole}
            data={[
              { value: "operator", label: "Operator" },
              { value: "admin", label: "Admin" },
            ]}
          />
          <Text size="sm" c="dimmed">
            {role === "admin"
              ? "Sees every project, invites people, manages providers, servers and the Claude API key."
              : "Sees only their own projects and the ones shared with them, and the sites in them."}
          </Text>
          <TextInput label="E-mail" description="Optional, for your records" value={email} onChange={(e) => setEmail(e.currentTarget.value)} />
          {role === "operator" && (
            <MultiSelect
              label="Share projects"
              description="They get access to these right after signing up"
              data={(projects.data?.results ?? []).map((p) => ({
                value: String(p.id),
                label: p.name,
              }))}
              value={picked}
              onChange={setPicked}
              searchable
              clearable
            />
          )}
          <Button onClick={() => create.mutate()} loading={create.isPending}>
            Create invite link
          </Button>
        </Stack>
      )}
    </Modal>
  );
}

/** A one-time link for someone who cannot sign in (forgot the password, lost the phone). */
function ResetLinkModal({ user, onClose }: { user: UserRow | null; onClose: () => void }) {
  const [reset2fa, setReset2fa] = useState(false);
  const [link, setLink] = useState("");
  const create = useMutation({
    mutationFn: () => post<{ url: string; hours: number }>(`/users/${user?.id}/reset-link/`, { reset_2fa: reset2fa }),
    onSuccess: (r) => setLink(`${location.origin}${r.url}`),
  });
  const close = () => {
    setLink("");
    setReset2fa(false);
    create.reset();
    onClose();
  };
  return (
    <Modal opened={user !== null} onClose={close} title={`Reset access: ${user?.username ?? ""}`}>
      {link ? (
        <Stack>
          <Alert color="teal" variant="light">
            Send this link to {user?.username}. It works once, for 24 hours, and is shown only now. With it they set a new password, then sign in as usual.
          </Alert>
          <Group wrap="nowrap">
            <TextInput value={link} readOnly style={{ flex: 1 }} onFocus={(e) => e.currentTarget.select()} />
            <CopyButton value={link}>
              {({ copied, copy }) => (
                <Button leftSection={copied ? <IconCheck size={16} /> : <IconCopy size={16} />} onClick={copy} variant="light">
                  {copied ? "Copied" : "Copy"}
                </Button>
              )}
            </CopyButton>
          </Group>
          <Button variant="default" onClick={close}>
            Done
          </Button>
        </Stack>
      ) : (
        <Stack>
          <Text size="sm">A one-time link to set a new password. An earlier link for {user?.username} stops working.</Text>
          <Checkbox
            label="Also reset two-factor (lost phone)"
            description="They set up their authenticator app again on the next sign-in. Otherwise they still need its code."
            checked={reset2fa}
            onChange={(e) => setReset2fa(e.currentTarget.checked)}
            disabled={!user?.otp_enabled}
          />
          {create.error && (
            <Alert color="red" variant="light">
              {create.error.message}
            </Alert>
          )}
          <Button onClick={() => create.mutate()} loading={create.isPending}>
            Create reset link
          </Button>
        </Stack>
      )}
    </Modal>
  );
}

/** Delete someone for good: the projects they own go to the person picked (you, unless you pick another). */
function DeleteUserModal({ user, people, onClose }: { user: UserRow | null; people: UserRow[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [heir, setHeir] = useState<string | null>(null);
  const [typed, setTyped] = useState("");
  const close = () => {
    setHeir(null);
    setTyped("");
    remove.reset();
    onClose();
  };
  const remove = useMutation({
    mutationFn: () => api<{ deleted: string; projects_to: string; projects: string[] }>(`/users/${user?.id}/`, { method: "DELETE", body: heir ? { transfer_to: Number(heir) } : {} }),
    onSuccess: (r) => {
      notifyOk(r.projects.length ? `${r.deleted} deleted; ${r.projects.length} project(s) now ${r.projects_to}'s` : `${r.deleted} deleted`);
      qc.invalidateQueries({ queryKey: ["users"] });
      close();
    },
  });
  const owned = (user?.projects ?? []).filter((p) => p.owner);
  return (
    <Modal opened={user !== null} onClose={close} title={`Delete ${user?.username ?? ""}`}>
      <Stack>
        <Alert color="red" variant="light">
          The account is gone for good: they cannot sign in again, and their two-factor, notifications and access to shared projects go with it. What they did stays in the history, under their name. To
          stop someone only for a while, switch them off instead.
        </Alert>
        {owned.length > 0 && (
          <Select
            label={`Their projects (${owned.map((p) => p.name).join(", ")}) go to`}
            placeholder="You"
            data={people.filter((p) => p.id !== user?.id && p.is_active).map((p) => ({ value: String(p.id), label: p.username }))}
            value={heir}
            onChange={setHeir}
            clearable
          />
        )}
        <TextInput label={`Type ${user?.username ?? ""} to confirm`} value={typed} onChange={(e) => setTyped(e.currentTarget.value)} />
        {remove.error && (
          <Alert color="red" variant="light">
            {remove.error.message}
          </Alert>
        )}
        <Group justify="end">
          <Button variant="default" onClick={close}>
            Cancel
          </Button>
          <Button color="red" onClick={() => remove.mutate()} loading={remove.isPending} disabled={typed !== user?.username}>
            Delete
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function People() {
  const qc = useQueryClient();
  const users = useQuery({
    queryKey: ["users"],
    queryFn: () => api<Page<UserRow>>("/users/"),
  });
  const invites = useQuery({
    queryKey: ["invites"],
    queryFn: () => api<Page<Invite>>("/invites/"),
  });
  const [inviting, setInviting] = useState(false);
  const [resetting, setResetting] = useState<UserRow | null>(null);
  const [deleting, setDeleting] = useState<UserRow | null>(null);
  const update = useMutation({
    mutationFn: ({ id, ...body }: { id: number; role?: string; is_active?: boolean }) => patch<UserRow>(`/users/${id}/`, body),
    onSuccess: (u) => (notifyOk(`${u.username} updated`), qc.invalidateQueries({ queryKey: ["users"] })),
  });
  const revoke = useMutation({
    mutationFn: (id: number) => api(`/invites/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Invite revoked"), qc.invalidateQueries({ queryKey: ["invites"] })),
  });
  if (users.isLoading) return <Loading />;
  const open = (invites.data?.results ?? []).filter((i) => i.is_open);
  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm" c="dimmed">
          Admins see and manage everything. Operators see only their projects and the ones shared with them.
        </Text>
        <Button onClick={() => setInviting(true)}>Invite</Button>
      </Group>
      <InviteModal opened={inviting} onClose={() => setInviting(false)} />
      <ResetLinkModal user={resetting} onClose={() => setResetting(null)} />
      <DeleteUserModal user={deleting} people={users.data?.results ?? []} onClose={() => setDeleting(null)} />
      <Table.ScrollContainer minWidth={760}>
        <Table striped verticalSpacing="xs">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>User</Table.Th>
              <Table.Th>Role</Table.Th>
              <Table.Th>Projects</Table.Th>
              <Table.Th>2FA</Table.Th>
              <Table.Th>Last sign-in</Table.Th>
              <Table.Th>Active</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {(users.data?.results ?? []).map((u) => (
              <Table.Tr key={u.id}>
                <Table.Td>
                  <Text size="sm" fw={500}>
                    {u.username}
                  </Text>
                  {u.email && (
                    <Text size="xs" c="dimmed">
                      {u.email}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Select
                    size="xs"
                    w={120}
                    data={[
                      { value: "operator", label: "Operator" },
                      { value: "admin", label: "Admin" },
                    ]}
                    value={u.role}
                    allowDeselect={false}
                    onChange={(role) => role && role !== u.role && update.mutate({ id: u.id, role })}
                  />
                </Table.Td>
                <Table.Td>
                  {u.role === "admin" ? (
                    <Text size="xs" c="dimmed">
                      all
                    </Text>
                  ) : (
                    <Group gap={4}>
                      {u.projects.map((p) => (
                        <Badge key={p.id} size="sm" variant={p.owner ? "light" : "outline"} color="gray">
                          {p.name}
                        </Badge>
                      ))}
                    </Group>
                  )}
                </Table.Td>
                <Table.Td>
                  {u.otp_enabled ? <IconCheck size={16} color="var(--mantine-color-teal-6)" /> : <IconX size={16} color="var(--mantine-color-orange-6)" />}
                </Table.Td>
                <Table.Td>{u.last_login ? fmtDate(u.last_login) : "never"}</Table.Td>
                <Table.Td>
                  <Switch
                    checked={u.is_active}
                    onChange={(e) =>
                      update.mutate({
                        id: u.id,
                        is_active: e.currentTarget.checked,
                      })
                    }
                    aria-label={`${u.username} active`}
                  />
                </Table.Td>
                <Table.Td>
                  <Group gap={4} wrap="nowrap">
                    <Button size="compact-xs" variant="subtle" leftSection={<IconKey size={14} />} onClick={() => setResetting(u)} disabled={!u.is_active}>
                      Reset access
                    </Button>
                    <Button size="compact-xs" variant="subtle" color="red" leftSection={<IconTrash size={14} />} onClick={() => setDeleting(u)}>
                      Delete
                    </Button>
                  </Group>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {open.length > 0 && (
        <Card withBorder>
          <Text fw={600} mb="xs">
            Open invites
          </Text>
          <Stack gap="xs">
            {open.map((i) => (
              <Group key={i.id} justify="space-between">
                <Text size="sm">
                  {i.role} {i.email && `· ${i.email}`} · by {i.created_by} · expires {fmtDate(i.expires_at)}
                </Text>
                <Button size="compact-xs" variant="subtle" color="red" onClick={() => revoke.mutate(i.id)} loading={revoke.isPending && revoke.variables === i.id}>
                  Revoke
                </Button>
              </Group>
            ))}
          </Stack>
        </Card>
      )}
    </Stack>
  );
}

function Claude() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["claude-settings"],
    queryFn: () => api<ClaudeSettings>("/settings/claude/"),
  });
  const [key, setKey] = useState("");
  const set = (d: ClaudeSettings) => qc.setQueryData(["claude-settings"], d);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => put<ClaudeSettings>("/settings/claude/", body),
    onSuccess: (d) => (set(d), setKey(""), notifyOk("Saved")),
  });
  const check = useMutation({
    mutationFn: () => post<ClaudeSettings>("/settings/claude/check/"),
    onSuccess: set,
  });
  if (isLoading || !data) return <Loading />;
  const last = data.last_check;
  return (
    <Stack maw={620}>
      <Text size="sm" c="dimmed">
        The platform's key for the Claude API: site plans and articles are generated with it. Create one in the Claude Console (console.anthropic.com → API keys). It is
        stored encrypted and never shown again.
      </Text>
      <Card withBorder>
        <Stack>
          <Group justify="space-between">
            <Group gap="xs">
              <IconKey size={18} />
              <Text fw={600}>API key</Text>
            </Group>
            {data.has_key ? <Badge color="teal">{data.key_hint}</Badge> : <Badge color="gray">not set</Badge>}
          </Group>
          <Group align="end" wrap="nowrap">
            <PasswordInput
              label={data.has_key ? "Replace the key" : "Key"}
              placeholder="sk-ant-..."
              value={key}
              onChange={(e) => setKey(e.currentTarget.value)}
              style={{ flex: 1 }}
              autoComplete="off"
            />
            <Button onClick={() => save.mutate({ api_key: key })} disabled={!key.trim()} loading={save.isPending}>
              Save
            </Button>
          </Group>
          <Select
            label="Model"
            description="Used for site plans and articles"
            data={data.models}
            value={data.model}
            allowDeselect={false}
            onChange={(model) => model && save.mutate({ model })}
          />
          <Switch label="Generation enabled" checked={data.is_active} onChange={(e) => save.mutate({ is_active: e.currentTarget.checked })} />
          <Group>
            <Button variant="light" onClick={() => check.mutate()} disabled={!data.has_key} loading={check.isPending}>
              Check
            </Button>
            {data.has_key && (
              <Button variant="subtle" color="red" onClick={() => save.mutate({ remove_key: true })}>
                Remove key
              </Button>
            )}
          </Group>
          {last.checked_at && (
            <Alert color={last.ok ? "teal" : "red"} variant="light" icon={last.ok ? <IconCheck size={18} /> : <IconX size={18} />}>
              {last.ok ? `Works: ${last.display_name ?? last.model} is available to this key` : last.error} · {fmtDate(last.checked_at)}
            </Alert>
          )}
        </Stack>
      </Card>
    </Stack>
  );
}

function DataForSeo() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["dataforseo-settings"],
    queryFn: () => api<DataForSeoSettings>("/settings/dataforseo/"),
  });
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const set = (d: DataForSeoSettings) => qc.setQueryData(["dataforseo-settings"], d);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => put<DataForSeoSettings>("/settings/dataforseo/", body),
    onSuccess: (d) => (set(d), setPassword(""), notifyOk("Saved")),
  });
  const check = useMutation({
    mutationFn: () => post<DataForSeoSettings>("/settings/dataforseo/check/"),
    onSuccess: set,
  });
  if (isLoading || !data) return <Loading />;
  const last = data.last_check;
  return (
    <Stack maw={620}>
      <Text size="sm" c="dimmed">
        DataForSEO reads Google's results for the AI Generator's SEO: the top 10 per keyword, People also ask and search volumes. Use the API login and API password from
        app.dataforseo.com → API Access (not the account password). The password is stored encrypted and never shown again.
      </Text>
      <Card withBorder>
        <Stack>
          <Group justify="space-between">
            <Group gap="xs">
              <IconKey size={18} />
              <Text fw={600}>API access</Text>
            </Group>
            {data.has_key ? <Badge color="teal">{data.login}</Badge> : <Badge color="gray">not set</Badge>}
          </Group>
          <TextInput label="API login" placeholder="you@example.com" value={login} onChange={(e) => setLogin(e.currentTarget.value)} autoComplete="off" />
          <Group align="end" wrap="nowrap">
            <PasswordInput
              label={data.has_key ? "Replace the API password" : "API password"}
              value={password}
              onChange={(e) => setPassword(e.currentTarget.value)}
              style={{ flex: 1 }}
              autoComplete="off"
            />
            <Button onClick={() => save.mutate({ login, password })} disabled={!login.trim() || !password.trim()} loading={save.isPending}>
              Save
            </Button>
          </Group>
          <Switch label="SEO research enabled" checked={data.is_active} onChange={(e) => save.mutate({ is_active: e.currentTarget.checked })} />
          <Group>
            <Button variant="light" onClick={() => check.mutate()} disabled={!data.has_key} loading={check.isPending}>
              Check
            </Button>
            {data.has_key && (
              <Button variant="subtle" color="red" onClick={() => save.mutate({ remove_key: true })}>
                Remove
              </Button>
            )}
          </Group>
          {last.checked_at && (
            <Alert color={last.ok ? "teal" : "red"} variant="light" icon={last.ok ? <IconCheck size={18} /> : <IconX size={18} />}>
              {last.ok ? `Works: balance $${last.balance ?? "?"}` : last.error} · {fmtDate(last.checked_at)}
            </Alert>
          )}
        </Stack>
      </Card>
    </Stack>
  );
}

export default function SettingsPage() {
  return (
    <Stack>
      <Title order={2}>Settings</Title>
      <Tabs defaultValue="people" keepMounted={false}>
        <Tabs.List mb="md">
          <Tabs.Tab value="people">People</Tabs.Tab>
          <Tabs.Tab value="claude">Claude API</Tabs.Tab>
          <Tabs.Tab value="dataforseo">DataForSEO</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="people">
          <People />
        </Tabs.Panel>
        <Tabs.Panel value="claude">
          <Claude />
        </Tabs.Panel>
        <Tabs.Panel value="dataforseo">
          <DataForSeo />
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
