/** A site's Internal Linking settings (the AI fallback's are the admins'). */
import { Button, Card, Group, MultiSelect, NumberInput, Select, SimpleGrid, Stack, Switch, Text, TextInput, Textarea } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { patch } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";
import type { Settings } from "./shared";

const lines = (v: string) => v.split("\n").map((x) => x.trim()).filter(Boolean);

export default function SettingsPanel({ siteId, settings }: { siteId: number; settings: Settings }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<Settings>(settings);
  const set = <K extends keyof Settings>(k: K, v: Settings[K]) => setForm((f) => ({ ...f, [k]: v }));
  const save = useMutation({
    mutationFn: () => {
      // what the server says about the form (not settings), and the AI fields unless this user may set them
      const readOnly = new Set(["can_edit_ai", "anchor_choices", "signals", "site"]);
      const sent = Object.fromEntries(Object.entries(form).filter(([k]) => !readOnly.has(k) && (form.can_edit_ai || !k.startsWith("ai_"))));
      return patch<Settings>(`/interlinking/settings/${siteId}/`, sent);
    },
    onSuccess: (s) => (setForm(s), notifyOk("Settings saved"), qc.invalidateQueries({ queryKey: ["interlinking", siteId] })),
    onError: notifyError,
  });
  const num = (k: keyof Settings, label: string, opts: { min?: number; max?: number; step?: number; decimalScale?: number } = {}) => (
    <NumberInput label={label} value={form[k] as number} onChange={(v) => set(k, Number(v) as never)} min={opts.min ?? 0} max={opts.max} step={opts.step} decimalScale={opts.decimalScale} />
  );
  return (
    <Stack maw={900}>
      <Group>
        <Switch label="Internal linking on for this site" checked={form.enabled} onChange={(e) => set("enabled", e.currentTarget.checked)} />
        <Select label="Mode" w={300} value={form.mode} onChange={(v) => set("mode", (v ?? "suggest") as Settings["mode"])} data={[{ value: "analyze", label: "Analyze: report only" }, { value: "suggest", label: "Suggest: proposals wait for approval" }, { value: "auto", label: "Auto: safe proposals applied" }]} />
        <Select label="After applying" w={340} value={form.publish} onChange={(v) => set("publish", (v ?? "draft") as Settings["publish"])} data={[{ value: "draft", label: "Leave drafts (published from Content)" }, { value: "publish", label: "Publish (only with the publish right)" }]} />
      </Group>
      <SimpleGrid cols={{ base: 2, md: 4 }}>
        {num("max_links_per_run", "New links a run")}
        {num("max_links_per_source", "New links a page gets")}
        {num("max_links_per_target", "New links to a page")}
        {num("max_content_links", "A page with this many text links gets none")}
        {num("min_score", "Minimum score", { max: 1, step: 0.05, decimalScale: 2 })}
        {num("auto_min_score", "Auto: minimum score", { max: 1, step: 0.05, decimalScale: 2 })}
        {num("anchor_repeat_share", "Warn when one anchor is this share", { max: 1, step: 0.05, decimalScale: 2 })}
        {num("rescan_hours", "Parse an unchanged page again after (hours)")}
        {num("schedule_hours", "A run in this mode every (hours; 0: off)")}
        {num("min_inbound", "Report pages with fewer inbound links")}
        {num("max_outbound", "Report pages with more links")}
        {num("max_depth", "Report pages deeper than (clicks)")}
      </SimpleGrid>
      <Card withBorder padding="sm">
        <Text size="sm" fw={600} mb={4}>
          Signal weights (normalised to 1)
        </Text>
        <SimpleGrid cols={{ base: 2, md: 5 }}>
          {form.signals.map((k) => (
            <NumberInput key={k} label={k} value={form.weights[k] ?? 0} min={0} step={0.05} decimalScale={2} onChange={(v) => set("weights", { ...form.weights, [k]: Number(v) })} />
          ))}
        </SimpleGrid>
      </Card>
      <MultiSelect label="Anchor types, in order of preference" data={form.anchor_choices.filter((a) => a !== "custom")} value={form.anchor_types} onChange={(v) => set("anchor_types", v)} />
      <SimpleGrid cols={{ base: 1, md: 3 }}>
        <Textarea label="Only these paths (one prefix a line; empty: all)" autosize minRows={3} value={form.include_paths.join("\n")} onChange={(e) => set("include_paths", lines(e.currentTarget.value))} />
        <Textarea label="Never these paths" autosize minRows={3} value={form.exclude_paths.join("\n")} onChange={(e) => set("exclude_paths", lines(e.currentTarget.value))} />
        <Textarea label="Query parameters that make no new page (a prefix ends with _)" autosize minRows={3} value={form.strip_query.join("\n")} onChange={(e) => set("strip_query", lines(e.currentTarget.value))} />
      </SimpleGrid>
      <Group>
        <TextInput label="Page types linked (comma separated; empty: all)" w={360} value={form.page_types.join(", ")} onChange={(e) => set("page_types", e.currentTarget.value.split(",").map((x) => x.trim()).filter(Boolean))} />
        <Switch label="Propose links to noindex pages" checked={form.link_noindex} onChange={(e) => set("link_noindex", e.currentTarget.checked)} />
      </Group>
      <Card withBorder padding="sm">
        <Text size="sm" fw={600}>
          AI fallback
        </Text>
        <Text size="xs" c="dimmed" mb="xs">
          Not used by any run yet: links are found without a language model. Off, with a budget of zero calls; admins set it.
        </Text>
        <Group>
          <Switch label="Enabled" disabled={!form.can_edit_ai} checked={form.ai_enabled} onChange={(e) => set("ai_enabled", e.currentTarget.checked)} />
          <NumberInput label="Calls a run" w={130} disabled={!form.can_edit_ai} value={form.ai_max_calls_per_run} min={0} onChange={(v) => set("ai_max_calls_per_run", Number(v))} />
          <TextInput label="Cost a run, $" w={130} disabled={!form.can_edit_ai} value={form.ai_max_cost_per_run} onChange={(e) => set("ai_max_cost_per_run", e.currentTarget.value)} />
          <NumberInput label="Tokens a call" w={130} disabled={!form.can_edit_ai} value={form.ai_max_tokens_per_call} min={0} onChange={(v) => set("ai_max_tokens_per_call", Number(v))} />
        </Group>
      </Card>
      <Group>
        <Button onClick={() => save.mutate()} loading={save.isPending}>
          Save settings
        </Button>
      </Group>
    </Stack>
  );
}
