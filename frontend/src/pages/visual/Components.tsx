/** Reusable components (apps/visualeditor/components.py): a master kept once for the site, instances on its pages.
 * An instance is a block like any other; what it changed against its master is its overrides, kept when the master
 * changes. A change of the master is for every page that has it, so it is shown first (the pages, each instance's
 * kept overrides and what changes) and applied on purpose; an earlier version comes back the same way. Variants: a
 * master per variant; properties: what an instance may have of its own (a section's blocks are its slot). */
import { Alert, Badge, Button, Checkbox, Group, Menu, Modal, ScrollArea, Select, Stack, Table, Text, TextInput, Tooltip } from "@mantine/core";
import { IconComponents, IconDots, IconPlus } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ago, Loading } from "../../components/common";
import { type Block, type Component, type Impact, type InstanceInfo, type PageDoc, visualApi } from "./api";
import { newId } from "./style";

const notifyOk = (message: string) => notifications.show({ color: "teal", message, position: "bottom-right" });
const notifyError = (e: unknown) =>
  notifications.show({
    color: "red",
    title: "Error",
    message: e instanceof Error ? e.message : String(e),
    position: "bottom-right",
  });
const SAVE_FIRST = "Save the page first: this works on the page as saved";

const DEFAULT = "default";
const KINDS: Record<string, string> = { text: "Text", choice: "Level", list: "Items", faq: "Questions", tabs: "Tabs", links: "Links", link: "Link", style: "Style (every breakpoint)", slot: "Its blocks (a slot)" };

/** The properties the component keeps its own (locked in the Inspector), for an instance of it. */
export const lockedOf = (c: Component | undefined) => new Set((c?.properties ?? []).filter((p) => !p.open).map((p) => p.name));

/** A variant's master as an instance on this page: new ids (or `keep`'s, a section's blocks by place), marked. */
export function materialize(c: Component, taken: Set<string>, keep?: Block, variant: string = DEFAULT): Block {
  const fresh = () => {
    const id = newId(taken);
    taken.add(id);
    return id;
  };
  const master = structuredClone(c.variants[variant] ?? c.block) as Block;
  const out: Block = {
    ...master,
    id: keep?.id ?? fresh(),
    component: variant === DEFAULT ? { ref: c.ref, version: c.version } : { ref: c.ref, version: c.version, variant },
  };
  if (master.children)
    out.children = master.children.map((x, j) => ({
      ...x,
      id: keep?.children?.[j]?.id ?? fresh(),
    }));
  return out;
}

export const useComponents = (site: number) =>
  useQuery({
    queryKey: ["visual", site, "components"],
    queryFn: () => visualApi.components(site),
  });

function label(key: string) {
  return key.startsWith("style.") ? `style (${key.slice(6)})` : key;
}

function ImpactModal({ impact, title, applying, onApply, onClose }: { impact: Impact | null; title: string; applying: boolean; onApply: () => void; onClose: () => void }) {
  return (
    <Modal opened={!!impact} onClose={onClose} title={title} size="lg" zIndex={400}>
      {impact && (
        <Stack gap="sm">
          <Text size="sm">
            {impact.instances} instance(s) on {impact.pages.length} page(s) get version {impact.version} of «{impact.name}». Each page becomes its next revision; what an instance overrides stays its
            own. The site&apos;s release is approved again before it goes live.
          </Text>
          {!!impact.holders?.length && (
            <Text size="sm">
              It is inside {impact.holders.map((h) => `«${h}»`).join(", ")}: {impact.holders.length > 1 ? "they get" : "it gets"} its next version with it, on every page too.
            </Text>
          )}
          {impact.blocked && (
            <Alert color="red" variant="light" p={6}>
              <Text size="sm">A page&apos;s checks refuse what this makes of it (below): nothing can be applied.</Text>
            </Alert>
          )}
          <ScrollArea.Autosize mah={420}>
            <Stack gap="xs">
              {impact.pages.map((p) => (
                <Stack
                  key={p.path}
                  gap={4}
                  p={6}
                  style={{
                    border: "1px solid var(--mantine-color-default-border)",
                    borderRadius: 4,
                  }}
                  data-testid="impact-page"
                >
                  <Text size="sm" fw={600}>
                    {p.path}
                  </Text>
                  {p.problems.map((x) => (
                    <Text key={x} size="xs" c="red">
                      {x}
                    </Text>
                  ))}
                  {p.instances.map((i) => (
                    <Stack key={i.block} gap={2}>
                      <Group gap={4}>
                        <Text size="xs" c="dimmed">
                          {i.block}
                        </Text>
                        {i.kept.length ? (
                          i.kept.map((k) => (
                            <Badge key={k} size="xs" variant="light" color="grape">
                              kept: {label(k)}
                            </Badge>
                          ))
                        ) : (
                          <Badge size="xs" variant="light" color="gray">
                            no overrides
                          </Badge>
                        )}
                      </Group>
                      {i.changes.length ? (
                        <Table fz="xs" withRowBorders={false} verticalSpacing={2}>
                          <Table.Tbody>
                            {i.changes.map((ch) => (
                              <Table.Tr key={ch.key}>
                                <Table.Td w={110}>{label(ch.key)}</Table.Td>
                                <Table.Td c="dimmed" style={{ wordBreak: "break-word" }}>
                                  {String(ch.before ?? "—")}
                                </Table.Td>
                                <Table.Td w={16}>→</Table.Td>
                                <Table.Td style={{ wordBreak: "break-word" }}>{String(ch.after ?? "—")}</Table.Td>
                              </Table.Tr>
                            ))}
                          </Table.Tbody>
                        </Table>
                      ) : (
                        <Text size="xs" c="dimmed">
                          Looks the same: only its version changes
                        </Text>
                      )}
                    </Stack>
                  ))}
                </Stack>
              ))}
            </Stack>
          </ScrollArea.Autosize>
          <Group justify="flex-end">
            <Button variant="default" size="xs" onClick={onClose}>
              Cancel
            </Button>
            <Button size="xs" disabled={impact.blocked} loading={applying} onClick={onApply}>
              Apply to {impact.pages.length} page(s)
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

/** Above the Inspector: the selected block as an instance (its component, overrides, update, reset, detach), or
 * the way to make it a component. */
export function InstanceBox({
  site,
  path,
  block,
  info,
  inInstance,
  taken,
  dirty,
  revision,
  onBlock,
  onSaved,
}: {
  site: number;
  /** the page's ids: a block the master has more of gets a new one */
  taken: Set<string>;
  path: string;
  block: Block;
  info: InstanceInfo | undefined;
  /** the block is inside a section that is an instance whose blocks are its master's (the slot locked) */
  inInstance: boolean;
  dirty: boolean;
  revision: number;
  onBlock: (b: Block, group: string) => void;
  onSaved: (p: PageDoc) => void;
}) {
  const qc = useQueryClient();
  const list = useComponents(site);
  const [impact, setImpact] = useState<Impact | null>(null);
  const [making, setMaking] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["visual", site, "components"] });
  const make = useMutation({
    mutationFn: () => visualApi.makeComponent(site, path, block.id, name, description, revision),
    onSuccess: (r) => (setMaking(false), refresh(), onSaved(r.page), notifyOk("A component now: insert it on other pages from Components")),
    onError: notifyError,
  });
  const preview = useMutation({
    mutationFn: () => visualApi.pushImpact(site, block.component!.ref, path, block.id, revision),
    onSuccess: setImpact,
    onError: notifyError,
  });
  const push = useMutation({
    mutationFn: () => visualApi.push(site, block.component!.ref, path, block.id, revision),
    onSuccess: (r) => (setImpact(null), refresh(), onSaved(r.page), notifyOk(`Component updated to version ${r.version} on ${r.pages} page(s)`)),
    onError: notifyError,
  });
  const variant = useMutation({
    mutationFn: (name: string) => visualApi.addVariant(site, block.component!.ref, path, block.id, name, revision),
    onSuccess: (r) => (refresh(), onSaved(r.page), notifyOk("A new variant: this instance is of it now; the others did not change")),
    onError: notifyError,
  });
  const sync = useMutation({
    mutationFn: () => visualApi.sync(site, block.component!.ref),
    onSuccess: (r) => (refresh(), qc.invalidateQueries({ queryKey: ["visual", site, "page", path] }), notifyOk(`Brought to the current version on ${r.pages} page(s)`)),
    onError: notifyError,
  });

  if (inInstance)
    return (
      <Text size="xs" c="dimmed" p="xs">
        This block is part of a component&apos;s section whose blocks are the component&apos;s own: select the section to work with the component. Open its slot (the section&apos;s blocks) in the
        component&apos;s properties to change them here.
      </Text>
    );
  if (!block.component)
    return (
      <Group
        p="xs"
        gap="xs"
        style={{
          borderBottom: "1px solid var(--mantine-color-default-border)",
        }}
      >
        <Tooltip label={dirty ? SAVE_FIRST : "Keep this block once for the site and use it on any page"}>
          <Button size="compact-xs" variant="light" leftSection={<IconComponents size={14} />} disabled={dirty} onClick={() => setMaking(true)}>
            Make a component…
          </Button>
        </Tooltip>
        <Modal opened={making} onClose={() => setMaking(false)} title="New component" zIndex={400}>
          <Stack gap="xs">
            <TextInput label="Name" value={name} onChange={(e) => setName(e.currentTarget.value)} data-autofocus />
            <TextInput label="Description" value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
            <Button size="xs" disabled={!name.trim()} loading={make.isPending} onClick={() => make.mutate()}>
              Create from this block
            </Button>
          </Stack>
        </Modal>
      </Group>
    );

  const comp = list.data?.components.find((c) => c.ref === block.component!.ref);
  const stale = !!info?.stale;
  const mine = block.component.variant ?? DEFAULT;
  const variants = comp ? Object.keys(comp.variants) : [];
  return (
    <Stack
      gap={6}
      p="xs"
      style={{
        borderBottom: "1px solid var(--mantine-color-default-border)",
        background: "var(--mantine-color-grape-light)",
      }}
      data-testid="instance-box"
    >
      <Group gap={6} justify="space-between" wrap="nowrap">
        <Group gap={4} wrap="nowrap" style={{ minWidth: 0 }}>
          <IconComponents size={14} />
          <Text size="sm" fw={600} truncate>
            {comp?.name ?? info?.name ?? "A deleted component"}
          </Text>
          <Badge size="xs" variant="light">
            v{block.component.version}
          </Badge>
          {stale && comp && (
            <Badge size="xs" color="orange" variant="light">
              v{comp.version} changes it
            </Badge>
          )}
        </Group>
      </Group>
      {comp && variants.length > 1 && (
        <Select
          size="xs"
          label="Variant"
          data={variants}
          value={mine}
          allowDeselect={false}
          onChange={(v) =>
            v &&
            v !== mine &&
            (!info?.overrides.length || window.confirm("Another variant starts from its own master: this instance's overrides go. Switch?")) &&
            onBlock(materialize(comp, new Set(taken), block, v), `component:variant:${block.id}`)
          }
        />
      )}
      {!!info?.locked.length && (
        <Text size="xs" c="dimmed">
          The component&apos;s own (locked here): {info.locked.join(", ")}
        </Text>
      )}
      {!comp && list.data && (
        <Text size="xs" c="red">
          Its component is gone: detach this block to keep it as it is.
        </Text>
      )}
      <Text size="xs" c="dimmed">
        {info ? (info.overrides.length ? `Overrides (as saved): ${info.overrides.map(label).join(", ")}` : "No overrides (as saved): it is the master") : "Save the page to see its overrides"}
      </Text>
      <Group gap={4}>
        {comp && !stale && (
          <Tooltip label={dirty ? SAVE_FIRST : "This instance as the master: every page that has the component gets it (their overrides kept). Shown first."}>
            <Button size="compact-xs" disabled={dirty} loading={preview.isPending} onClick={() => preview.mutate()}>
              Update component…
            </Button>
          </Tooltip>
        )}
        {stale && (
          <Tooltip label={dirty ? SAVE_FIRST : `Every older instance to version ${comp?.version}, overrides kept`}>
            <Button size="compact-xs" color="orange" disabled={dirty || !comp} loading={sync.isPending} onClick={() => sync.mutate()}>
              Update to v{comp?.version}
            </Button>
          </Tooltip>
        )}
        {comp && !stale && (
          <Button size="compact-xs" variant="default" onClick={() => onBlock(materialize(comp, new Set(taken), block, mine), `component:reset:${block.id}`)}>
            Reset overrides
          </Button>
        )}
        {comp && !stale && (
          <Tooltip label={dirty ? SAVE_FIRST : "This instance as a new variant of the component (no other instance changes)"}>
            <Button
              size="compact-xs"
              variant="default"
              disabled={dirty}
              loading={variant.isPending}
              onClick={() => {
                const name = window.prompt("The variant's name (lowercase letters, digits, hyphens)", "");
                if (name) variant.mutate(name);
              }}
            >
              Save as a variant…
            </Button>
          </Tooltip>
        )}
        <Tooltip label="An ordinary block from now on: the component no longer changes it">
          <Button
            size="compact-xs"
            variant="subtle"
            color="gray"
            onClick={() => onBlock(Object.fromEntries(Object.entries(block).filter(([k]) => k !== "component")) as Block, `component:detach:${block.id}`)}
          >
            Detach
          </Button>
        </Tooltip>
      </Group>
      <ImpactModal impact={impact} title="Update the component on every page" applying={push.isPending} onApply={() => push.mutate()} onClose={() => setImpact(null)} />
    </Stack>
  );
}

/** The left panel's Components tab: the site's components, inserted here; their pages, versions, name. */
export function ComponentsTab({ site, dirty, onInsert, onOpenPage }: { site: number; dirty: boolean; onInsert: (c: Component, variant: string) => void; onOpenPage: (path: string) => void }) {
  const qc = useQueryClient();
  const list = useComponents(site);
  const [props, setProps] = useState<{ c: Component; open: string[] } | null>(null);
  const [impact, setImpact] = useState<{
    ref: string;
    version: number;
    impact: Impact;
  } | null>(null);
  const done = (msg: string) => () => {
    qc.invalidateQueries({ queryKey: ["visual", site] });
    notifyOk(msg);
  };
  const preview = useMutation({
    mutationFn: ({ ref, version }: { ref: string; version: number }) => visualApi.revertImpact(site, ref, version),
    onSuccess: (r, v) => setImpact({ ...v, impact: r }),
    onError: notifyError,
  });
  const revert = useMutation({
    mutationFn: () => visualApi.revert(site, impact!.ref, impact!.version),
    onSuccess: (r) => (setImpact(null), done(`Version ${impact?.version} back as version ${r.version} on ${r.pages} page(s)`)()),
    onError: notifyError,
  });
  const edit = useMutation({
    mutationFn: ({ ref, fields }: { ref: string; fields: { name?: string; description?: string; properties?: string[] | null } }) => visualApi.editComponent(site, ref, fields),
    onSuccess: () => (setProps(null), done("The component's settings are saved")()),
    onError: notifyError,
  });
  const removeVariant = useMutation({
    mutationFn: ({ ref, name }: { ref: string; name: string }) => visualApi.removeVariant(site, ref, name),
    onSuccess: (r, v) => done(`The variant “${v.name}” is out: version ${r.version}`)(),
    onError: notifyError,
  });
  const remove = useMutation({
    mutationFn: (ref: string) => visualApi.deleteComponent(site, ref),
    onSuccess: done("Component deleted"),
    onError: notifyError,
  });
  if (!list.data) return <Loading />;
  if (!list.data.components.length)
    return (
      <Text size="xs" c="dimmed" p="xs">
        No components yet. Select a block (or a section) and choose «Make a component…» above the Inspector: it is then kept once for the site and inserted on any page from here.
      </Text>
    );
  return (
    <ScrollArea h="100%" p={6}>
      <Stack gap={6}>
        {list.data.components.map((c) => (
          <Stack
            key={c.ref}
            gap={2}
            p={6}
            style={{
              border: "1px solid var(--mantine-color-default-border)",
              borderRadius: 4,
            }}
            data-testid={`component-${c.ref}`}
          >
            <Group justify="space-between" wrap="nowrap" gap={4}>
              <Text size="sm" fw={600} truncate>
                {c.name}
              </Text>
              <Group gap={2} wrap="nowrap">
                {Object.keys(c.variants).length > 1 ? (
                  <Menu withinPortal position="right-start">
                    <Menu.Target>
                      <Button size="compact-xs" variant="light" leftSection={<IconPlus size={12} />}>
                        Insert
                      </Button>
                    </Menu.Target>
                    <Menu.Dropdown>
                      {Object.keys(c.variants).map((v) => (
                        <Menu.Item key={v} onClick={() => onInsert(c, v)}>
                          {v}
                        </Menu.Item>
                      ))}
                    </Menu.Dropdown>
                  </Menu>
                ) : (
                  <Button size="compact-xs" variant="light" leftSection={<IconPlus size={12} />} onClick={() => onInsert(c, DEFAULT)}>
                    Insert
                  </Button>
                )}
                <Menu withinPortal position="right-start">
                  <Menu.Target>
                    <Button size="compact-xs" variant="subtle" color="gray" aria-label={`${c.name} actions`}>
                      <IconDots size={14} />
                    </Button>
                  </Menu.Target>
                  <Menu.Dropdown>
                    <Menu.Item
                      onClick={() => {
                        const name = window.prompt("Name", c.name);
                        if (name) edit.mutate({ ref: c.ref, fields: { name } });
                      }}
                    >
                      Rename
                    </Menu.Item>
                    <Menu.Item
                      onClick={() => {
                        const description = window.prompt("Description", c.description);
                        if (description !== null) edit.mutate({ ref: c.ref, fields: { description } });
                      }}
                    >
                      Description
                    </Menu.Item>
                    <Menu.Item onClick={() => setProps({ c, open: c.properties.filter((p) => p.open).map((p) => p.name) })}>Properties…</Menu.Item>
                    {c.history.slice(1).map((h) => (
                      <Menu.Item key={h.version} disabled={dirty} onClick={() => preview.mutate({ ref: c.ref, version: h.version })}>
                        Back to v{h.version} ({ago(h.created_at)})…
                      </Menu.Item>
                    ))}
                    {Object.keys(c.variants)
                      .filter((v) => v !== DEFAULT)
                      .map((v) => (
                        <Menu.Item key={v} color="red" disabled={dirty} onClick={() => window.confirm(`Remove the variant “${v}” of «${c.name}»? Only one no page shows can go.`) && removeVariant.mutate({ ref: c.ref, name: v })}>
                          Remove the variant “{v}”…
                        </Menu.Item>
                      ))}
                    <Menu.Item color="red" disabled={c.uses > 0} onClick={() => window.confirm(`Delete «${c.name}»?`) && remove.mutate(c.ref)}>
                      {c.uses > 0 ? "Delete (detach its instances first)" : "Delete"}
                    </Menu.Item>
                  </Menu.Dropdown>
                </Menu>
              </Group>
            </Group>
            {c.description && (
              <Text size="xs" c="dimmed">
                {c.description}
              </Text>
            )}
            <Text size="xs" c="dimmed">
              v{c.version} · {c.block.type} · {c.uses} instance(s)
              {Object.keys(c.variants).length > 1 ? ` · variants: ${Object.keys(c.variants).join(", ")}` : ""}
            </Text>
            {c.pages.map((p) => (
              <Text key={p} size="xs" c="blue" style={{ cursor: "pointer" }} truncate onClick={() => onOpenPage(p)}>
                {p}
              </Text>
            ))}
          </Stack>
        ))}
      </Stack>
      <Modal opened={!!props} onClose={() => setProps(null)} title={`Properties of «${props?.c.name}»`} zIndex={400}>
        {props && (
          <Stack gap="xs">
            <Text size="xs" c="dimmed">
              What an instance may have of its own. The rest is the master&apos;s: locked in the Inspector, and an override there goes back to the master with its next version.
            </Text>
            {props.c.properties.map((p) => (
              <Checkbox
                key={p.name}
                label={KINDS[p.kind] ?? p.name}
                checked={props.open.includes(p.name)}
                onChange={(e) => {
                  const on = e.currentTarget.checked;
                  setProps((x) => x && { ...x, open: on ? [...x.open, p.name] : x.open.filter((n) => n !== p.name) });
                }}
              />
            ))}
            <Button size="xs" loading={edit.isPending} onClick={() => edit.mutate({ ref: props.c.ref, fields: { properties: props.open } })}>
              Save
            </Button>
          </Stack>
        )}
      </Modal>
      <ImpactModal impact={impact?.impact ?? null} title="Bring an earlier version back on every page" applying={revert.isPending} onApply={() => revert.mutate()} onClose={() => setImpact(null)} />
    </ScrollArea>
  );
}
