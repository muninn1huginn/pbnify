import { ActionIcon, Badge, Button, FileButton, Group, NumberInput, Radio, Stack, Table, Text, Textarea, TextInput, Tooltip } from "@mantine/core";
import { IconFileImport, IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { post, postForm, type AiKeyword } from "../../api";
import { notifyError, notifyOk } from "../../components/notify";

/** Adds parsed keywords after the existing ones; the same keyword (any case) is never added twice. */
function merge(current: AiKeyword[], found: AiKeyword[]): AiKeyword[] {
  const seen = new Set(current.map((k) => k.keyword.toLowerCase()));
  const added = found.filter((k) => !seen.has(k.keyword.toLowerCase()) && seen.add(k.keyword.toLowerCase()));
  return [...current, ...added.map((k) => ({ keyword: k.keyword, volume: k.volume, primary: false }))];
}

/** A keyword list: typed one by one, pasted (`keyword;volume` per line) or imported from a CSV export.
 * With `primary`, one keyword is marked as the page's primary (Title, H1 and URL). */
export function KeywordsEditor({ value, onChange, primary = false, disabled = false }: { value: AiKeyword[]; onChange: (k: AiKeyword[]) => void; primary?: boolean; disabled?: boolean }) {
  const [one, setOne] = useState("");
  const [volume, setVolume] = useState<string | number>("");
  const [paste, setPaste] = useState("");
  const parse = useMutation({
    mutationFn: (input: string | File) => {
      if (typeof input === "string") return post<AiKeyword[]>("/ai-generator/keywords/parse/", { text: input });
      const form = new FormData();
      form.append("file", input);
      return postForm<AiKeyword[]>("/ai-generator/keywords/parse/", form);
    },
    onSuccess: (found) => {
      onChange(merge(value, found));
      setPaste("");
      notifyOk(`${found.length} keywords read`);
    },
    onError: notifyError,
  });
  const set = (i: number, k: Partial<AiKeyword>) => onChange(value.map((x, n) => (n === i ? { ...x, ...k } : x)));
  const addOne = () => {
    if (!one.trim()) return;
    onChange(merge(value, [{ keyword: one.trim(), volume: volume === "" ? null : Number(volume) }]));
    setOne("");
    setVolume("");
  };
  const main = value.findIndex((k) => k.primary);

  return (
    <Stack gap="xs">
      {value.length > 0 && (
        <Table withTableBorder striped verticalSpacing={4}>
          <Table.Thead>
            <Table.Tr>
              {primary && <Table.Th w={70}>Primary</Table.Th>}
              <Table.Th>Keyword</Table.Th>
              <Table.Th w={130}>Volume / month</Table.Th>
              <Table.Th w={40} />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {value.map((k, i) => (
              <Table.Tr key={k.keyword}>
                {primary && (
                  <Table.Td>
                    <Radio size="xs" checked={i === main} disabled={disabled} onChange={() => onChange(value.map((x, n) => ({ ...x, primary: n === i })))} aria-label="Primary" />
                  </Table.Td>
                )}
                <Table.Td>
                  {k.keyword} {primary && i === main && <Badge size="xs">Title · H1 · URL</Badge>}
                </Table.Td>
                <Table.Td>
                  <NumberInput size="xs" min={0} value={k.volume ?? ""} disabled={disabled} onChange={(v) => set(i, { volume: v === "" ? null : Number(v) })} placeholder="?" />
                </Table.Td>
                <Table.Td>
                  <ActionIcon variant="subtle" color="red" size="sm" disabled={disabled} onClick={() => onChange(value.filter((_, n) => n !== i))} aria-label="Remove">
                    <IconTrash size={14} />
                  </ActionIcon>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
      <Group align="end" gap="xs">
        <TextInput label="Keyword" value={one} onChange={(e) => setOne(e.currentTarget.value)} onKeyDown={(e) => e.key === "Enter" && addOne()} disabled={disabled} style={{ flex: 1 }} />
        <NumberInput label="Volume" min={0} value={volume} onChange={setVolume} disabled={disabled} w={110} />
        <Button variant="light" leftSection={<IconPlus size={14} />} onClick={addOne} disabled={disabled || !one.trim()}>
          Add
        </Button>
      </Group>
      <Textarea
        label="Paste a list"
        description="One per line: keyword;volume (also comma, tab or |). A CSV export with a header (Keyword, Search volume…) works too."
        autosize
        minRows={2}
        maxRows={8}
        value={paste}
        disabled={disabled}
        onChange={(e) => setPaste(e.currentTarget.value)}
      />
      <Group gap="xs">
        <Button size="xs" variant="light" onClick={() => parse.mutate(paste)} disabled={disabled || !paste.trim()} loading={parse.isPending && typeof parse.variables === "string"}>
          Add the pasted keywords
        </Button>
        <FileButton onChange={(f) => f && parse.mutate(f)} accept=".csv,text/csv,text/plain">
          {(props) => (
            <Tooltip label="UTF-8 CSV with a keyword column and, optionally, a volume column">
              <Button {...props} size="xs" variant="default" leftSection={<IconFileImport size={14} />} disabled={disabled} loading={parse.isPending && typeof parse.variables !== "string"}>
                Import CSV
              </Button>
            </Tooltip>
          )}
        </FileButton>
        <Text size="xs" c="dimmed">
          {value.length} keywords
        </Text>
      </Group>
    </Stack>
  );
}
