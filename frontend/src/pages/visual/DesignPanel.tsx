/** The site's design tokens (the AI Generator's design, apps.aigen.validation.TOKENS): colours, fonts, the
 * container's width, type size, radius, the spacing scale and shadow depth blocks' styles refer to, and the layout
 * choices of the header, cards and footer. A change is for every
 * page of the site at once, so it is applied on purpose, as the design's next revision; earlier ones come back. */
import { Alert, Button, ColorInput, Group, ScrollArea, Select, Stack, Text } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ago, Loading } from "../../components/common";
import { visualApi } from "./api";

const LABELS: Record<string, string> = {
  primary_color: "Primary colour (headings, links)",
  background_color: "Background",
  accent_color: "Accent",
  font_heading: "Heading font",
  font_body: "Text font",
  header: "Header layout",
  home_order: "Home page order",
  hero_align: "Hero alignment",
  card_style: "Cards",
  footer: "Footer layout",
  footer_tone: "Footer tone",
  radius: "Corner radius, px",
  max_width: "Container width, px",
  font_size: "Text size, px",
  line_height: "Line height",
  heading_weight: "Heading weight",
  spacing: "Spacing scale unit, px (s1 … s8)",
  shadow: "Shadow depth (sm, md, lg)",
};

export default function DesignPanel({ site, onChanged }: { site: number; onChanged: () => void }) {
  const qc = useQueryClient();
  const d = useQuery({ queryKey: ["visual", site, "design"], queryFn: () => visualApi.design(site) });
  const [changes, setChanges] = useState<Record<string, string | number | null>>({});
  const done = (msg: string) => () => {
    setChanges({});
    qc.invalidateQueries({ queryKey: ["visual", site, "design"] });
    onChanged();
    notifications.show({ color: "teal", message: msg, position: "bottom-right" });
  };
  const fail = (e: unknown) => notifications.show({ color: "red", title: "Error", message: e instanceof Error ? e.message : String(e), position: "bottom-right" });
  const apply = useMutation({ mutationFn: () => visualApi.setDesign(site, changes, d.data!.revision), onSuccess: done("Design applied to every page: approve and publish the release to put it live"), onError: fail });
  const restore = useMutation({ mutationFn: (rev: number) => visualApi.restoreDesign(site, rev, d.data!.revision), onSuccess: done("The earlier design is back"), onError: fail });
  if (!d.data) return <Loading />;
  const value = (name: string) => (name in changes ? changes[name] : (d.data.set[name] ?? d.data.shown[name]));
  const count = Object.keys(changes).length;
  return (
    <ScrollArea h="100%" p="xs">
      <Stack gap={8}>
        <Alert color="blue" variant="light" p={6}>
          <Text size="xs">The whole site: every one of its {d.data.pages} pages. Applied as the design&apos;s revision {d.data.revision + 1}; the site&apos;s release is approved again before it goes live.</Text>
        </Alert>
        {d.data.tokens.map((t) => {
          const v = value(t.name);
          const changed = t.name in changes;
          const label = (
            <Text span size="xs" fw={changed ? 700 : 500}>
              {LABELS[t.name] ?? t.name}
              {!(t.name in d.data.set) && !changed ? " · Look's own" : ""}
            </Text>
          );
          return t.kind === "color" ? (
            <ColorInput key={t.name} size="xs" label={label} aria-label={LABELS[t.name]} format="hex" value={(v as string) ?? ""} onChange={(x) => setChanges((c) => ({ ...c, [t.name]: x }))} />
          ) : (
            <Select
              key={t.name}
              size="xs"
              label={label}
              aria-label={LABELS[t.name]}
              data={(t.choices ?? []).map(String)}
              value={v === null || v === undefined ? null : String(v)}
              onChange={(x) => setChanges((c) => ({ ...c, [t.name]: x }))}
              allowDeselect={false}
            />
          );
        })}
        <Group gap="xs">
          <Button size="xs" disabled={!count} loading={apply.isPending} onClick={() => window.confirm(`Change ${count} design token(s) on all ${d.data!.pages} pages?`) && apply.mutate()}>
            Apply to all {d.data.pages} pages
          </Button>
          <Button size="xs" variant="subtle" disabled={!count} onClick={() => setChanges({})}>
            Reset
          </Button>
        </Group>
        {d.data.history.length > 1 && (
          <Stack gap={4} mt="sm">
            <Text size="xs" fw={600} c="dimmed">
              Earlier designs
            </Text>
            {d.data.history.slice(1).map((h) => (
              <Group key={h.revision} justify="space-between" gap={4}>
                <Text size="xs">
                  r{h.revision} · {h.author === "ai" ? "Claude" : "operator"} · {ago(h.created_at)}
                </Text>
                <Button size="compact-xs" variant="light" loading={restore.isPending} onClick={() => window.confirm(`Bring design r${h.revision} back on all pages?`) && restore.mutate(h.revision)}>
                  Restore
                </Button>
              </Group>
            ))}
          </Stack>
        )}
      </Stack>
    </ScrollArea>
  );
}
