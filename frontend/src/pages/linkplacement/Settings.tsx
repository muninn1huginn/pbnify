/** Admin: how placements are written and published. */
import { Button, Card, Group, NumberInput, Select, Stack, Switch, Text, Textarea, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, put, type LpNav, type LpSettings } from "../../api";
import { QueryState } from "../../components/common";
import { notifyOk } from "../../components/notify";
import { useLpMeta } from "./shared";

function Form({ initial }: { initial: LpSettings }) {
  const qc = useQueryClient();
  const meta = useLpMeta();
  const [form, setForm] = useState(initial);
  const [labels, setLabels] = useState(JSON.stringify(initial.disclosure_labels, null, 2));
  const set = <K extends keyof LpSettings>(k: K, v: LpSettings[K]) => setForm((f) => ({ ...f, [k]: v }));
  let parsed: LpSettings["disclosure_labels"] | null = null;
  try {
    parsed = labels.trim() ? JSON.parse(labels) : {};
  } catch {
    parsed = null;
  }
  const save = useMutation({
    mutationFn: () => put<LpSettings>("/link-placement/settings/", { ...form, disclosure_labels: parsed }),
    onSuccess: (data) => (notifyOk("Settings saved"), qc.setQueryData(["lp-settings"], data)),
  });
  return (
    <Card withBorder maw={760}>
      <Stack>
        <TextInput label="rel of placed links" description="Must include sponsored" value={form.link_rel} onChange={(e) => set("link_rel", e.currentTarget.value)} />
        <Group grow>
          <NumberInput label="Minimum relevance" description="0–100: below it Claude suggests another place" min={0} max={100} value={form.min_relevance} onChange={(v) => set("min_relevance", Number(v))} />
          <NumberInput label="Prepared at once" description="Placements Claude works on at the same time" min={1} max={20} value={form.max_parallel} onChange={(v) => set("max_parallel", Number(v))} />
          <NumberInput label="Of them on one site" description="The rest of that site's wait their turn" min={1} max={form.max_parallel} value={form.max_per_site} onChange={(v) => set("max_per_site", Number(v))} />
        </Group>
        <Group grow>
          <Select label="New pages go in" data={meta.data?.navs ?? []} value={form.default_nav} onChange={(v) => set("default_nav", (v ?? "footer") as LpNav)} allowDeselect={false} />
          <NumberInput label="New page length, words" min={300} max={3000} value={form.new_page_words} onChange={(v) => set("new_page_words", Number(v))} />
        </Group>
        <Select label="Claude model" placeholder="The Claude account's model" data={meta.data?.models ?? []} value={form.model || null} onChange={(v) => set("model", v ?? "")} clearable />
        <Textarea
          label="Disclosure labels"
          description='Your own wording per label and language, e.g. {"advertisement": {"uk": "Реклама", "en": "Ad"}}; empty: the built-in labels'
          autosize
          minRows={3}
          value={labels}
          onChange={(e) => setLabels(e.currentTarget.value)}
          error={parsed === null ? "Not valid JSON" : undefined}
          styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)" } }}
        />
        <Switch label="Check every published placement live once a day" checked={form.daily_verify} onChange={(e) => set("daily_verify", e.currentTarget.checked)} />
        <Group justify="space-between">
          <Text size="xs" c="dimmed">
            The prompts are in AI prompts → Link placement.
          </Text>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={parsed === null}>
            Save
          </Button>
        </Group>
      </Stack>
    </Card>
  );
}

export default function SettingsTab() {
  const settings = useQuery({ queryKey: ["lp-settings"], queryFn: () => api<LpSettings>("/link-placement/settings/") });
  if (!settings.data) return <QueryState query={settings} what="the settings" />;
  return <Form initial={settings.data} />;
}
