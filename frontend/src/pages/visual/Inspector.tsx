/** The right panel: what the selected block says and how it looks on the breakpoint being edited; the page's own
 * fields when nothing is selected. Every style field shows where its value comes from (set here, or inherited from a
 * wider breakpoint) and clears back to the inherited one. */
import { ActionIcon, Alert, Badge, Button, ColorInput, Divider, Group, ScrollArea, Select, Stack, Switch, Text, TextInput, Textarea, Tooltip } from "@mantine/core";
import { IconPlus, IconTrash, IconX } from "@tabler/icons-react";
import type { ReactNode } from "react";

import type { Block, Breakpoint, EditorInfo, VisualDoc } from "./api";
import { effective, withProp } from "./style";

type Props = {
  doc: VisualDoc;
  block: Block | null;
  breakpoint: Breakpoint;
  schema: EditorInfo["schema"];
  onBlock: (b: Block, group: string) => void;
  onPage: (fields: Partial<VisualDoc>, group: string) => void;
};

const GROUPS: { title: string; props: string[]; section?: boolean }[] = [
  { title: "Layout", props: ["columns", "gap", "align_items"], section: true },
  { title: "Spacing", props: ["margin_top", "margin_bottom", "padding_top", "padding_bottom", "padding_left", "padding_right"] },
  { title: "Size", props: ["max_width"] },
  { title: "Typography", props: ["font_size", "font_weight", "line_height", "letter_spacing", "text_align", "text_transform", "color"] },
  { title: "Background & border", props: ["background_color", "border_radius"] },
  { title: "Visibility", props: ["hidden"] },
];
const CHOICES: Record<string, string[]> = {
  columns: ["1", "2", "3", "4"],
  align_items: ["start", "center", "end", "stretch"],
  text_align: ["left", "center", "right", "justify"],
  text_transform: ["none", "uppercase", "lowercase", "capitalize"],
  font_weight: ["300", "400", "500", "600", "700", "800", "900"],
};
const COLORS = ["color", "background_color"];
// the site's colour tokens every site defines (its brand colours): a change of the token changes these too
const TOKENS = ["var(--primary)", "var(--accent)"];

function Field({ label, from, here, onClear, children }: { label: string; from: string | null; here: boolean; onClear: () => void; children: ReactNode }) {
  return (
    <Stack gap={2}>
      <Group justify="space-between" gap={4} wrap="nowrap">
        <Text size="xs" fw={500}>
          {label}
        </Text>
        {here ? (
          <Group gap={2} wrap="nowrap">
            <Badge size="xs" variant="light" color="violet">
              set here
            </Badge>
            <Tooltip label="Clear: inherit from a wider breakpoint">
              <ActionIcon size="xs" variant="subtle" color="gray" onClick={onClear} aria-label={`Clear ${label}`}>
                <IconX size={12} />
              </ActionIcon>
            </Tooltip>
          </Group>
        ) : (
          from && (
            <Badge size="xs" variant="outline" color="gray">
              from {from}
            </Badge>
          )
        )}
      </Group>
      {children}
    </Stack>
  );
}

function StyleFields({ block, breakpoint, schema, onBlock }: { block: Block; breakpoint: Breakpoint; schema: EditorInfo["schema"]; onBlock: Props["onBlock"] }) {
  const eff = effective(block.style, breakpoint);
  const labels = Object.fromEntries(schema.properties.map((p) => [p.name, p.label]));
  const bpLabel = Object.fromEntries(schema.breakpoints.map((b) => [b.key, b.label]));
  const set = (name: string, value: string | boolean | undefined) => onBlock({ ...block, style: withProp(block.style, breakpoint, name, value) }, `style:${name}:${breakpoint}`);
  return (
    <Stack gap="xs">
      {GROUPS.filter((g) => !g.section || block.type === "section").map((g) => (
        <Stack key={g.title} gap={6}>
          <Divider label={g.title} labelPosition="left" />
          {g.props.map((name) => {
            const [value, from] = eff[name] ?? [undefined, null];
            const here = from === breakpoint;
            const inherited = !here && value !== undefined ? String(value) : "";
            const current = here ? value : undefined;
            const common = { label: labels[name], from: from ? bpLabel[from] : null, here, onClear: () => set(name, undefined) };
            if (name === "hidden")
              return (
                <Field key={name} {...common}>
                  <Switch size="sm" checked={Boolean(value)} onChange={(e) => set(name, e.currentTarget.checked)} label={`Hidden on ${bpLabel[breakpoint]}${breakpoint === "base" ? " and narrower" : ""}`} />
                </Field>
              );
            if (CHOICES[name])
              return (
                <Field key={name} {...common}>
                  <Select size="xs" aria-label={labels[name]} data={CHOICES[name]} value={(current as string) ?? null} placeholder={inherited || "—"} clearable onChange={(v) => set(name, v ?? undefined)} />
                </Field>
              );
            if (COLORS.includes(name))
              return (
                <Field key={name} {...common}>
                  <Group gap={4} wrap="nowrap">
                    <ColorInput size="xs" aria-label={labels[name]} format="hex" value={typeof current === "string" && current.startsWith("#") ? current : ""} placeholder={inherited || "—"} onChange={(v) => set(name, v || undefined)} style={{ flex: 1 }} />
                    <Select size="xs" w={130} aria-label={`${labels[name]} token`} data={TOKENS} placeholder="token" value={typeof current === "string" && current.startsWith("var(") ? current : null} clearable onChange={(v) => set(name, v ?? undefined)} />
                  </Group>
                </Field>
              );
            return (
              <Field key={name} {...common}>
                <TextInput size="xs" aria-label={labels[name]} value={(current as string) ?? ""} placeholder={inherited || (name === "line_height" ? "1.5" : "e.g. 24px")} onChange={(e) => set(name, e.currentTarget.value.trim() || undefined)} />
              </Field>
            );
          })}
        </Stack>
      ))}
    </Stack>
  );
}

function ContentFields({ block, onBlock }: { block: Block; onBlock: Props["onBlock"] }) {
  if (block.type === "section")
    return (
      <Text size="xs" c="dimmed">
        A section lays its blocks out side by side: its columns are set per screen size below (one column on phones is
        usual). Select a block inside it to change that block; add blocks to it from Add or by dropping them on it in
        the Navigator.
      </Text>
    );
  const set = (fields: Partial<Block>) => onBlock({ ...block, ...fields }, `content:${block.id}`);
  // Plain text replaces the inline formatting (bold, links) the block had: said, not done silently.
  const formatted = !!(block.html || block.items_html?.length || block.qa?.some((x) => x.a_html));
  const note = formatted && (
    <Alert color="yellow" variant="light" p={6}>
      <Text size="xs">This block has bold text or links. Changing its text here keeps it plain; edit formatting in Content.</Text>
    </Alert>
  );
  if (block.type === "list")
    return (
      <Stack gap="xs">
        {note}
        <Textarea size="xs" label="Items (one a line)" autosize minRows={3} value={(block.items ?? []).join("\n")} onChange={(e) => set({ items: e.currentTarget.value.split("\n"), items_html: undefined })} />
        <Switch size="sm" label="Numbered" checked={!!block.ordered} onChange={(e) => set({ ordered: e.currentTarget.checked })} />
      </Stack>
    );
  if (block.type === "faq") {
    const qa = block.qa ?? [];
    return (
      <Stack gap="xs">
        {note}
        <TextInput size="xs" label="Heading (optional)" value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
        {qa.map((x, i) => (
          <Stack key={i} gap={4} p={6} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }}>
            <Group justify="space-between">
              <Text size="xs" c="dimmed">
                Question {i + 1}
              </Text>
              <ActionIcon size="xs" variant="subtle" color="red" onClick={() => set({ qa: qa.filter((_, k) => k !== i) })} aria-label="Remove the question">
                <IconTrash size={12} />
              </ActionIcon>
            </Group>
            <TextInput size="xs" value={x.q} onChange={(e) => set({ qa: qa.map((y, k) => (k === i ? { ...y, q: e.currentTarget.value } : y)) })} />
            <Textarea size="xs" autosize minRows={2} value={x.a} onChange={(e) => set({ qa: qa.map((y, k) => (k === i ? { q: y.q, a: e.currentTarget.value } : y)) })} />
          </Stack>
        ))}
        <Button size="compact-xs" variant="light" leftSection={<IconPlus size={12} />} onClick={() => set({ qa: [...qa, { q: "Question?", a: "Answer." }] })}>
          Add a question
        </Button>
      </Stack>
    );
  }
  return (
    <Stack gap="xs">
      {note}
      {block.type === "heading" && (
        <Select size="xs" label="Level" data={["2", "3", "4"]} value={String(block.level || 2)} allowDeselect={false} onChange={(v) => set({ level: Number(v) })} />
      )}
      <Textarea size="xs" label="Text" autosize minRows={block.type === "paragraph" ? 4 : 1} value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value, html: undefined })} />
      {block.type === "cta" && <TextInput size="xs" label="Link (a page of this site)" placeholder="/about/" value={block.href ?? ""} onChange={(e) => set({ href: e.currentTarget.value })} />}
    </Stack>
  );
}

export default function Inspector({ doc, block, breakpoint, schema, onBlock, onPage }: Props) {
  if (!block)
    return (
      <ScrollArea h="100%" p="sm">
        <Stack gap="xs">
          <Text fw={600} size="sm">
            Page
          </Text>
          <TextInput size="xs" label="Title" value={doc.title} onChange={(e) => onPage({ title: e.currentTarget.value }, "page:title")} />
          <Textarea size="xs" label="Meta description" autosize minRows={2} value={doc.description} onChange={(e) => onPage({ description: e.currentTarget.value }, "page:description")} />
          <Text size="xs" c={doc.description.length > 160 ? "orange" : "dimmed"}>
            {doc.description.length} / 160 characters a search result shows
          </Text>
          <Textarea size="xs" label="Summary" autosize minRows={2} value={doc.summary} onChange={(e) => onPage({ summary: e.currentTarget.value }, "page:summary")} />
          <Text size="xs" c="dimmed" mt="sm">
            Select a block on the canvas or in the Navigator to change it. The address of the page is not changed here.
          </Text>
        </Stack>
      </ScrollArea>
    );
  const label = schema.blocks.find((b) => b.type === block.type)?.label ?? block.type;
  return (
    <ScrollArea h="100%" p="sm">
      <Stack gap="sm">
        <Group justify="space-between">
          <Text fw={600} size="sm">
            {label}
          </Text>
          <Text size="xs" c="dimmed">
            {block.id}
          </Text>
        </Group>
        <ContentFields block={block} onBlock={onBlock} />
        <Text fw={600} size="sm" mt="xs">
          Style · {schema.breakpoints.find((b) => b.key === breakpoint)?.label}
        </Text>
        <StyleFields block={block} breakpoint={breakpoint} schema={schema} onBlock={onBlock} />
      </Stack>
    </ScrollArea>
  );
}

