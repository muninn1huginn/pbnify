import { Accordion, Button, Card, Group, NumberInput, SegmentedControl, Select, SimpleGrid, Stack, Switch, TagsInput, Text, Textarea, TextInput, Title } from "@mantine/core";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError, put, type AiMeta, type AiSpec } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";
import { useAiInvalidate } from "./shared";

export const SPEC_DEFAULTS: Omit<AiSpec, "site"> = {
  brand_name: "",
  topic: "",
  subtopics: [],
  keywords: [],
  audience: "",
  countries: [],
  content_policy: "",
  facts: {},
  contacts: {},
  legal_disclosures: "",
  primary_locale: "en",
  extra_locales: [],
  x_default: true,
  page_target: 10,
  page_mix: {},
  design_brief: "",
  header_buttons: [],
  model: "",
  tone: "",
  length: "medium",
  forbidden_claims: "",
  quality_threshold: 70,
  budget_cap_usd: "20",
  review_blueprint: false,
};
const MIX_ORDER = ["home", "category", "article", "about", "contact", "legal", "custom"];

export type Errors = Record<string, string[] | string>;

export function errorsOf(e: unknown): Errors {
  if (e instanceof ApiError && e.body && typeof e.body === "object") {
    const errors = (e.body as { errors?: unknown }).errors;
    if (errors && typeof errors === "object" && !Array.isArray(errors)) return errors as Errors;
  }
  return {};
}

export const msg = (v: string[] | string | undefined) => (Array.isArray(v) ? v.join(" ") : v);

const kvToText = (o: Record<string, string>) =>
  Object.entries(o ?? {})
    .map(([k, v]) => `${k}: ${v}`)
    .join("\n");
const textToKv = (t: string): Record<string, string> =>
  Object.fromEntries(
    t
      .split("\n")
      .map((l) => l.split(/:(.*)/s).map((x) => x.trim()))
      .filter(([k, v]) => k && v),
  );

/** Saves part of the site's settings. Saving never generates anything. */
export function useSaveSpec(siteId: number) {
  const invalidate = useAiInvalidate();
  return useMutation({
    mutationFn: (data: Partial<AiSpec>) => put<AiSpec>(`/ai-generator/sites/${siteId}/spec/`, data),
    onSuccess: () => invalidate(),
  });
}

/** What the site is about and how it is written. The main fields first; the rest folded away. */
export function SettingsSection({ siteId, spec, defaultMix, meta, onSaved }: { siteId: number; spec: AiSpec | null; defaultMix: Record<string, number>; meta: AiMeta; onSaved: () => void }) {
  const [form, setForm] = useState<Omit<AiSpec, "site">>(() => ({ ...SPEC_DEFAULTS, ...(spec ?? {}) }));
  const [facts, setFacts] = useState(() => kvToText(form.facts));
  const [contacts, setContacts] = useState(() => kvToText(form.contacts));
  const [errors, setErrors] = useState<Errors>({});
  const [dirty, setDirty] = useState(!spec);
  const save = useSaveSpec(siteId);
  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) => {
    setForm((f) => ({ ...f, [k]: v }));
    setDirty(true);
  };
  const ownMix = Object.keys(form.page_mix).length > 0;
  const mix = ownMix ? form.page_mix : defaultMix;
  const submit = () =>
    save.mutate(
      { ...form, facts: textToKv(facts), contacts: textToKv(contacts) },
      {
        onSuccess: () => {
          setErrors({});
          setDirty(false);
          notifyOk("Settings saved");
          onSaved();
        },
        onError: (e) => {
          setErrors(errorsOf(e));
          if (!Object.keys(errorsOf(e)).length) notifyError(e);
        },
      },
    );
  const advancedErrors = ["facts", "contacts", "page_mix", "model", "budget_cap_usd"].some((k) => errors[k]);

  return (
    <Stack>
      <Card withBorder padding="lg">
        <Title order={4}>The site</Title>
        <Text size="sm" c="dimmed" mb="md">
          What Claude writes about, for whom and in which language.
        </Text>
        <SimpleGrid cols={{ base: 1, sm: 2 }}>
          <TextInput label="Site name" placeholder="Plinko Guide" required value={form.brand_name} onChange={(e) => set("brand_name", e.currentTarget.value)} error={msg(errors.brand_name)} />
          <TextInput label="Topic" placeholder="How to play Plinko online" required value={form.topic} onChange={(e) => set("topic", e.currentTarget.value)} error={msg(errors.topic)} />
          <TextInput
            label="Language"
            description="e.g. es-ES, en, uk-UA"
            value={form.primary_locale}
            onChange={(e) => set("primary_locale", e.currentTarget.value.trim())}
            error={msg(errors.primary_locale)}
          />
          <TagsInput
            label="Countries"
            description="ISO codes; the first one is where Google is read"
            placeholder="ES"
            value={form.countries}
            onChange={(v) => set("countries", v.map((c) => c.toUpperCase()))}
          />
          <NumberInput
            label="Pages"
            description="3–100; home, about and privacy are always there"
            min={3}
            max={100}
            value={form.page_target}
            onChange={(v) => {
              set("page_target", Number(v) || 3);
              set("page_mix", {});
            }}
            error={msg(errors.page_target)}
          />
          <TagsInput label="More languages" description="Each page is also translated into these" value={form.extra_locales} onChange={(v) => set("extra_locales", v)} error={msg(errors.extra_locales)} />
        </SimpleGrid>
      </Card>

      <Card withBorder padding="lg">
        <Title order={4}>Writing</Title>
        <Text size="sm" c="dimmed" mb="md">
          How the texts sound.
        </Text>
        <Stack>
          <Textarea label="Audience" placeholder="Adults in Spain who are new to Plinko" autosize minRows={2} value={form.audience} onChange={(e) => set("audience", e.currentTarget.value)} />
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <TextInput label="Tone" placeholder="friendly, expert, plain language" value={form.tone} onChange={(e) => set("tone", e.currentTarget.value)} />
            <Stack gap={4}>
              <Text size="sm" fw={500}>
                Page length
              </Text>
              <SegmentedControl value={form.length} onChange={(v) => set("length", v)} data={meta.lengths} />
            </Stack>
          </SimpleGrid>
        </Stack>
      </Card>

      <Accordion variant="contained" defaultValue={advancedErrors ? "more" : null}>
        <Accordion.Item value="more">
          <Accordion.Control>More settings</Accordion.Control>
          <Accordion.Panel>
            <Stack>
              <TagsInput label="Subtopics" value={form.subtopics} onChange={(v) => set("subtopics", v)} placeholder="Enter to add" />
              <SimpleGrid cols={{ base: 1, md: 2 }}>
                <Textarea
                  label="Verified facts"
                  description="“Fact: source” per line; Claude states facts about the brand only from here"
                  autosize
                  minRows={3}
                  value={facts}
                  onChange={(e) => (setFacts(e.currentTarget.value), setDirty(true))}
                  error={msg(errors.facts)}
                />
                <Textarea
                  label="Contacts"
                  description="“Label: value” per line; empty = no contact page"
                  autosize
                  minRows={3}
                  value={contacts}
                  onChange={(e) => (setContacts(e.currentTarget.value), setDirty(true))}
                  error={msg(errors.contacts)}
                />
              </SimpleGrid>
              <Textarea label="Footer notice" description="On every page: licence, 18+, responsible gambling…" autosize minRows={1} value={form.legal_disclosures} onChange={(e) => set("legal_disclosures", e.currentTarget.value)} />
              <Textarea label="Never claim" description="One per line; a page that says one fails QA" autosize minRows={2} value={form.forbidden_claims} onChange={(e) => set("forbidden_claims", e.currentTarget.value)} />
              <Textarea label="House rules" description="For every text" autosize minRows={2} value={form.content_policy} onChange={(e) => set("content_policy", e.currentTarget.value)} />
              <Stack gap="xs">
                <Switch label="Choose the page types myself" checked={ownMix} onChange={(e) => set("page_mix", e.currentTarget.checked ? { ...defaultMix } : {})} />
                {ownMix && (
                  <SimpleGrid cols={{ base: 2, sm: 4, md: 7 }}>
                    {MIX_ORDER.map((t) => (
                      <NumberInput key={t} label={t} min={0} value={mix[t] ?? 0} onChange={(v) => set("page_mix", { ...mix, [t]: Number(v) || 0 })} />
                    ))}
                  </SimpleGrid>
                )}
                {errors.page_mix && (
                  <Text c="red" size="sm">
                    {msg(errors.page_mix)}
                  </Text>
                )}
              </Stack>
              <Switch label="Show me the site plan before any page is written" checked={form.review_blueprint} onChange={(e) => set("review_blueprint", e.currentTarget.checked)} />
              <Switch label="x-default hreflang points at the main language" checked={form.x_default} onChange={(e) => set("x_default", e.currentTarget.checked)} />
              <SimpleGrid cols={{ base: 1, sm: 3 }}>
                <Select label="Model" placeholder={`Default (${meta.default_model})`} clearable data={meta.models} value={form.model || null} onChange={(v) => set("model", v ?? "")} error={msg(errors.model)} />
                <NumberInput
                  label="Budget cap, USD"
                  description="Generation pauses before passing it"
                  min={0.01}
                  decimalScale={2}
                  value={Number(form.budget_cap_usd)}
                  onChange={(v) => set("budget_cap_usd", String(v))}
                  error={msg(errors.budget_cap_usd)}
                />
                <NumberInput label="Quality threshold" description="Minimum QA score, 0–100" min={0} max={100} value={form.quality_threshold} onChange={(v) => set("quality_threshold", Number(v) || 0)} />
              </SimpleGrid>
            </Stack>
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>

      <Group justify="space-between">
        <Text size="sm" c="dimmed">
          Saving changes nothing on the site: you generate in Content.
        </Text>
        <Button onClick={submit} loading={save.isPending} disabled={!dirty}>
          {dirty ? "Save settings" : "Saved"}
        </Button>
      </Group>
    </Stack>
  );
}
