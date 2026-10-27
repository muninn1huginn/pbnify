/** Page templates (apps/visualeditor/templates.py) in the Page Manager: the page open, as saved, kept as a template;
 * a template applied to it (what it changes first: its blocks for the page's, the title and description kept), or a
 * new page made of one (the New dialog). Applying makes the page's next revision: History restores the one before. */
import { ActionIcon, Alert, Badge, Button, Group, List, Modal, ScrollArea, Stack, Text, TextInput, Tooltip } from "@mantine/core";
import { IconTemplate, IconTrash } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { type PageTemplate, type TemplatePreview, visualApi } from "./api";

const SAVE_FIRST = "Save this page first: a template is made of the page as saved";
const errorOf = (e: unknown) => (e instanceof Error ? e.message : String(e));
const notify = (color: "teal" | "red", message: string) => notifications.show({ color, message, position: "bottom-right" });

export const useTemplates = (site: number) => useQuery({ queryKey: ["visual", site, "templates"], queryFn: () => visualApi.templates(site) });

export default function Templates({ site, path, revision, dirty }: { site: number; path: string; revision: number | undefined; dirty: boolean }) {
  const qc = useQueryClient();
  const list = useTemplates(site);
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [preview, setPreview] = useState<TemplatePreview | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["visual", site, "templates"] });
  const save = useMutation({
    mutationFn: () => visualApi.saveTemplate(site, path, name, description, revision!),
    onSuccess: (t) => (setSaving(false), setName(""), setDescription(""), refresh(), notify("teal", `«${t.name}» is a template of the site now`)),
    onError: (e) => notify("red", errorOf(e)),
  });
  const remove = useMutation({
    mutationFn: (t: PageTemplate) => visualApi.deleteTemplate(site, t.id),
    onSuccess: () => (refresh(), notify("teal", "The template is deleted; pages made of it stay as they are")),
    onError: (e) => notify("red", errorOf(e)),
  });
  const check = useMutation({
    mutationFn: (t: PageTemplate) => visualApi.previewTemplate(site, path, t.id, revision!),
    onSuccess: setPreview,
    onError: (e) => notify("red", errorOf(e)),
  });
  const apply = useMutation({
    mutationFn: (t: PageTemplate) => visualApi.applyTemplate(site, path, t.id, revision!),
    onSuccess: () => {
      setPreview(null);
      qc.invalidateQueries({ queryKey: ["visual", site, "page", path] });
      qc.invalidateQueries({ queryKey: ["visual", site, "pages"] });
      notify("teal", "The page is made of the template now (its next revision: History has the one before)");
    },
    onError: (e) => notify("red", errorOf(e)),
  });
  const blocked = dirty || revision === undefined;
  const removed = preview?.changes.filter((c) => c.kind === "removed") ?? [];
  const added = preview?.changes.filter((c) => c.kind === "added") ?? [];

  return (
    <Stack gap={4} mt="sm">
      <Group justify="space-between" px={6} wrap="nowrap">
        <Text size="xs" fw={600} c="dimmed">
          Templates
        </Text>
        <Tooltip label={blocked ? SAVE_FIRST : "Keep this page's blocks to start or remake pages with"}>
          <Button size="compact-xs" variant="subtle" leftSection={<IconTemplate size={12} />} disabled={blocked} onClick={() => setSaving(true)}>
            Save this page as one…
          </Button>
        </Tooltip>
      </Group>
      {!list.data?.templates.length && (
        <Text size="xs" c="dimmed" px={6}>
          None yet.
        </Text>
      )}
      {list.data?.templates.map((t) => (
        <Group key={t.id} gap={4} wrap="nowrap" px={6} data-testid={`template-${t.id}`}>
          <Stack gap={0} style={{ flex: 1, minWidth: 0 }}>
            <Text size="sm" truncate title={t.description || t.name}>
              {t.name}
            </Text>
            <Text size="xs" c="dimmed" truncate>
              {t.blocks} block(s) · from {t.source}
            </Text>
          </Stack>
          <Tooltip label={blocked ? SAVE_FIRST : "Its blocks in place of this page's: see what changes first"}>
            <Button size="compact-xs" variant="default" disabled={blocked} loading={check.isPending && check.variables?.id === t.id} onClick={() => check.mutate(t)}>
              Apply…
            </Button>
          </Tooltip>
          <ActionIcon size="sm" variant="subtle" color="red" aria-label={`Delete the template ${t.name}`} onClick={() => window.confirm(`Delete the template «${t.name}»?`) && remove.mutate(t)}>
            <IconTrash size={12} />
          </ActionIcon>
        </Group>
      ))}

      <Modal opened={saving} onClose={() => setSaving(false)} title="Save the page as a template" zIndex={400}>
        <Stack gap="xs">
          <TextInput label="Name" data-autofocus value={name} onChange={(e) => setName(e.currentTarget.value)} />
          <TextInput label="Description" value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
          <Text size="xs" c="dimmed">
            Its blocks as saved, with their styles, images and components; not its title or description.
          </Text>
          <Button size="xs" disabled={!name.trim()} loading={save.isPending} onClick={() => save.mutate()}>
            Save
          </Button>
        </Stack>
      </Modal>

      <Modal opened={!!preview} onClose={() => setPreview(null)} title={preview ? `Apply «${preview.template.name}» to ${path}` : ""} size="lg" zIndex={400}>
        {preview && (
          <Stack gap="xs">
            <Text size="sm">
              The page&apos;s {preview.removed} block(s) give way to the template&apos;s {preview.added}; its title, description and summary stay. It becomes the page&apos;s next revision, published with
              the next release.
            </Text>
            {!!preview.notes.length && (
              <Alert color="yellow" variant="light" p={6}>
                <List size="xs">
                  {preview.notes.map((n) => (
                    <List.Item key={n}>{n}</List.Item>
                  ))}
                </List>
              </Alert>
            )}
            <ScrollArea.Autosize mah={360}>
              <Group align="flex-start" grow>
                {[
                  ["Goes", removed, "red"],
                  ["Comes", added, "teal"],
                ].map(([label, items, color]) => (
                  <Stack key={label as string} gap={2}>
                    <Text size="xs" fw={600}>
                      {label as string}
                    </Text>
                    {(items as typeof removed).map((c) => (
                      <Group key={`${label}-${c.block}`} gap={4} wrap="nowrap">
                        <Badge size="xs" variant="light" color={color as string}>
                          {c.type}
                        </Badge>
                        <Text size="xs" truncate>
                          {c.kind === "removed" ? c.before : c.after}
                        </Text>
                      </Group>
                    ))}
                  </Stack>
                ))}
              </Group>
            </ScrollArea.Autosize>
            <Button size="xs" loading={apply.isPending} onClick={() => apply.mutate(preview.template)}>
              Apply to this page
            </Button>
          </Stack>
        )}
      </Modal>
    </Stack>
  );
}
