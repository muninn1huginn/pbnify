/** A site's Brand tab: its name, colours, contacts and texts. */
import { Button, ColorInput, Group, Select, SimpleGrid, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { post, put, type BrandProfile, type SiteDetail } from "../../api";
import { StatusBadge, fmtDate, useMeta } from "../../components/common";
import { notifyOk } from "../../components/notify";

const EMPTY_BRAND: BrandProfile = {
  brand_name: "",
  tagline: "",
  cosmetic_niche: "skincare",
  market: "",
  locale: "en",
  target_audience: "",
  positioning: "",
  tone_of_voice: "",
  primary_color: "#7a4b5c",
  secondary_color: "#f6efe9",
  accent_color: "#c58b6b",
  font_heading: "Playfair Display",
  font_body: "Inter",
  content_constraints: "",
  contacts: {},
  verified_business_facts: {},
  legal_disclosures: "",
};

function kvToText(o: Record<string, string>) {
  return Object.entries(o)
    .map(([k, v]) => `${k}: ${v}`)
    .join("\n");
}

function textToKv(t: string): Record<string, string> {
  return Object.fromEntries(
    t
      .split("\n")
      .map((l) => l.split(/:(.*)/s).map((x) => x.trim()))
      .filter(([k, v]) => k && v)
      .map(([k, v]) => [k, v]),
  );
}

export function BrandTab({ site }: { site: SiteDetail }) {
  const meta = useMeta();
  const qc = useQueryClient();
  const [form, setForm] = useState<BrandProfile>(site.brand ?? { ...EMPTY_BRAND, locale: site.locale, cosmetic_niche: site.has_ai ? "" : "skincare" });
  const [contacts, setContacts] = useState(kvToText(site.brand?.contacts ?? {}));
  const [facts, setFacts] = useState(kvToText(site.brand?.verified_business_facts ?? {}));
  const set = (k: keyof BrandProfile) => (v: string) => setForm({ ...form, [k]: v });
  const ev = (k: keyof BrandProfile) => (e: { currentTarget: { value: string } }) => set(k)(e.currentTarget.value);
  const invalidate = () => qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
  const save = useMutation({
    mutationFn: () => put<BrandProfile>(`/sites/${site.id}/brand/`, { ...form, contacts: textToKv(contacts), verified_business_facts: textToKv(facts) }),
    onSuccess: (b) => (setForm(b), notifyOk("Brand profile saved"), invalidate()),
  });
  const approve = useMutation({
    mutationFn: () => post<BrandProfile>(`/sites/${site.id}/approve_brand/`),
    onSuccess: (b) => (setForm(b), notifyOk("Brand profile approved"), invalidate()),
  });
  return (
    <Stack>
      <Group>
        {form.approval_status && <StatusBadge value={form.approval_status} />}
        {form.approved_at && (
          <Text size="xs" c="dimmed">
            approved {fmtDate(form.approved_at)}
          </Text>
        )}
      </Group>
      <SimpleGrid cols={{ base: 1, sm: 2, md: site.has_ai ? 3 : 4 }}>
        <TextInput label="Brand name" required value={form.brand_name} onChange={ev("brand_name")} />
        {!site.has_ai && <Select label="Cosmetic niche" data={meta.data?.niches ?? []} value={form.cosmetic_niche} onChange={(v) => set("cosmetic_niche")(v ?? "")} />}
        <TextInput label="Market (ISO)" required value={form.market} onChange={ev("market")} placeholder="UA, PL, DE…" />
        <TextInput label="Locale" required value={form.locale} onChange={ev("locale")} />
      </SimpleGrid>
      <TextInput label="Tagline" value={form.tagline} onChange={ev("tagline")} />
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Textarea label="Target audience" autosize minRows={2} value={form.target_audience} onChange={ev("target_audience")} />
        <Textarea label="Positioning" autosize minRows={2} value={form.positioning} onChange={ev("positioning")} />
      </SimpleGrid>
      <TextInput label="Tone of voice" value={form.tone_of_voice} onChange={ev("tone_of_voice")} />
      <SimpleGrid cols={{ base: 1, sm: 3, md: 5 }}>
        <ColorInput label="Primary" value={form.primary_color} onChange={set("primary_color")} />
        <ColorInput label="Secondary" value={form.secondary_color} onChange={set("secondary_color")} />
        <ColorInput label="Accent" value={form.accent_color} onChange={set("accent_color")} />
        <TextInput label="Heading font" value={form.font_heading} onChange={ev("font_heading")} />
        <TextInput label="Body font" value={form.font_body} onChange={ev("font_body")} />
      </SimpleGrid>
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Textarea
          label="Contacts"
          description="Real contacts only, one per line as “Label: value”. Empty = no contacts page."
          autosize
          minRows={3}
          value={contacts}
          onChange={(e) => setContacts(e.currentTarget.value)}
        />
        <Textarea
          label="Verified business facts"
          description="“Fact: source” per line. Only these facts are ever published."
          autosize
          minRows={3}
          value={facts}
          onChange={(e) => setFacts(e.currentTarget.value)}
        />
      </SimpleGrid>
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <Textarea label="Content constraints" autosize minRows={2} value={form.content_constraints} onChange={ev("content_constraints")} />
        <Textarea label="Legal disclosures" autosize minRows={2} value={form.legal_disclosures} onChange={ev("legal_disclosures")} />
      </SimpleGrid>
      <Group>
        <Button onClick={() => save.mutate()} loading={save.isPending}>
          Save
        </Button>
        <Button variant="light" color="teal" onClick={() => approve.mutate()} disabled={!form.id || form.approval_status === "approved"} loading={approve.isPending}>
          Approve
        </Button>
        <Text size="xs" c="dimmed">
          Editing an approved profile returns it to “proposed”; launch requires approval.
        </Text>
      </Group>
    </Stack>
  );
}
