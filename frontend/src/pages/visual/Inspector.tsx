/** The right panel: what the selected block says and how it looks on the breakpoint being edited; the page's own
 * fields when nothing is selected. Every style field shows where its value comes from (set here, or inherited from a
 * wider breakpoint) and clears back to the inherited one. "Hover & focus" edits the block's hover state instead (its
 * own few properties, on every width), shown on the canvas while it is chosen. */
import { ActionIcon, Alert, Badge, Button, ColorInput, Divider, Group, Image, ScrollArea, SegmentedControl, Select, Stack, Switch, Text, TextInput, Textarea, Tooltip } from "@mantine/core";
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
  /** properties the block's component keeps its own ("all": a block of a component's section without a slot) */
  locked?: Set<string> | "all";
  /** an image block: choose another image of the library (the editor's Assets) */
  onPickImage?: () => void;
  /** the state whose style is edited (and shown on the canvas) */
  state: "normal" | "hover";
  onState: (s: "normal" | "hover") => void;
  /** the site's spacing unit in px (its design token "spacing"): a step s1 … s8 is so many of it */
  unit?: number;
};

/** A part of the Inspector the component keeps its own: shown, not changed. */
function Lock({ on, children }: { on: boolean; children: ReactNode }) {
  return (
    <fieldset disabled={on} style={{ border: 0, margin: 0, padding: 0, minWidth: 0, opacity: on ? 0.55 : 1 }} title={on ? "The component's own: change its master, or detach" : undefined}>
      {children}
    </fieldset>
  );
}

const GROUPS: { title: string; props: string[]; section?: boolean }[] = [
  { title: "Layout", props: ["columns", "direction", "wrap", "gap", "align_items", "justify_content"], section: true },
  { title: "Spacing", props: ["margin_top", "margin_bottom", "padding_top", "padding_bottom", "padding_left", "padding_right"] },
  { title: "Size", props: ["max_width", "min_height", "height", "overflow"] },
  { title: "Position", props: ["position", "top", "z_index"] },
  { title: "Typography", props: ["font_family", "font_size", "font_weight", "line_height", "letter_spacing", "text_align", "text_transform", "text_decoration", "text_wrap", "color"] },
  { title: "Background", props: ["background_color", "background_gradient"] },
  { title: "Border", props: ["border_width", "border_style", "border_color", "border_radius"] },
  { title: "Effects", props: ["box_shadow", "opacity"] },
  { title: "Visibility", props: ["hidden"] },
];
const CHOICES: Record<string, string[]> = {
  columns: ["1", "2", "3", "4"],
  align_items: ["start", "center", "end", "stretch"],
  text_align: ["left", "center", "right", "justify"],
  text_transform: ["none", "uppercase", "lowercase", "capitalize"],
  font_weight: ["300", "400", "500", "600", "700", "800", "900"],
  justify_content: ["start", "center", "end", "space-between"],
  border_style: ["none", "solid", "dashed", "dotted"],
  box_shadow: ["none", "sm", "md", "lg"],
  font_family: ["heading", "body"],
  text_decoration: ["none", "underline", "line-through"],
  text_wrap: ["wrap", "balance", "pretty", "nowrap"],
  transition: ["none", "fast", "slow"],
  overflow: ["visible", "hidden", "auto"],
  position: ["static", "relative", "sticky"],
  direction: ["row", "column", "row-reverse", "column-reverse"],
  wrap: ["wrap", "nowrap"],
};
const COLORS = ["color", "background_color", "border_color"];
const GRADIENT = /^linear-gradient\((\d+)deg, ?([^,]+), ?([^)]+)\)$/;

/** A gradient of two colours at an angle, written as the one value the server takes (nothing else reaches it). */
function GradientField({ value, onChange }: { value: string | undefined; onChange: (v: string | undefined) => void }) {
  const m = value ? GRADIENT.exec(value) : null;
  const [angle, from, to] = m ? [m[1], m[2], m[3]] : ["135", "#ffffff", "var(--accent)"];
  const set = (a: string, f: string, t: string) => onChange(f && t ? `linear-gradient(${a}deg, ${f}, ${t})` : undefined);
  const colour = (v: string, put: (x: string) => void, label: string) => (
    <Group gap={2} wrap="nowrap" style={{ flex: 1 }}>
      <ColorInput size="xs" aria-label={label} format="hex" value={v.startsWith("#") ? v : ""} onChange={(x) => x && put(x)} style={{ flex: 1 }} />
      <Select size="xs" w={110} aria-label={`${label} token`} data={TOKENS} placeholder="token" value={v.startsWith("var(") ? v : null} onChange={(x) => x && put(x)} />
    </Group>
  );
  return (
    <Stack gap={4}>
      <Group gap={4} wrap="nowrap">
        <TextInput size="xs" w={70} aria-label="Gradient angle" rightSection={<Text size="xs">°</Text>} value={angle} onChange={(e) => /^\d{0,3}$/.test(e.currentTarget.value) && set(e.currentTarget.value || "0", from, to)} />
        {value && (
          <Button size="compact-xs" variant="subtle" color="gray" onClick={() => onChange(undefined)}>
            None
          </Button>
        )}
        {!value && (
          <Button size="compact-xs" variant="light" onClick={() => set(angle, from, to)}>
            Add a gradient
          </Button>
        )}
      </Group>
      {value && colour(from, (x) => set(angle, x, to), "Gradient from")}
      {value && colour(to, (x) => set(angle, from, x), "Gradient to")}
    </Stack>
  );
}
// the steps of the site's spacing scale (apps/builder/blockstyle.py SPACE_STEPS): a margin, a padding or a gap that
// refers to one follows the site's design token "spacing"
const SPACING = ["margin_top", "margin_bottom", "padding_top", "padding_bottom", "padding_left", "padding_right", "gap"];
const STEPS = [1, 2, 3, 4, 6, 8, 12, 16];
const steps = (unit: number) => STEPS.map((n, i) => ({ value: `s${i + 1}`, label: `s${i + 1} · ${n * unit}px` }));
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

function StyleFields({ block, breakpoint, schema, onBlock, hover, unit = 8 }: { block: Block; breakpoint: Breakpoint; schema: EditorInfo["schema"]; onBlock: Props["onBlock"]; hover: boolean; unit?: number }) {
  // the hover state: its own values only (it inherits nothing: what it does not set stays as the width shows it)
  const key = hover ? "hover" : breakpoint;
  const eff = hover ? Object.fromEntries(Object.entries(block.style?.hover ?? {}).map(([k, v]) => [k, [v, "hover"] as const])) : effective(block.style, breakpoint);
  const labels = Object.fromEntries(schema.properties.map((p) => [p.name, p.label]));
  const bpLabel: Record<string, string> = { ...Object.fromEntries(schema.breakpoints.map((b) => [b.key, b.label])), hover: "Hover & focus" };
  const set = (name: string, value: string | boolean | undefined) => onBlock({ ...block, style: withProp(block.style, key, name, value) }, `style:${name}:${key}`);
  const groups = hover ? [{ title: "Under the pointer or the keyboard's focus", props: schema.hover }] : GROUPS.filter((g) => !g.section || block.type === "section");
  return (
    <Stack gap="xs">
      {groups.map((g) => (
        <Stack key={g.title} gap={6}>
          <Divider label={g.title} labelPosition="left" />
          {g.props.map((name) => {
            const [value, from] = eff[name] ?? [undefined, null];
            const here = from === key;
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
            if (name === "background_gradient")
              return (
                <Field key={name} {...common}>
                  <GradientField value={current as string | undefined} onChange={(v) => set(name, v)} />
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
            if (SPACING.includes(name)) {
              const step = typeof current === "string" && /^s[1-8]$/.test(current) ? current : null;
              return (
                <Field key={name} {...common}>
                  <Group gap={4} wrap="nowrap">
                    <TextInput size="xs" aria-label={labels[name]} value={step ? "" : ((current as string) ?? "")} placeholder={step ? "" : inherited || "e.g. 24px"} onChange={(e) => set(name, e.currentTarget.value.trim() || undefined)} style={{ flex: 1 }} />
                    <Select size="xs" w={110} aria-label={`${labels[name]} step`} data={steps(unit)} placeholder="scale" value={step} clearable onChange={(v) => set(name, v ?? undefined)} />
                  </Group>
                </Field>
              );
            }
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

/** Tabs: 2-6, each a label and its text (paragraphs: a blank line between them); one shown at a time on the site. */
function TabsFields({ block, set, locked }: { block: Block; set: (f: Partial<Block>) => void; locked: (p: string) => boolean }) {
  const tabs = block.tabs ?? [];
  const put = (i: number, f: Partial<{ label: string; text: string }>) => set({ tabs: tabs.map((t, k) => (k === i ? { ...t, ...f } : t)) });
  return (
    <Lock on={locked("tabs")}>
      <Stack gap="xs">
        {tabs.map((t, i) => (
          <Stack key={i} gap={4} p={6} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }}>
            <Group justify="space-between" wrap="nowrap">
              <TextInput size="xs" style={{ flex: 1 }} aria-label={`Tab ${i + 1} label`} placeholder="Label" value={t.label} error={!t.label.trim() ? "Required" : undefined} onChange={(e) => put(i, { label: e.currentTarget.value })} />
              <ActionIcon size="xs" variant="subtle" disabled={i === 0} onClick={() => set({ tabs: tabs.map((x, k) => (k === i - 1 ? tabs[i] : k === i ? tabs[i - 1] : x)) })} aria-label={`Move tab ${i + 1} left`}>
                ‹
              </ActionIcon>
              <ActionIcon size="xs" variant="subtle" color="red" disabled={tabs.length <= 2} onClick={() => set({ tabs: tabs.filter((_, k) => k !== i) })} aria-label={`Remove tab ${i + 1}`}>
                <IconTrash size={12} />
              </ActionIcon>
            </Group>
            <Textarea size="xs" autosize minRows={2} aria-label={`Tab ${i + 1} text`} value={t.text} onChange={(e) => put(i, { text: e.currentTarget.value })} />
          </Stack>
        ))}
        <Button size="compact-xs" variant="light" leftSection={<IconPlus size={12} />} disabled={tabs.length >= 6} onClick={() => set({ tabs: [...tabs, { label: `Tab ${tabs.length + 1}`, text: "" }] })}>
          Add a tab
        </Button>
        <Text size="xs" c="dimmed">
          The first tab is shown first; the others&apos; text is in the page too (for search). On the canvas, the first is shown.
        </Text>
      </Stack>
    </Lock>
  );
}

/** A table of plain text: its cells, rows and columns added or taken out, a header row, a caption. */
function TableFields({ block, set, locked }: { block: Block; set: (f: Partial<Block>) => void; locked: (p: string) => boolean }) {
  const rows = block.rows?.length ? block.rows : [[""]];
  const width = rows[0].length;
  const put = (next: string[][]) => set({ rows: next });
  return (
    <Stack gap="xs">
      <Lock on={locked("text")}>
        <TextInput size="xs" label="Caption (optional)" value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
      </Lock>
      <Lock on={locked("header")}>
        <Switch size="sm" label="The first row is the header" checked={!!block.header} onChange={(e) => set({ header: e.currentTarget.checked })} />
      </Lock>
      <Lock on={locked("rows")}>
        <Stack gap={2}>
          {rows.map((row, i) => (
            <Group key={i} gap={2} wrap="nowrap">
              {row.map((cell, j) => (
                <TextInput key={j} size="xs" style={{ flex: 1, minWidth: 0 }} aria-label={`Row ${i + 1}, column ${j + 1}`} fw={block.header && i === 0 ? 700 : undefined} value={cell} onChange={(e) => put(rows.map((r, a) => (a === i ? r.map((c, b) => (b === j ? e.currentTarget.value : c)) : r)))} />
              ))}
              <ActionIcon size="xs" variant="subtle" color="red" disabled={rows.length === 1} onClick={() => put(rows.filter((_, a) => a !== i))} aria-label={`Remove row ${i + 1}`}>
                <IconTrash size={12} />
              </ActionIcon>
            </Group>
          ))}
          <Group gap={4}>
            <Button size="compact-xs" variant="light" disabled={rows.length >= 50} onClick={() => put([...rows, Array(width).fill("")])}>
              Add a row
            </Button>
            <Button size="compact-xs" variant="light" disabled={width >= 12} onClick={() => put(rows.map((r) => [...r, ""]))}>
              Add a column
            </Button>
            <Button size="compact-xs" variant="subtle" color="red" disabled={width === 1} onClick={() => put(rows.map((r) => r.slice(0, -1)))}>
              Remove the last column
            </Button>
          </Group>
        </Stack>
      </Lock>
    </Stack>
  );
}

function ContentFields({ block, onBlock, locked, onPickImage, icons }: { block: Block; onBlock: Props["onBlock"]; locked: (p: string) => boolean; onPickImage?: () => void; icons: string[] }) {
  if (block.type === "section")
    return (
      <Text size="xs" c="dimmed">
        A section lays its blocks out side by side: its columns are set per screen size below (one column on phones is
        usual). Select a block inside it to change that block; add blocks to it from Add or by dropping them on it in
        the Navigator.
      </Text>
    );
  const set = (fields: Partial<Block>) => onBlock({ ...block, ...fields }, `content:${block.id}`);
  const link = (
    <Lock on={locked("href")}>
      <TextInput size="xs" label={block.type === "card" ? "Link (optional, a page of this site)" : "Link (a page of this site)"} placeholder="/about/" value={block.href ?? ""} onChange={(e) => set({ href: e.currentTarget.value })} />
    </Lock>
  );
  if (block.type === "button")
    return (
      <Stack gap="xs">
        <Lock on={locked("text")}>
          <TextInput size="xs" label="Label" value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
        </Lock>
        {link}
        <Lock on={locked("variant")}>
          <SegmentedControl size="xs" data={[{ value: "primary", label: "Primary" }, { value: "secondary", label: "Secondary" }]} value={block.variant ?? "primary"} onChange={(v) => set({ variant: v as Block["variant"] })} />
        </Lock>
      </Stack>
    );
  if (block.type === "card")
    return (
      <Stack gap="xs">
        <Lock on={locked("heading")}>
          <TextInput size="xs" label="Heading" value={block.heading ?? ""} onChange={(e) => set({ heading: e.currentTarget.value })} />
        </Lock>
        <Lock on={locked("text")}>
          <Textarea size="xs" label="Text" autosize minRows={2} value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
        </Lock>
        {link}
        {!!block.href && (
          <Lock on={locked("link_text")}>
            <TextInput size="xs" label="Link label (optional)" placeholder="Read more" value={block.link_text ?? ""} onChange={(e) => set({ link_text: e.currentTarget.value })} />
          </Lock>
        )}
      </Stack>
    );
  if (block.type === "divider")
    return (
      <Lock on={locked("line")}>
        <SegmentedControl size="xs" data={[{ value: "line", label: "A line" }, { value: "space", label: "Space" }]} value={block.line === false ? "space" : "line"} onChange={(v) => set({ line: v === "line" })} />
        <Text size="xs" c="dimmed" mt={4}>
          Its height: Size · Min height, per screen size.
        </Text>
      </Lock>
    );
  if (block.type === "table") return <TableFields block={block} set={set} locked={locked} />;
  if (block.type === "tabs") return <TabsFields block={block} set={set} locked={locked} />;
  if (block.type === "link")
    return (
      <Stack gap="xs">
        <Lock on={locked("text")}>
          <TextInput size="xs" label="Label" value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
        </Lock>
        <Lock on={locked("href")}>
          <TextInput size="xs" label="Link" description="A page of this site (/about/) or another site (https://…)" placeholder="/about/" value={block.href ?? ""} onChange={(e) => set({ href: e.currentTarget.value })} />
        </Lock>
        <Lock on={locked("rel")}>
          <Select
            size="xs"
            label="Rel"
            allowDeselect={false}
            data={[
              { value: "", label: "None (a followed link)" },
              { value: "nofollow", label: "nofollow" },
              { value: "sponsored", label: "sponsored (paid)" },
              { value: "ugc", label: "ugc (by visitors)" },
            ]}
            value={block.rel ?? ""}
            onChange={(v) => set({ rel: (v ?? "") as Block["rel"] })}
          />
        </Lock>
      </Stack>
    );
  if (block.type === "icon")
    return (
      <Stack gap="xs">
        <Lock on={locked("icon")}>
          <Select size="xs" label="Icon" searchable allowDeselect={false} data={icons.map((n) => ({ value: n, label: n.replace(/_/g, " ") }))} value={block.icon ?? null} onChange={(v) => v && set({ icon: v })} />
        </Lock>
        <Lock on={locked("text")}>
          <TextInput size="xs" label="Its words" description="What it stands for: the icon itself is decoration" value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
        </Lock>
        <Lock on={locked("size")}>
          <SegmentedControl size="xs" data={[{ value: "sm", label: "Small" }, { value: "md", label: "Medium" }, { value: "lg", label: "Large" }]} value={block.size ?? "md"} onChange={(v) => set({ size: v as Block["size"] })} />
        </Lock>
      </Stack>
    );
  if (block.type === "navigation") {
    const links = block.links ?? [];
    const put = (i: number, f: Partial<{ text: string; href: string }>) => set({ links: links.map((x, k) => (k === i ? { ...x, ...f } : x)) });
    return (
      <Stack gap="xs">
        <Lock on={locked("text")}>
          <TextInput size="xs" label="Its name (for screen readers, optional)" placeholder="On this page" value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
        </Lock>
        <Lock on={locked("links")}>
          <Stack gap={4}>
            {links.map((x, i) => (
              <Group key={i} gap={2} wrap="nowrap">
                <TextInput size="xs" style={{ flex: 1 }} aria-label={`Link ${i + 1} label`} placeholder="Label" value={x.text} onChange={(e) => put(i, { text: e.currentTarget.value })} />
                <TextInput size="xs" style={{ flex: 1 }} aria-label={`Link ${i + 1} page`} placeholder="/page/" value={x.href} onChange={(e) => put(i, { href: e.currentTarget.value })} />
                <ActionIcon size="xs" variant="subtle" color="red" disabled={links.length === 1} onClick={() => set({ links: links.filter((_, k) => k !== i) })} aria-label={`Remove link ${i + 1}`}>
                  <IconTrash size={12} />
                </ActionIcon>
              </Group>
            ))}
            <Button size="compact-xs" variant="light" leftSection={<IconPlus size={12} />} disabled={links.length >= 12} onClick={() => set({ links: [...links, { text: "", href: "/" }] })}>
              Add a link
            </Button>
          </Stack>
        </Lock>
      </Stack>
    );
  }
  if (block.type === "image")
    return (
      <Stack gap="xs">
        <Image src={`/api/ai-generator/media/${block.asset}/file/`} alt={block.alt || ""} mah={140} fit="contain" radius="sm" />
        <Lock on={locked("asset")}>
          <Button size="compact-xs" variant="light" onClick={onPickImage}>
            Another image…
          </Button>
        </Lock>
        <Lock on={locked("alt")}>
          <TextInput size="xs" label="Alt text" description="What the image shows, for those who cannot see it: required to publish" value={block.alt ?? ""} error={!block.alt?.trim() ? "Required" : undefined} onChange={(e) => set({ alt: e.currentTarget.value })} />
        </Lock>
        <Lock on={locked("caption")}>
          <TextInput size="xs" label="Caption (optional)" value={block.caption ?? ""} onChange={(e) => set({ caption: e.currentTarget.value })} />
        </Lock>
      </Stack>
    );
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
        <Lock on={locked("items")}>
          <Textarea size="xs" label="Items (one a line)" autosize minRows={3} value={(block.items ?? []).join("\n")} onChange={(e) => set({ items: e.currentTarget.value.split("\n"), items_html: undefined })} />
          <Switch size="sm" mt="xs" label="Numbered" checked={!!block.ordered} onChange={(e) => set({ ordered: e.currentTarget.checked })} />
        </Lock>
      </Stack>
    );
  if (block.type === "faq") {
    const qa = block.qa ?? [];
    return (
      <Stack gap="xs">
        {note}
        <Lock on={locked("text")}>
          <TextInput size="xs" label="Heading (optional)" value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value })} />
        </Lock>
        <Lock on={locked("collapse")}>
          <Select
            size="xs"
            label="Answers"
            allowDeselect={false}
            data={[
              { value: "open", label: "Always shown" },
              { value: "all", label: "Folded: each opens on a click" },
              { value: "one", label: "Folded: one open at a time" },
            ]}
            value={block.collapse ?? "open"}
            onChange={(v) => set({ collapse: v === "all" || v === "one" ? v : undefined })}
          />
        </Lock>
        <Lock on={locked("qa")}>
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
        </Lock>
      </Stack>
    );
  }
  return (
    <Stack gap="xs">
      {note}
      {block.type === "heading" && (
        <Lock on={locked("level")}>
          <Select size="xs" label="Level" data={["2", "3", "4"]} value={String(block.level || 2)} allowDeselect={false} onChange={(v) => set({ level: Number(v) })} />
        </Lock>
      )}
      <Lock on={locked("text")}>
        <Textarea size="xs" label="Text" autosize minRows={block.type === "paragraph" ? 4 : 1} value={block.text ?? ""} onChange={(e) => set({ text: e.currentTarget.value, html: undefined })} />
      </Lock>
      {block.type === "cta" && (
        <Lock on={locked("href")}>
          <TextInput size="xs" label="Link (a page of this site)" placeholder="/about/" value={block.href ?? ""} onChange={(e) => set({ href: e.currentTarget.value })} />
        </Lock>
      )}
    </Stack>
  );
}

export default function Inspector({ doc, block, breakpoint, schema, onBlock, onPage, locked, onPickImage, state, onState, unit }: Props) {
  const isLocked = (p: string) => locked === "all" || !!locked?.has(p);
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
        <ContentFields block={block} onBlock={onBlock} locked={isLocked} onPickImage={onPickImage} icons={schema.icons} />
        <Group justify="space-between" mt="xs" wrap="nowrap">
          <Text fw={600} size="sm">
            Style · {state === "hover" ? "every width" : schema.breakpoints.find((b) => b.key === breakpoint)?.label}
          </Text>
          <SegmentedControl size="xs" value={state} onChange={(v) => onState(v as "normal" | "hover")} data={[{ value: "normal", label: "Normal" }, { value: "hover", label: "Hover & focus" }]} />
        </Group>
        {state === "hover" && (
          <Text size="xs" c="dimmed">
            What the block shows under the pointer and when it (or a link in it) has the keyboard&apos;s focus; the canvas shows it now. A transition is left out for visitors who ask for less motion.
          </Text>
        )}
        <Lock on={isLocked("style")}>
          <StyleFields block={block} breakpoint={breakpoint} schema={schema} onBlock={onBlock} hover={state === "hover"} unit={unit} />
        </Lock>
      </Stack>
    </ScrollArea>
  );
}

