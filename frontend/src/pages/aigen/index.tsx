import { Alert, Button, Group, Select, Stack, Text } from "@mantine/core";
import { useState } from "react";

import { Loading } from "../../components/common";
import { MediaLibrary } from "./Media";
import { SpecWizard } from "./Wizard";
import { Workbench } from "./Workbench";
import { human, useAiMeta, useRun, useSiteSpec } from "./shared";

/** The AI Generator tab of a site: the wizard until a run exists, then the workbench of the chosen run. */
export function AiGeneratorTab({ siteId }: { siteId: number }) {
  const meta = useAiMeta();
  const spec = useSiteSpec(siteId);
  const [editing, setEditing] = useState(false);
  const [picked, setPicked] = useState<number | null>(null);
  const runs = spec.data?.runs ?? [];
  const runId = picked ?? runs[0]?.id ?? null;
  const run = useRun(runId);

  if (!meta.data || !spec.data) return <Loading />;
  if (spec.data.site_kind !== "generated") return <Alert color="gray">The AI Generator makes generated sites; this is an archive or WordPress site.</Alert>;
  if (editing || !spec.data.spec || !runs.length)
    return (
      <Stack>
        {meta.data.provider === "fake" && (
          <Alert color="grape" variant="light">
            Test mode: texts come from the built-in fake provider, not from Claude (AIGEN_PROVIDER=fake).
          </Alert>
        )}
        <SpecWizard
          siteId={siteId}
          spec={spec.data.spec}
          defaultMix={spec.data.default_mix}
          hasBrand={spec.data.has_brand}
          meta={meta.data}
          lookSeed={spec.data.look_seed}
          onStarted={(r) => {
            setPicked(r.id);
            setEditing(false);
          }}
          onCancel={runs.length ? () => setEditing(false) : undefined}
        />
      </Stack>
    );
  return (
    <Stack>
      <Group justify="space-between">
        <Group>
          <Select
            size="xs"
            w={300}
            data={runs.map((r) => ({ value: String(r.id), label: `Run #${r.id} · ${human(r.status)} · $${Number(r.cost_usd).toFixed(2)}` }))}
            value={runId ? String(runId) : null}
            onChange={(v) => setPicked(v ? Number(v) : null)}
            allowDeselect={false}
          />
          <Text size="xs" c="dimmed">
            {spec.data.spec.topic} · {spec.data.spec.page_target} pages · {[spec.data.spec.primary_locale, ...spec.data.spec.extra_locales].join(", ")}
          </Text>
        </Group>
        <Button size="xs" variant="light" onClick={() => setEditing(true)}>
          Settings and a new run
        </Button>
      </Group>
      {run.data ? <Workbench run={run.data} canApprove={meta.data.can_approve} /> : <Loading />}
      <MediaLibrary siteId={siteId} meta={meta.data} />
    </Stack>
  );
}
