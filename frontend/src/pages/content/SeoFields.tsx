/** Title, meta description (and an AI page's summary), with what a search result would show of them. */
import { Card, Group, Stack, Text, TextInput, Textarea } from "@mantine/core";

import type { Doc } from "./api";

const TITLE_SHOWN = 60;
const DESCRIPTION_SHOWN = 160;

function Count({ n, max }: { n: number; max: number }) {
  return (
    <Text size="xs" c={n === 0 ? "orange.7" : n > max ? "red.7" : "dimmed"}>
      {n}/{max}
    </Text>
  );
}

export default function SeoFields({ doc, fields, url, onChange }: { doc: Doc; fields: string[]; url: string; onChange: (d: Doc) => void }) {
  const cut = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1).trimEnd()}…` : s);
  return (
    <Stack gap="xs">
      <TextInput
        label={
          <Group gap={6} justify="space-between" w="100%">
            <span>Title</span>
            <Count n={doc.title.length} max={TITLE_SHOWN} />
          </Group>
        }
        labelProps={{ style: { width: "100%" } }}
        value={doc.title}
        onChange={(e) => onChange({ ...doc, title: e.currentTarget.value })}
        withAsterisk
      />
      <Textarea
        label={
          <Group gap={6} justify="space-between" w="100%">
            <span>Meta description</span>
            <Count n={doc.description.length} max={DESCRIPTION_SHOWN} />
          </Group>
        }
        labelProps={{ style: { width: "100%" } }}
        autosize
        minRows={2}
        value={doc.description}
        onChange={(e) => onChange({ ...doc, description: e.currentTarget.value })}
      />
      {fields.includes("summary") && (
        <Textarea label="Summary (under the heading)" autosize minRows={2} value={doc.summary ?? ""} onChange={(e) => onChange({ ...doc, summary: e.currentTarget.value })} />
      )}
      <Card withBorder padding="sm" radius="sm">
        <Text size="xs" c="dimmed" mb={4}>
          In search results
        </Text>
        <Text size="xs" c="teal.8" style={{ wordBreak: "break-all" }}>
          {url}
        </Text>
        <Text size="md" c="blue.8" lh={1.3}>
          {cut(doc.title || "Untitled", TITLE_SHOWN)}
        </Text>
        <Text size="sm" c="dimmed" lh={1.4}>
          {doc.description ? cut(doc.description, DESCRIPTION_SHOWN) : "No description: the search engine picks a piece of the text."}
        </Text>
      </Card>
    </Stack>
  );
}
