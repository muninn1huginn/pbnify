import {
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  List,
  NumberInput,
  Paper,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Stepper,
  Switch,
  Table,
  TagsInput,
  Text,
  Textarea,
  TextInput,
} from "@mantine/core";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError, post, put, type AiEstimate, type AiMeta, type AiRunDetail, type AiSpec } from "../../api";
import { notifyError } from "../../components/notify";
import { KeywordsEditor } from "./Keywords";
import { MediaLibrary } from "./Media";
import { ResearchPanel } from "./Research";
import { money, useAiInvalidate } from "./shared";

const DEFAULTS: Omit<AiSpec, "site"> = {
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
  primary_locale: "uk-UA",
  extra_locales: [],
  x_default: true,
  page_target: 10,
  page_mix: {},
  design_brief: "",
  model: "",
  tone: "",
  length: "medium",
  forbidden_claims: "",
  quality_threshold: 70,
  budget_cap_usd: "20",
  review_blueprint: false,
};
const STEP_OF: Record<string, number> = {
  brand_name: 0, topic: 0, facts: 0, contacts: 0,
  primary_locale: 1, extra_locales: 1, countries: 1,
  keywords: 2,
  page_target: 3, page_mix: 3,
  design_brief: 4,
  model: 6, budget_cap_usd: 6, quality_threshold: 6,
};
const MIX_ORDER = ["home", "category", "article", "about", "contact", "legal", "custom"];

type Errors = Record<string, string[] | string>;

function errorsOf(e: unknown): Errors {
  if (e instanceof ApiError && e.body && typeof e.body === "object") {
    const errors = (e.body as { errors?: unknown }).errors;
    if (errors && typeof errors === "object" && !Array.isArray(errors)) return errors as Errors;
  }
  return {};
}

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

const msg = (v: string[] | string | undefined) => (Array.isArray(v) ? v.join(" ") : v);

export function SpecWizard({
  siteId,
  spec,
  defaultMix,
  meta,
  onStarted,
  onCancel,
}: {
  siteId: number;
  spec: AiSpec | null;
  defaultMix: Record<string, number>;
  meta: AiMeta;
  onStarted: (run: AiRunDetail) => void;
  onCancel?: () => void;
}) {
  const invalidate = useAiInvalidate();
  const [form, setForm] = useState<Omit<AiSpec, "site">>(() => ({ ...DEFAULTS, ...(spec ?? {}) }));
  const [active, setActive] = useState(0);
  const [facts, setFacts] = useState(() => kvToText(form.facts));
  const [contacts, setContacts] = useState(() => kvToText(form.contacts));
  const [errors, setErrors] = useState<Errors>({});
  const [estimate, setEstimate] = useState<AiEstimate | null>(null);
  const [key] = useState(() => `wizard-${Date.now()}-${Math.random().toString(36).slice(2)}`);
  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) => {
    setForm((f) => ({ ...f, [k]: v }));
    setEstimate(null);
  };
  const ownMix = Object.keys(form.page_mix).length > 0;
  const mix = ownMix ? form.page_mix : defaultMix;
  const mixTotal = Object.values(mix).reduce((a, b) => a + b, 0);
  const locales = [form.primary_locale, ...form.extra_locales.filter((l) => l !== form.primary_locale)];

  /** The research needs the spec saved (its keywords and country), without an estimate. */
  const saveSpec = async () => {
    try {
      await put(`/ai-generator/sites/${siteId}/spec/`, { ...form, facts: textToKv(facts), contacts: textToKv(contacts) });
      setErrors({});
      invalidate();
    } catch (e) {
      setErrors(errorsOf(e));
      throw e;
    }
  };
  const save = useMutation({
    mutationFn: async () => {
      await put(`/ai-generator/sites/${siteId}/spec/`, { ...form, facts: textToKv(facts), contacts: textToKv(contacts) });
      return post<AiEstimate>(`/ai-generator/sites/${siteId}/estimate/`);
    },
    onSuccess: (est) => {
      setErrors({});
      setEstimate(est);
      invalidate();
    },
    onError: (e) => {
      const errs = errorsOf(e);
      setErrors(errs);
      const first = Object.keys(errs).map((k) => STEP_OF[k] ?? 0).sort()[0];
      if (first !== undefined && Object.keys(errs).length) setActive(first);
      else notifyError(e);
    },
  });
  const start = useMutation({
    mutationFn: () => post<AiRunDetail>(`/ai-generator/sites/${siteId}/runs/`, { idempotency_key: key }),
    onSuccess: (run) => {
      invalidate();
      onStarted(run);
    },
    onError: notifyError,
  });

  return (
    <Paper withBorder p="md">
      <Stepper active={active} onStepClick={setActive} allowNextStepsSelect size="sm" wrap>
        <Stepper.Step label="Basics">
          <Stack mt="md">
            <TextInput label="Site or brand name" required value={form.brand_name} onChange={(e) => set("brand_name", e.currentTarget.value)} error={msg(errors.brand_name)} />
            <TextInput
              label="Topic"
              description="You set the topic; it is never taken from the domain or an old archive"
              required
              value={form.topic}
              onChange={(e) => set("topic", e.currentTarget.value)}
              error={msg(errors.topic)}
            />
            <TagsInput label="Subtopics" value={form.subtopics} onChange={(v) => set("subtopics", v)} placeholder="Enter to add" />
            <Textarea label="Audience" autosize minRows={2} value={form.audience} onChange={(e) => set("audience", e.currentTarget.value)} />
            <Textarea label="Content policy" description="House rules for every text" autosize minRows={2} value={form.content_policy} onChange={(e) => set("content_policy", e.currentTarget.value)} />
            <Textarea
              label="Forbidden claims"
              description="One per line. QA blocks any page that states one of them."
              autosize
              minRows={2}
              value={form.forbidden_claims}
              onChange={(e) => set("forbidden_claims", e.currentTarget.value)}
            />
            <SimpleGrid cols={{ base: 1, md: 2 }}>
              <Textarea
                label="Verified facts"
                description="“Fact: source” per line. Claude states facts about the brand only from here; empty = neutral texts."
                autosize
                minRows={3}
                value={facts}
                onChange={(e) => setFacts(e.currentTarget.value)}
                onBlur={() => set("facts", textToKv(facts))}
                error={msg(errors.facts)}
              />
              <Textarea
                label="Contacts"
                description="Real contacts only, “Label: value” per line. Empty = no contact page."
                autosize
                minRows={3}
                value={contacts}
                onChange={(e) => setContacts(e.currentTarget.value)}
                onBlur={() => set("contacts", textToKv(contacts))}
                error={msg(errors.contacts)}
              />
            </SimpleGrid>
            <Textarea
              label="Legal disclosures"
              description="Shown in the footer of every page"
              autosize
              minRows={1}
              value={form.legal_disclosures}
              onChange={(e) => set("legal_disclosures", e.currentTarget.value)}
            />
          </Stack>
        </Stepper.Step>

        <Stepper.Step label="Market">
          <Stack mt="md">
            <TagsInput
              label="Countries"
              description="ISO codes, e.g. UA, PL. The first one is where Google's results for the keywords are read."
              value={form.countries}
              onChange={(v) => set("countries", v.map((c) => c.toUpperCase()))}
            />
            <TextInput label="Primary locale" description="BCP 47, e.g. uk-UA, en, pl-PL" value={form.primary_locale} onChange={(e) => set("primary_locale", e.currentTarget.value.trim())} error={msg(errors.primary_locale)} />
            <TagsInput label="More locales" description="Translated from the primary one; each page is reviewed per locale" value={form.extra_locales} onChange={(v) => set("extra_locales", v)} error={msg(errors.extra_locales)} />
            <Switch label="x-default hreflang points at the primary locale" checked={form.x_default} onChange={(e) => set("x_default", e.currentTarget.checked)} />
            <Table withTableBorder>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Locale</Table.Th>
                  <Table.Th>URLs</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {locales.map((l, i) => (
                  <Table.Tr key={l}>
                    <Table.Td>{l}</Table.Td>
                    <Table.Td>
                      <code>{i === 0 ? "/" : `/${l.toLowerCase()}/`}…</code>
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
            <Text size="sm" c="dimmed">
              hreflang links only to translations that are actually published; an untranslated or rejected page has none.
            </Text>
          </Stack>
        </Stepper.Step>

        <Stepper.Step label="Keywords">
          <Stack mt="md">
            <Text size="sm" c="dimmed">
              The site's keywords with their monthly search volume, in the primary language ({form.primary_locale}). What happens with them:
            </Text>
            <List size="sm" type="ordered">
              <List.Item>The plan gives each page its own keywords; the primary one (title, H1, URL) belongs to one page only.</List.Item>
              <List.Item>
                For every such page: Google's top 10 in {form.countries[0] ?? "the first country"} for each keyword (DataForSEO), the competitors' pages, their H1–H4 and texts.
              </List.Item>
              <List.Item>TF-IDF of those texts: the terms and how often to use them; then Claude's H1–H4 structure and the FAQ from People also ask.</List.Item>
              <List.Item>The pages are written from all of it. The run's SEO panel shows every page's research; change it there and write a page again.</List.Item>
            </List>
            <KeywordsEditor value={form.keywords} onChange={(k) => set("keywords", k)} />
            {errors.keywords && (
              <Text size="sm" c="red">
                {msg(errors.keywords)}
              </Text>
            )}
            <ResearchPanel siteId={siteId} saveSpec={saveSpec} ready={form.keywords.length > 0 && form.countries.length > 0} />
          </Stack>
        </Stepper.Step>

        <Stepper.Step label="Structure">
          <Stack mt="md">
            <NumberInput
              label="Logical pages"
              description="5–100; each language adds its own copy of every page"
              min={5}
              max={100}
              value={form.page_target}
              onChange={(v) => {
                set("page_target", Number(v) || 5);
                set("page_mix", {});
              }}
              error={msg(errors.page_target)}
              w={220}
            />
            <Group>
              <Badge size="lg" variant="light">
                {form.page_target} logical pages
              </Badge>
              <Badge size="lg" variant="light" color="grape">
                {form.page_target * locales.length} localized URLs ({locales.length} locale{locales.length > 1 ? "s" : ""})
              </Badge>
            </Group>
            <Switch label="Set the page types myself" checked={ownMix} onChange={(e) => set("page_mix", e.currentTarget.checked ? { ...defaultMix } : {})} />
            <SimpleGrid cols={{ base: 2, sm: 4 }}>
              {MIX_ORDER.map((t) => (
                <NumberInput key={t} label={t} min={0} disabled={!ownMix} value={mix[t] ?? 0} onChange={(v) => set("page_mix", { ...mix, [t]: Number(v) || 0 })} />
              ))}
            </SimpleGrid>
            {ownMix && mixTotal !== form.page_target && (
              <Text c="red" size="sm">
                The types add up to {mixTotal}, not {form.page_target}
              </Text>
            )}
            {errors.page_mix && <Text c="red" size="sm">{msg(errors.page_mix)}</Text>}
            <Switch
              label="Let me review and edit the plan before any page is written"
              checked={form.review_blueprint}
              onChange={(e) => set("review_blueprint", e.currentTarget.checked)}
            />
          </Stack>
        </Stepper.Step>

        <Stepper.Step label="Design">
          <Stack mt="md">
            <Textarea
              label="Design instructions"
              description="Optional. How the site should look: mood, colours (exact ones as #hex), fonts, density. Claude picks the theme's settings from them; empty keeps the site's own look."
              placeholder="Calm and light, deep green as the main colour, serif headings, generous spacing"
              autosize
              minRows={3}
              maxLength={2000}
              value={form.design_brief}
              onChange={(e) => set("design_brief", e.currentTarget.value)}
              error={msg(errors.design_brief)}
            />
          </Stack>
        </Stepper.Step>

        <Stepper.Step label="Media">
          <Stack mt="md">
            <Text size="sm" c="dimmed">
              Claude writes text only. Images come from this site's library (uploads, licensed stock, generated images), are added to pages in the editor and are
              published only with confirmed rights. Pages without images stay text-only: no placeholders.
            </Text>
            <MediaLibrary siteId={siteId} meta={meta} />
          </Stack>
        </Stepper.Step>

        <Stepper.Step label="AI">
          <Stack mt="md">
            <Select
              label="Model"
              description={`Empty = the account default (${meta.default_model})`}
              clearable
              data={meta.models}
              value={form.model || null}
              onChange={(v) => set("model", v ?? "")}
              error={msg(errors.model)}
            />
            <SegmentedControl value={form.length} onChange={(v) => set("length", v)} data={meta.lengths} />
            <TextInput label="Tone" placeholder="calm, expert, plain language" value={form.tone} onChange={(e) => set("tone", e.currentTarget.value)} />
            <Group grow>
              <NumberInput label="Quality threshold (QA score)" min={0} max={100} value={form.quality_threshold} onChange={(v) => set("quality_threshold", Number(v) || 0)} />
              <NumberInput
                label="Budget cap, USD"
                description="The run pauses before a call that would pass it"
                min={0.01}
                decimalScale={2}
                value={Number(form.budget_cap_usd)}
                onChange={(v) => set("budget_cap_usd", String(v))}
                error={msg(errors.budget_cap_usd)}
              />
            </Group>
            <Text size="xs" c="dimmed">
              Prompts are the published versions at the moment the run starts (Settings → AI prompts); the run keeps them even if they change later.
            </Text>
          </Stack>
        </Stepper.Step>

        <Stepper.Step label="Review & Run">
          <Stack mt="md">
            <Button variant="light" onClick={() => save.mutate()} loading={save.isPending} w="fit-content">
              Save and estimate
            </Button>
            {estimate && <EstimateTable estimate={estimate} />}
            <Group>
              <Button onClick={() => start.mutate()} disabled={!estimate || !estimate.within_budget} loading={start.isPending}>
                Generate draft
              </Button>
              <Text size="sm" c="dimmed">
                Nothing is published: you review, approve and deploy the pages yourself.
              </Text>
            </Group>
          </Stack>
        </Stepper.Step>
      </Stepper>
      <Group justify="space-between" mt="md">
        <Group>
          {onCancel && (
            <Anchor component="button" onClick={onCancel} size="sm">
              Back to the runs
            </Anchor>
          )}
        </Group>
        <Group>
          <Button variant="default" disabled={active === 0} onClick={() => setActive((a) => a - 1)}>
            Back
          </Button>
          <Button variant="default" disabled={active === 7} onClick={() => setActive((a) => a + 1)}>
            Next
          </Button>
        </Group>
      </Group>
    </Paper>
  );
}

export function EstimateTable({ estimate }: { estimate: AiEstimate }) {
  return (
    <Stack gap="xs">
      <Group>
        <Badge variant="light">{estimate.logical_pages} logical pages</Badge>
        <Badge variant="light" color="grape">
          {estimate.localized_urls} URLs · {estimate.locales.join(", ")}
        </Badge>
        <Badge variant="light" color={estimate.within_budget ? "teal" : "red"}>
          estimate {money(estimate.usd)} of {money(estimate.budget_cap_usd)}
        </Badge>
        <Badge variant="outline">{estimate.mode === "batch" ? "Message Batches (−50%)" : "one request per page"}</Badge>
      </Group>
      <Table withTableBorder fz="sm">
        <Table.Thead>
          <Table.Tr>
            <Table.Th>Step</Table.Th>
            <Table.Th>Calls</Table.Th>
            <Table.Th>Input tokens</Table.Th>
            <Table.Th>Output tokens</Table.Th>
            <Table.Th>USD (estimate)</Table.Th>
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {estimate.steps.map((s) => (
            <Table.Tr key={s.step}>
              <Table.Td>{s.step}</Table.Td>
              <Table.Td>{s.calls}</Table.Td>
              <Table.Td>{s.input_tokens.toLocaleString()}</Table.Td>
              <Table.Td>{s.output_tokens.toLocaleString()}</Table.Td>
              <Table.Td>{money(s.usd)}</Table.Td>
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
      <Text size="xs" c="dimmed">
        An estimate ({estimate.counted_with_api ? "prompts counted by the API" : "prompts approximated"}, {estimate.model}). The ledger records what each call actually reports;
        neither is an invoice.
      </Text>
      {!estimate.within_budget && <Alert color="red">The estimate is over the budget cap: raise the cap or plan fewer pages.</Alert>}
    </Stack>
  );
}
