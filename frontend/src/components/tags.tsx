/** Tags on domains and their sites: the badges, the filter, bulk tagging, one site's editor and the admin's list. */
import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  ColorSwatch,
  Group,
  Menu,
  Modal,
  MultiSelect,
  Stack,
  Table,
  TagsInput,
  Text,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { IconPencil, IconTag, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, patch, post, TAG_COLORS, type Tag, type TagRow } from "../api";
import { notifyOk } from "./notify";

/** The "tags" filter's value for domains with none (GET /domains/?tags=none). */
export const UNTAGGED = "none";

export function useTags() {
  return useQuery({
    queryKey: ["tags"],
    queryFn: () => api<TagRow[]>("/tags/"),
    staleTime: 30_000,
  });
}

/** After tags change: every list that shows them. */
function useTagsChanged() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ["tags"] });
    qc.invalidateQueries({ queryKey: ["domains"] });
    qc.invalidateQueries({ queryKey: ["site"] });
  };
}

/** POST /domains/tag/: names to add (a new name becomes a tag), tag ids to take off. */
function useTagDomains(onDone?: () => void) {
  const changed = useTagsChanged();
  return useMutation({
    mutationFn: (body: { ids: number[]; add?: string[]; remove?: number[] }) =>
      post<{ domains: number }>("/domains/tag/", body),
    onSuccess: () => {
      changed();
      onDone?.();
    },
  });
}

export function TagBadges({
  tags,
  onPick,
}: {
  tags: Tag[];
  onPick?: (tag: Tag) => void;
}) {
  if (!tags.length) return null;
  return (
    <Group gap={4} wrap="wrap">
      {tags.map((t) => (
        <Badge
          key={t.id}
          size="xs"
          variant="light"
          color={t.color}
          style={
            onPick
              ? { cursor: "pointer", textTransform: "none" }
              : { textTransform: "none" }
          }
          onClick={onPick ? () => onPick(t) : undefined}
          title={onPick ? `Only ${t.name}` : undefined}
        >
          {t.name}
        </Badge>
      ))}
    </Group>
  );
}

/** Any of the tags picked, or "Untagged" alone. `value` is the URL form: comma-separated ids, or UNTAGGED. */
export function TagFilter({
  value,
  onChange,
  w = 200,
}: {
  value: string;
  onChange: (value: string | null) => void;
  w?: number;
}) {
  const tags = useTags();
  const picked = value ? value.split(",") : [];
  return (
    <MultiSelect
      placeholder={picked.length ? undefined : "Tags"}
      clearable
      searchable
      w={w}
      data={[
        { value: UNTAGGED, label: "Untagged" },
        ...(tags.data ?? []).map((t) => ({
          value: String(t.id),
          label: `${t.name} (${t.count})`,
        })),
      ]}
      value={picked}
      onChange={(next) => {
        // "Untagged" and real tags exclude each other: the last one picked wins
        const last = next[next.length - 1];
        const clean =
          last === UNTAGGED ? [UNTAGGED] : next.filter((v) => v !== UNTAGGED);
        onChange(clean.length ? clean.join(",") : null);
      }}
      comboboxProps={{ withinPortal: true }}
    />
  );
}

/** Add tags to, or take tags off, the domains selected (and so their sites). */
export function BulkTagsModal({
  opened,
  onClose,
  ids,
}: {
  opened: boolean;
  onClose: () => void;
  ids: number[];
}) {
  const tags = useTags();
  const [add, setAdd] = useState<string[]>([]);
  const [remove, setRemove] = useState<string[]>([]);
  const close = () => {
    setAdd([]);
    setRemove([]);
    tagging.reset();
    onClose();
  };
  const tagging = useTagDomains(() => {
    notifyOk(`Tags updated on ${ids.length}`);
    close();
  });
  return (
    <Modal
      opened={opened}
      onClose={close}
      title={`Tags of ${ids.length} selected`}
    >
      <Stack>
        <TagsInput
          label="Add"
          description="Pick a tag or type a new one and press Enter"
          data={(tags.data ?? []).map((t) => t.name)}
          value={add}
          onChange={setAdd}
          clearable
          data-autofocus
        />
        <MultiSelect
          label="Take off"
          data={(tags.data ?? []).map((t) => ({
            value: String(t.id),
            label: t.name,
          }))}
          value={remove}
          onChange={setRemove}
          searchable
          clearable
        />
        {tagging.error && (
          <Alert color="red" variant="light">
            {tagging.error.message}
          </Alert>
        )}
        <Group justify="end">
          <Button variant="default" onClick={close}>
            Cancel
          </Button>
          <Button
            onClick={() =>
              tagging.mutate({ ids, add, remove: remove.map(Number) })
            }
            disabled={!add.length && !remove.length}
            loading={tagging.isPending}
          >
            Apply
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** One domain's tags (a site's page): the badges and an editor in place. */
export function TagEditor({
  domainId,
  tags,
}: {
  domainId: number;
  tags: Tag[];
}) {
  const all = useTags();
  const [editing, setEditing] = useState(false);
  const [names, setNames] = useState<string[]>([]);
  const tagging = useTagDomains(() => setEditing(false));
  const save = () => {
    const now = new Set(names.map((n) => n.toLowerCase()));
    const before = new Set(tags.map((t) => t.name.toLowerCase()));
    tagging.mutate({
      ids: [domainId],
      add: names.filter((n) => !before.has(n.toLowerCase())),
      remove: tags
        .filter((t) => !now.has(t.name.toLowerCase()))
        .map((t) => t.id),
    });
  };
  if (!editing)
    return (
      <Group gap={6}>
        <TagBadges tags={tags} />
        <Button
          size="compact-xs"
          variant="subtle"
          color="gray"
          leftSection={<IconTag size={13} />}
          onClick={() => {
            setNames(tags.map((t) => t.name));
            setEditing(true);
          }}
        >
          {tags.length ? "Edit tags" : "Add tags"}
        </Button>
      </Group>
    );
  return (
    <Group gap={6} align="flex-start">
      <TagsInput
        size="xs"
        w={360}
        placeholder="Pick or type a tag, Enter"
        data={(all.data ?? []).map((t) => t.name)}
        value={names}
        onChange={setNames}
        error={tagging.error?.message}
        autoFocus
      />
      <Button size="xs" onClick={save} loading={tagging.isPending}>
        Save
      </Button>
      <Button size="xs" variant="default" onClick={() => setEditing(false)}>
        Cancel
      </Button>
    </Group>
  );
}

function ColorPicker({
  value,
  onChange,
}: {
  value: string;
  onChange: (color: string) => void;
}) {
  return (
    <Menu shadow="md" withinPortal>
      <Menu.Target>
        <ActionIcon variant="subtle" aria-label="Colour">
          <ColorSwatch color={`var(--mantine-color-${value}-6)`} size={16} />
        </ActionIcon>
      </Menu.Target>
      <Menu.Dropdown>
        <Group gap={6} p={4} maw={180}>
          {TAG_COLORS.map((c) => (
            <ColorSwatch
              key={c}
              component="button"
              color={`var(--mantine-color-${c}-6)`}
              size={20}
              onClick={() => onChange(c)}
              aria-label={c}
              style={{ cursor: "pointer" }}
            />
          ))}
        </Group>
      </Menu.Dropdown>
    </Menu>
  );
}

function TagRowEdit({ tag }: { tag: TagRow }) {
  const changed = useTagsChanged();
  const [name, setName] = useState<string | null>(null);
  const update = useMutation({
    mutationFn: (body: Partial<Tag>) => patch<Tag>(`/tags/${tag.id}/`, body),
    onSuccess: () => (setName(null), changed()),
  });
  const remove = useMutation({
    mutationFn: () => api(`/tags/${tag.id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk(`Tag ${tag.name} deleted`), changed()),
  });
  return (
    <Table.Tr>
      <Table.Td w={40}>
        <ColorPicker
          value={tag.color}
          onChange={(color) => update.mutate({ color })}
        />
      </Table.Td>
      <Table.Td>
        {name === null ? (
          <Group gap={4} wrap="nowrap">
            <Text size="sm">{tag.name}</Text>
            <ActionIcon
              size="sm"
              variant="subtle"
              color="gray"
              onClick={() => setName(tag.name)}
              aria-label={`Rename ${tag.name}`}
            >
              <IconPencil size={14} />
            </ActionIcon>
          </Group>
        ) : (
          <TextInput
            size="xs"
            value={name}
            onChange={(e) => setName(e.currentTarget.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") update.mutate({ name });
              if (e.key === "Escape") setName(null);
            }}
            onBlur={() =>
              name.trim() && name !== tag.name
                ? update.mutate({ name })
                : setName(null)
            }
            error={update.error?.message}
            autoFocus
          />
        )}
      </Table.Td>
      <Table.Td ta="right" style={{ fontVariantNumeric: "tabular-nums" }}>
        {tag.count}
      </Table.Td>
      <Table.Td w={40}>
        <Tooltip
          label={tag.count ? `Takes it off ${tag.count} domain(s)` : "Delete"}
          withArrow
        >
          <ActionIcon
            variant="subtle"
            color="red"
            loading={remove.isPending}
            onClick={() =>
              (tag.count === 0 ||
                confirm(
                  `Delete the tag ${tag.name}? It comes off ${tag.count} domain(s).`,
                )) &&
              remove.mutate()
            }
            aria-label={`Delete ${tag.name}`}
          >
            <IconTrash size={15} />
          </ActionIcon>
        </Tooltip>
      </Table.Td>
    </Table.Tr>
  );
}

/** Admins: rename, recolour and delete tags, for everyone. */
export function ManageTagsModal({
  opened,
  onClose,
}: {
  opened: boolean;
  onClose: () => void;
}) {
  const tags = useTags();
  return (
    <Modal opened={opened} onClose={onClose} title="Tags" size="md">
      {tags.data?.length ? (
        <Table verticalSpacing={4}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th />
              <Table.Th>Name</Table.Th>
              <Table.Th ta="right">Domains</Table.Th>
              <Table.Th />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {tags.data.map((t) => (
              <TagRowEdit key={t.id} tag={t} />
            ))}
          </Table.Tbody>
        </Table>
      ) : (
        <Text size="sm" c="dimmed">
          No tags yet: select sites and press Tags to add some.
        </Text>
      )}
    </Modal>
  );
}
