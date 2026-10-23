/** The catalogue of acceptors. Admins add, edit, check and deactivate them and say which operators may use one;
 * operators see the active ones open to them. */
import { ActionIcon, Alert, Anchor, Badge, Button, Group, Modal, MultiSelect, Select, Stack, Text, Textarea, TextInput, Tooltip } from "@mantine/core";
import { IconExternalLink, IconPencil, IconPlugConnected, IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { api, patch, post, type Acceptor } from "../../api";
import { QueryState } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";
import { notifyOk } from "../../components/notify";
import { useAcceptors, useInvalidate } from "./shared";

const EMPTY: Partial<Acceptor> = { name: "", target_url: "", topic: "", description: "", status: "active", allowed_users: [] };

function AcceptorModal({ acceptor, onClose }: { acceptor: Partial<Acceptor>; onClose: () => void }) {
  const invalidate = useInvalidate();
  const [form, setForm] = useState(acceptor);
  const set = <K extends keyof Acceptor>(k: K, v: Acceptor[K]) => setForm((f) => ({ ...f, [k]: v }));
  const users = useQuery({ queryKey: ["users-directory"], queryFn: () => api<{ id: number; username: string }[]>("/users/directory/") });
  const save = useMutation({
    mutationFn: () => (form.id ? patch(`/link-placement/acceptors/${form.id}/`, form) : post("/link-placement/acceptors/", form)),
    onSuccess: () => (notifyOk("Acceptor saved"), invalidate(), onClose()),
  });
  return (
    <Modal opened onClose={onClose} title={form.id ? `Acceptor: ${acceptor.name}` : "New acceptor"} size="lg">
      <Stack>
        <TextInput label="Name" value={form.name} onChange={(e) => set("name", e.currentTarget.value)} required />
        <TextInput
          label="Target URL"
          description="http(s) on a public host; the domain is taken from it"
          placeholder="https://example.com/page/"
          value={form.target_url}
          onChange={(e) => set("target_url", e.currentTarget.value)}
          required
        />
        <TextInput label="Topic" value={form.topic} onChange={(e) => set("topic", e.currentTarget.value)} />
        <Textarea
          label="Description"
          description="What is there: Claude writes the text from it and states nothing beyond it"
          autosize
          minRows={3}
          value={form.description}
          onChange={(e) => set("description", e.currentTarget.value)}
        />
        <Select label="Status" data={[{ value: "active", label: "Active" }, { value: "inactive", label: "Inactive" }]} value={form.status} allowDeselect={false} onChange={(v) => set("status", (v ?? "active") as Acceptor["status"])} />
        <MultiSelect
          label="Operators who may use it"
          description="Empty: every operator"
          data={(users.data ?? []).map((u) => ({ value: String(u.id), label: u.username }))}
          value={(form.allowed_users ?? []).map(String)}
          onChange={(v) => set("allowed_users", v.map(Number))}
          searchable
          clearable
        />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!form.name?.trim() || !form.target_url?.trim()}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

export default function AcceptorsTab({ isAdmin }: { isAdmin: boolean }) {
  const acceptors = useAcceptors();
  const invalidate = useInvalidate();
  const [editing, setEditing] = useState<Partial<Acceptor> | null>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const toggle = useMutation({
    mutationFn: (a: Acceptor) => patch(`/link-placement/acceptors/${a.id}/`, { status: a.status === "active" ? "inactive" : "active" }),
    onSuccess: invalidate,
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/link-placement/acceptors/${id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Acceptor deleted"), invalidate()),
  });
  const check = useMutation({
    mutationFn: (id: number) => post<{ ok: boolean; status?: number; detail?: string; final_url?: string }>(`/link-placement/acceptors/${id}/check/`),
    onSuccess: (r) => notifyOk(r.ok ? `Answers: HTTP ${r.status}${r.final_url ? ` at ${r.final_url}` : ""}` : `Does not answer: ${r.detail ?? `HTTP ${r.status}`}`),
  });
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (acceptors.data ?? []).filter(
      (a) => (!status || a.status === status) && (!needle || [a.name, a.target_url, a.topic].some((v) => v.toLowerCase().includes(needle))),
    );
  }, [acceptors.data, q, status]);
  if (!acceptors.data) return <QueryState query={acceptors} what="the acceptors" />;
  const columns: Column<Acceptor>[] = [
    { key: "name", label: "Name", value: (a) => a.name, sortable: true },
    {
      key: "url",
      label: "Target URL",
      value: (a) => a.target_url,
      render: (a) => (
        <Anchor href={a.target_url} target="_blank" rel="noreferrer noopener" size="sm">
          {a.target_url} <IconExternalLink size={12} />
        </Anchor>
      ),
    },
    { key: "domain", label: "Domain", value: (a) => a.domain, sortable: true },
    { key: "topic", label: "Topic", value: (a) => a.topic, sortable: true },
    {
      key: "status",
      label: "Status",
      value: (a) => a.status,
      sortable: true,
      render: (a) => (
        <Badge variant="light" color={a.status === "active" ? "teal" : "gray"} radius="sm">
          {a.status}
        </Badge>
      ),
    },
    { key: "placements", label: "Placements", value: (a) => a.placement_count, align: "right", sortable: true },
    { key: "live", label: "Live", value: (a) => a.live_count, align: "right", sortable: true },
  ];
  if (isAdmin)
    columns.push({
      key: "actions",
      label: "",
      csv: false,
      value: () => "",
      render: (a) => (
        <Group gap={4} wrap="nowrap" justify="end">
          <Tooltip label="Check that it answers">
            <ActionIcon variant="subtle" onClick={() => check.mutate(a.id)} loading={check.isPending && check.variables === a.id} aria-label="Check">
              <IconPlugConnected size={16} />
            </ActionIcon>
          </Tooltip>
          <Button size="compact-xs" variant="subtle" color={a.status === "active" ? "gray" : "teal"} onClick={() => toggle.mutate(a)}>
            {a.status === "active" ? "Deactivate" : "Activate"}
          </Button>
          <ActionIcon variant="subtle" onClick={() => setEditing(a)} aria-label="Edit">
            <IconPencil size={16} />
          </ActionIcon>
          <Tooltip label={a.placement_count ? "Has placements: deactivate instead" : "Delete"}>
            <ActionIcon variant="subtle" color="red" disabled={a.placement_count > 0} onClick={() => confirm(`Delete ${a.name}?`) && remove.mutate(a.id)} aria-label="Delete">
              <IconTrash size={16} />
            </ActionIcon>
          </Tooltip>
        </Group>
      ),
    });
  return (
    <Stack>
      <Text size="sm" c="dimmed" maw={760}>
        {isAdmin
          ? "The target URLs placements may link to. Operators pick from the active ones they are allowed to use and never type a URL themselves."
          : "The acceptors you may link to. Ask an admin to add one."}
      </Text>
      {editing && <AcceptorModal acceptor={editing} onClose={() => setEditing(null)} />}
      {acceptors.data.length === 0 ? (
        <Alert variant="light" color="gray">
          No acceptors yet.{" "}
          {isAdmin && (
            <Anchor component="button" size="sm" onClick={() => setEditing(EMPTY)}>
              Add the first one
            </Anchor>
          )}
        </Alert>
      ) : (
        <DataTable
          rows={rows}
          columns={columns}
          rowKey={(a) => a.id}
          exportName="acceptors"
          initialSort={{ key: "name", desc: false }}
          toolbar={
            <Group>
              <TextInput size="xs" placeholder="Search name, URL, topic" value={q} onChange={(e) => setQ(e.currentTarget.value)} w={240} />
              <Select size="xs" placeholder="Any status" data={[{ value: "active", label: "Active" }, { value: "inactive", label: "Inactive" }]} value={status} onChange={setStatus} clearable w={140} />
              {isAdmin && (
                <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => setEditing(EMPTY)}>
                  Add acceptor
                </Button>
              )}
            </Group>
          }
        />
      )}
    </Stack>
  );
}
