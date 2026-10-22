import { ActionIcon, Alert, Anchor, Badge, Box, Button, Card, Group, List, SimpleGrid, Stack, Text, Textarea, TextInput, Title } from "@mantine/core";
import { IconExternalLink, IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { post, type AiHeaderButton, type AiRunDetail, type AiSpec } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";
import { errorsOf, msg, useSaveSpec, type Errors } from "./Settings";
import { RUN_ACTIVE, useAiInvalidate } from "./shared";

const MAX_BUTTONS = 3;

/** How the site looks: the operator describes it and sets the header buttons; Claude designs the rest. Only the
 * design is redone here, never the pages. */
export function DesignSection({ siteId, spec, run }: { siteId: number; spec: AiSpec; run: AiRunDetail | null }) {
  const invalidate = useAiInvalidate();
  const [brief, setBrief] = useState(spec.design_brief);
  const [buttons, setButtons] = useState<AiHeaderButton[]>(spec.header_buttons ?? []);
  const [errors, setErrors] = useState<Errors>({});
  const save = useSaveSpec(siteId);
  const generate = useMutation({
    mutationFn: async () => {
      await save.mutateAsync({ design_brief: brief, header_buttons: buttons });
      if (run) await post(`/ai-generator/runs/${run.id}/redesign/`, {});
    },
    onSuccess: () => {
      setErrors({});
      notifyOk(run ? "New design ready: the preview is on the right" : "Saved: the site is designed when it is generated");
      invalidate();
    },
    onError: (e) => {
      setErrors(errorsOf(e));
      if (!Object.keys(errorsOf(e)).length) notifyError(e);
    },
  });
  const setButton = (i: number, patch: Partial<AiHeaderButton>) => setButtons((bs) => bs.map((b, j) => (j === i ? { ...b, ...patch } : b)));
  const busy = !!run && RUN_ACTIVE.includes(run.status);
  const canDesign = brief.trim() || buttons.length;
  const d = run?.design;
  const preview = run?.releases.find((r) => r.status !== "superseded" && r.preview_url) ?? null;

  return (
    <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="lg">
      <Stack>
        <Card withBorder padding="lg">
          <Title order={4}>Style</Title>
          <Text size="sm" c="dimmed" mb="sm">
            Describe the look in your own words. Claude picks the colours, fonts and layout and writes the CSS.
          </Text>
          <Textarea
            autosize
            minRows={4}
            maxLength={2000}
            placeholder="Casino style: dark background, gold and red accents, bold headings, glowing buttons"
            value={brief}
            onChange={(e) => setBrief(e.currentTarget.value)}
            error={msg(errors.design_brief)}
          />
        </Card>

        <Card withBorder padding="lg">
          <Group justify="space-between" mb={4}>
            <Title order={4}>Header buttons</Title>
            <Button size="xs" variant="light" leftSection={<IconPlus size={14} />} disabled={buttons.length >= MAX_BUTTONS} onClick={() => setButtons([...buttons, { label: "", href: "https://" }])}>
              Add
            </Button>
          </Group>
          <Text size="sm" c="dimmed" mb="sm">
            E.g. Sign up and Log in. The first one is the main action. Up to {MAX_BUTTONS}.
          </Text>
          <Stack gap="xs">
            {buttons.map((b, i) => (
              <Group key={i} gap="xs" wrap="nowrap" align="flex-start">
                <TextInput placeholder="Sign up" value={b.label} onChange={(e) => setButton(i, { label: e.currentTarget.value })} w={150} maxLength={40} />
                <TextInput placeholder="https://…" value={b.href} onChange={(e) => setButton(i, { href: e.currentTarget.value.trim() })} style={{ flex: 1 }} />
                <ActionIcon variant="subtle" color="red" size="lg" aria-label="Remove" onClick={() => setButtons(buttons.filter((_, j) => j !== i))}>
                  <IconTrash size={16} />
                </ActionIcon>
              </Group>
            ))}
            {!buttons.length && (
              <Text size="sm" c="dimmed">
                No buttons.
              </Text>
            )}
            {errors.header_buttons && (
              <Text size="sm" c="red">
                {msg(errors.header_buttons)}
              </Text>
            )}
          </Stack>
        </Card>

        <Group justify="space-between">
          <Text size="sm" c="dimmed" maw={360}>
            {run ? "Only the design is redone: the pages stay as they are." : "The site is designed when you generate it in Content."}
          </Text>
          <Button onClick={() => generate.mutate()} loading={generate.isPending} disabled={!canDesign || busy}>
            {run ? "Generate design" : "Save"}
          </Button>
        </Group>

        {d && d.not_done.length > 0 && (
          <Alert color="yellow" variant="light" title="Claude could not do">
            <List size="sm">
              {d.not_done.map((x) => (
                <List.Item key={x}>{x}</List.Item>
              ))}
            </List>
          </Alert>
        )}
        {d && d.problems.length > 0 && (
          <Alert color="red" variant="light" title="Left out (invalid or unsafe)">
            <List size="sm">
              {d.problems.map((x) => (
                <List.Item key={x}>{x}</List.Item>
              ))}
            </List>
          </Alert>
        )}
      </Stack>

      <Card withBorder padding={0} style={{ overflow: "hidden", minHeight: 420 }}>
        <Group justify="space-between" px="md" py="xs" style={{ borderBottom: "1px solid var(--mantine-color-default-border)" }}>
          <Group gap="xs">
            <Text fw={600} size="sm">
              Preview
            </Text>
            {d?.revision && <Badge variant="light">design v{d.revision}</Badge>}
          </Group>
          {preview?.preview_url && (
            <Anchor href={preview.preview_url} target="_blank" size="sm">
              <Group gap={4}>
                Open <IconExternalLink size={14} />
              </Group>
            </Anchor>
          )}
        </Group>
        {preview?.preview_url ? (
          <Box component="iframe" key={preview.id} src={preview.preview_url} title="Site preview" style={{ border: 0, width: "100%", height: 640, display: "block", background: "white" }} />
        ) : (
          <Stack align="center" justify="center" h={380} px="lg">
            <Text c="dimmed" ta="center" size="sm">
              {run ? "Generate the design (or build a preview in Publish) to see the site here." : "The preview appears once the site is generated."}
            </Text>
          </Stack>
        )}
      </Card>
    </SimpleGrid>
  );
}
