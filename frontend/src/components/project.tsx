import { Menu, ScrollArea, Text, TextInput, UnstyledButton } from "@mantine/core";
import { IconCheck, IconChevronDown, IconFolder, IconFolders, IconSearch, IconSettings } from "@tabler/icons-react";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { Project } from "../api";
import { useProjects } from "./common";

const STORAGE_KEY = "pbnify.project";

function stored(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

interface CurrentProject {
  /** The project the console is scoped to; null = all projects. */
  id: string | null;
  project: Project | null;
  setId: (id: string | null) => void;
}

const Ctx = createContext<CurrentProject>({ id: null, project: null, setId: () => {} });

/** The project picked in the header: Dashboard, Sites and Jobs show only it, new domains and sites go into it.
 * Remembered per browser; a project that is gone (deleted, access removed) falls back to all projects. */
export function ProjectProvider({ children }: { children: ReactNode }) {
  const projects = useProjects();
  const [id, setRaw] = useState<string | null>(stored);
  const setId = (next: string | null) => {
    setRaw(next);
    try {
      if (next) localStorage.setItem(STORAGE_KEY, next);
      else localStorage.removeItem(STORAGE_KEY);
    } catch {
      // storage blocked: the choice lasts until reload
    }
  };
  const list = projects.data?.results;
  const project = list?.find((p) => String(p.id) === id) ?? null;
  useEffect(() => {
    if (list && id && !project) setId(null);
  }, [list, id, project]);
  // Until the list loads, keep the stored id so the first queries are already scoped.
  return <Ctx.Provider value={{ id: list && !project ? null : id, project, setId }}>{children}</Ctx.Provider>;
}

export function useCurrentProject() {
  return useContext(Ctx);
}

/** Header control: shows the current project and switches it. */
export function ProjectSwitcher({ onPick }: { onPick?: () => void }) {
  const { id, project, setId } = useCurrentProject();
  const projects = useProjects().data?.results ?? [];
  const [q, setQ] = useState("");
  const shown = projects.filter((p) => p.name.toLowerCase().includes(q.trim().toLowerCase()));
  const pick = (next: string | null) => {
    setId(next);
    setQ("");
    onPick?.();
  };
  return (
    <Menu position="bottom-start" width={260} shadow="md" onClose={() => setQ("")}>
      <Menu.Target>
        <UnstyledButton className="pb-project-switch" aria-label="Current project">
          {project ? <IconFolder size={16} /> : <IconFolders size={16} />}
          <Text size="sm" fw={500} truncate maw={{ base: 120, sm: 180 }}>
            {project?.name ?? "All projects"}
          </Text>
          <IconChevronDown size={14} />
        </UnstyledButton>
      </Menu.Target>
      <Menu.Dropdown>
        {projects.length > 7 && (
          <TextInput
            size="xs"
            mb={4}
            placeholder="Find a project"
            leftSection={<IconSearch size={14} />}
            value={q}
            onChange={(e) => setQ(e.currentTarget.value)}
            onKeyDown={(e) => e.stopPropagation()}
            data-autofocus
          />
        )}
        <Menu.Item leftSection={<IconFolders size={16} />} rightSection={id === null && <IconCheck size={14} />} onClick={() => pick(null)}>
          All projects
        </Menu.Item>
        <Menu.Divider />
        <ScrollArea.Autosize mah={300}>
          {shown.map((p) => (
            <Menu.Item
              key={p.id}
              leftSection={<IconFolder size={16} />}
              rightSection={String(p.id) === id ? <IconCheck size={14} /> : <Text size="xs" c="dimmed">{p.sites}</Text>}
              onClick={() => pick(String(p.id))}
            >
              <Text size="sm" truncate>
                {p.name}
              </Text>
            </Menu.Item>
          ))}
          {shown.length === 0 && (
            <Text size="sm" c="dimmed" px="sm" py={6}>
              {projects.length ? "No match" : "No projects yet"}
            </Text>
          )}
        </ScrollArea.Autosize>
        <Menu.Divider />
        <Menu.Item component={Link} to="/projects" leftSection={<IconSettings size={16} />} onClick={onPick}>
          Manage projects
        </Menu.Item>
      </Menu.Dropdown>
    </Menu>
  );
}
