import { ActionIcon, Anchor, Badge, Button, Card, Checkbox, Group, Modal, MultiSelect, Select, SimpleGrid, Stack, Text, Textarea, TextInput, Title, Tooltip } from "@mantine/core";
import { IconArrowsExchange, IconShare, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, post, type Project } from "../api";
import { Loading, useMe, useProjects } from "../components/common";
import { notifyOk } from "../components/notify";
import { useCurrentProject } from "../components/project";

function NewProjectModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const create = useMutation({
    mutationFn: () => post<Project>("/projects/", { name, description }),
    onSuccess: (p) => {
      notifyOk(`Project ${p.name} created`);
      qc.invalidateQueries({ queryKey: ["projects"] });
      setName("");
      setDescription("");
      onClose();
    },
  });
  return (
    <Modal opened={opened} onClose={onClose} title="New project">
      <Stack>
        <TextInput label="Name" placeholder="Skincare PL" value={name} onChange={(e) => setName(e.currentTarget.value)} data-autofocus />
        <Textarea label="Description" autosize minRows={2} value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
        <Button onClick={() => create.mutate()} disabled={!name.trim()} loading={create.isPending}>
          Create
        </Button>
      </Stack>
    </Modal>
  );
}

function ShareModal({ project, onClose }: { project: Project; onClose: () => void }) {
  const qc = useQueryClient();
  const people = useQuery({
    queryKey: ["user-directory"],
    queryFn: () => api<{ id: number; username: string }[]>("/users/directory/"),
  });
  const current = project.members.map((m) => String(m.id));
  const [picked, setPicked] = useState<string[]>(current);
  const save = useMutation({
    mutationFn: async () => {
      for (const id of picked.filter((x) => !current.includes(x))) await post(`/projects/${project.id}/share/`, { user: Number(id) });
      for (const id of current.filter((x) => !picked.includes(x)))
        await post(`/projects/${project.id}/share/`, {
          user: Number(id),
          remove: true,
        });
    },
    onSuccess: () => {
      notifyOk("Access updated");
      qc.invalidateQueries({ queryKey: ["projects"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={`Share ${project.name}`}>
      <Stack>
        <Text size="sm" c="dimmed">
          People here see the project's domains and sites and work on them like you. Only you (the owner) and admins can share, rename or delete it.
        </Text>
        <MultiSelect
          label="People"
          searchable
          data={(people.data ?? []).filter((u) => u.id !== project.owner).map((u) => ({ value: String(u.id), label: u.username }))}
          value={picked}
          onChange={setPicked}
          nothingFoundMessage="Nobody else yet: an admin invites people in Settings"
        />
        <Button onClick={() => save.mutate()} loading={save.isPending}>
          Save
        </Button>
      </Stack>
    </Modal>
  );
}

function TransferModal({ project, onClose }: { project: Project; onClose: () => void }) {
  const qc = useQueryClient();
  const me = useMe().data;
  const people = useQuery({
    queryKey: ["user-directory"],
    queryFn: () => api<{ id: number; username: string }[]>("/users/directory/"),
  });
  const [heir, setHeir] = useState<string | null>(null);
  const [keep, setKeep] = useState(true);
  const mine = project.owner_name === me?.username;
  const transfer = useMutation({
    mutationFn: () => post<Project>(`/projects/${project.id}/transfer/`, { user: Number(heir), keep_access: keep }),
    onSuccess: (p) => {
      notifyOk(`${p.name} now belongs to ${p.owner_name}`);
      qc.invalidateQueries({ queryKey: ["projects"] });
      qc.invalidateQueries({ queryKey: ["domains"] });
      onClose();
    },
  });
  return (
    <Modal opened onClose={onClose} title={`Transfer ${project.name}`}>
      <Stack>
        <Text size="sm" c="dimmed">
          The new owner gets the project with its {project.domains} domains and {project.sites} sites, their jobs and notifications, and decides who else
          sees it. People it is shared with keep their access.
        </Text>
        <Select
          label="New owner"
          searchable
          data={(people.data ?? []).filter((u) => u.id !== project.owner).map((u) => ({ value: String(u.id), label: u.username }))}
          value={heir}
          onChange={setHeir}
          nothingFoundMessage="Nobody else yet: an admin invites people in Settings"
        />
        <Checkbox
          checked={keep}
          onChange={(e) => setKeep(e.currentTarget.checked)}
          label={mine ? "Keep my access as a member" : `${project.owner_name} keeps access as a member`}
        />
        <Button onClick={() => transfer.mutate()} disabled={!heir} loading={transfer.isPending}>
          Transfer
        </Button>
      </Stack>
    </Modal>
  );
}

export default function ProjectsPage() {
  const qc = useQueryClient();
  const { data, isLoading } = useProjects();
  const [creating, setCreating] = useState(false);
  const [sharing, setSharing] = useState<Project | null>(null);
  const [transferring, setTransferring] = useState<Project | null>(null);
  const current = useCurrentProject();
  const navigate = useNavigate();
  const open = (p: Project) => {
    current.setId(String(p.id));
    navigate("/sites");
  };
  const remove = useMutation({
    mutationFn: (p: Project) => api(`/projects/${p.id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Project deleted"), qc.invalidateQueries({ queryKey: ["projects"] })),
  });
  if (isLoading) return <Loading />;
  const projects = data?.results ?? [];
  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Projects</Title>
        <Button onClick={() => setCreating(true)}>New project</Button>
      </Group>
      <Text size="sm" c="dimmed">
        A project holds domains and their sites. You see the projects you created and the ones shared with you. Pick one in the header to work in
        it: Dashboard, Sites and Jobs then show only that project, and new domains and sites go into it.
      </Text>
      <NewProjectModal opened={creating} onClose={() => setCreating(false)} />
      {sharing && <ShareModal project={sharing} onClose={() => setSharing(null)} />}
      {transferring && <TransferModal project={transferring} onClose={() => setTransferring(null)} />}
      {projects.length === 0 ? (
        <Card withBorder>
          <Text size="sm">No projects yet. Create one, or just add a site: it goes into your default project.</Text>
        </Card>
      ) : (
        <SimpleGrid cols={{ base: 1, sm: 2, lg: 3 }}>
          {projects.map((p) => (
            <Card key={p.id} withBorder style={current.id === String(p.id) ? { borderColor: "var(--mantine-primary-color-filled)" } : undefined}>
              <Group justify="space-between" align="start" wrap="nowrap">
                <div>
                  <Anchor component="button" onClick={() => open(p)} fw={600}>
                    {p.name}
                  </Anchor>
                  {current.id === String(p.id) && (
                    <Badge size="xs" variant="light" ml={6}>
                      current
                    </Badge>
                  )}
                  <Text size="xs" c="dimmed">
                    owner {p.owner_name}
                  </Text>
                </div>
                {p.can_manage && (
                  <Group gap={4} wrap="nowrap">
                    <Tooltip label="Share">
                      <ActionIcon variant="subtle" onClick={() => setSharing(p)} aria-label={`Share ${p.name}`}>
                        <IconShare size={16} />
                      </ActionIcon>
                    </Tooltip>
                    <Tooltip label="Transfer to another owner">
                      <ActionIcon variant="subtle" onClick={() => setTransferring(p)} aria-label={`Transfer ${p.name}`}>
                        <IconArrowsExchange size={16} />
                      </ActionIcon>
                    </Tooltip>
                    <Tooltip label={p.domains ? "Move or delete its domains first" : "Delete"}>
                      <ActionIcon
                        variant="subtle"
                        color="red"
                        disabled={p.domains > 0}
                        loading={remove.isPending && remove.variables?.id === p.id}
                        onClick={() => remove.mutate(p)}
                        aria-label={`Delete ${p.name}`}
                      >
                        <IconTrash size={16} />
                      </ActionIcon>
                    </Tooltip>
                  </Group>
                )}
              </Group>
              {p.description && (
                <Text size="sm" mt="xs">
                  {p.description}
                </Text>
              )}
              <Group gap="xs" mt="sm">
                <Badge variant="light">{p.sites} sites</Badge>
                <Badge variant="light" color="gray">
                  {p.domains} domains
                </Badge>
                {p.members.map((m) => (
                  <Badge key={m.id} variant="outline" color="gray">
                    {m.username}
                  </Badge>
                ))}
              </Group>
            </Card>
          ))}
        </SimpleGrid>
      )}
    </Stack>
  );
}
