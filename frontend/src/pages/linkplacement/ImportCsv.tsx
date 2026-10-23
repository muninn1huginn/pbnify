/** Placements from a CSV file into a plan: checked whole (a verdict per row), then made all at once and, if asked,
 * prepared in the background. Nothing is made while a row has an error or an unconfirmed duplicate. */
import { Alert, Badge, Button, Checkbox, Code, FileButton, Group, Modal, ScrollArea, Stack, Table, Text, Textarea } from "@mantine/core";
import { IconUpload } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { post, type LpImportResult } from "../../api";
import { notifyOk } from "../../components/notify";
import { useInvalidate } from "./shared";

const SAMPLE = `acceptor,anchor,donor,type,page_url,topic,path,nav,disclosure,link_kind
Leaf shop,tea shop,example.com,homepage,,,,,,
https://leaf.example/,green tea,example.com,existing_page,/guides/green-tea/,,,,,
Leaf shop,oolong guide,example.com,new_page,,Oolong for beginners,/oolong/,footer,advertisement,sponsored`;

export function ImportCsv({ plan, onClose }: { plan: number; onClose: () => void }) {
  const invalidate = useInvalidate();
  const [csv, setCsv] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [run, setRun] = useState(true);
  const [result, setResult] = useState<LpImportResult | null>(null);
  const send = useMutation({
    mutationFn: (dryRun: boolean) => post<LpImportResult>(`/link-placement/plans/${plan}/import/`, { csv, dry_run: dryRun, confirm_duplicates: confirm, run }),
    onSuccess: (r) => {
      setResult(r);
      if (r.applied) {
        notifyOk(`${r.created.length} placement(s) made${r.started ? `, ${r.started} queued` : ""}`);
        invalidate();
        onClose();
      }
    },
  });
  const edit = (text: string) => (setCsv(text), setResult(null), setConfirm(false));
  return (
    <Modal opened onClose={onClose} title="Import placements from CSV" size="xl">
      <Stack>
        <Text size="sm" c="dimmed">
          Columns: <Code>acceptor</Code> (id, name or URL), <Code>anchor</Code>, <Code>donor</Code> (domain), and optionally <Code>type</Code> (homepage, existing_page, new_page),{" "}
          <Code>page_url</Code>, <Code>topic</Code>, <Code>path</Code>, <Code>nav</Code>, <Code>disclosure</Code>, <Code>link_kind</Code>. Up to 500 rows.
        </Text>
        <Group>
          <FileButton onChange={(file) => file?.text().then(edit)} accept=".csv,text/csv">
            {(props) => (
              <Button {...props} variant="light" leftSection={<IconUpload size={16} />}>
                Choose a file
              </Button>
            )}
          </FileButton>
          <Button variant="subtle" onClick={() => edit(SAMPLE)}>
            Example
          </Button>
        </Group>
        <Textarea autosize minRows={6} maxRows={14} value={csv} onChange={(e) => edit(e.currentTarget.value)} styles={{ input: { fontFamily: "var(--mantine-font-family-monospace)", fontSize: 12 } }} />
        {result && (
          <>
            <Alert color={result.errors ? "red" : result.duplicates ? "orange" : "teal"} variant="light">
              {result.rows.length} row(s): {result.errors} with errors, {result.duplicates} looking like duplicates. {result.why}
            </Alert>
            <ScrollArea.Autosize mah={320}>
              <Table verticalSpacing={4} fz="sm">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Line</Table.Th>
                    <Table.Th>Donor</Table.Th>
                    <Table.Th>Acceptor</Table.Th>
                    <Table.Th>Anchor</Table.Th>
                    <Table.Th>Where</Table.Th>
                    <Table.Th>Verdict</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {result.rows.map((r) => (
                    <Table.Tr key={r.line}>
                      <Table.Td>{r.line}</Table.Td>
                      <Table.Td>{r.donor}</Table.Td>
                      <Table.Td>{r.acceptor}</Table.Td>
                      <Table.Td>{r.anchor}</Table.Td>
                      <Table.Td>
                        {r.type} {r.page}
                      </Table.Td>
                      <Table.Td>
                        {r.ok && !r.duplicates.length && <Badge color="teal">ok</Badge>}
                        {Object.entries(r.errors).map(([k, v]) => (
                          <Text key={k} size="xs" c="red">
                            {k}: {v}
                          </Text>
                        ))}
                        {r.duplicates.map((d) => (
                          <Text key={d.reason} size="xs" c={d.blocking ? "orange" : "dimmed"}>
                            {d.reason}
                          </Text>
                        ))}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </ScrollArea.Autosize>
          </>
        )}
        <Group justify="space-between">
          <Group>
            <Checkbox label="Prepare them right away" checked={run} onChange={(e) => setRun(e.currentTarget.checked)} />
            {!!result?.duplicates && <Checkbox label="Import the duplicates too" checked={confirm} onChange={(e) => setConfirm(e.currentTarget.checked)} />}
          </Group>
          <Group>
            <Button variant="light" onClick={() => send.mutate(true)} loading={send.isPending && send.variables === true} disabled={!csv.trim()}>
              Check
            </Button>
            <Button
              onClick={() => send.mutate(false)}
              loading={send.isPending && send.variables === false}
              disabled={!result || !!result.errors || (!!result.duplicates && !confirm)}
            >
              Import
            </Button>
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}
