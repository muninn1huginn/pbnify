/** A page of the main language translated into the site's languages it lacks (aigen/services/locales.py): which ones,
 * what it would cost and what stops it, before anything is spent. The Page Manager runs the translation itself. */
import { Alert, Button, Checkbox, Group, Modal, Stack, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { type ManagedPage, visualApi } from "./api";

export default function TranslatePage({
  site,
  page,
  pending,
  error,
  onClose,
  onTranslate,
}: {
  site: number;
  /** the page to translate; null: closed */
  page: ManagedPage | null;
  pending: boolean;
  error: string;
  onClose: () => void;
  onTranslate: (locales: string[]) => void;
}) {
  const [locales, setLocales] = useState<string[]>([]);
  useEffect(() => setLocales(page ? [...page.untranslated] : []), [page]);
  const estimate = useQuery({
    queryKey: ["visual", site, "translation-estimate", page?.path, locales],
    queryFn: () => visualApi.translationEstimate(site, page!.path, locales),
    enabled: !!page && locales.length > 0,
  });
  const problems = estimate.data?.problems ?? [];
  return (
    <Modal opened={!!page} onClose={onClose} title={`Translate «${page?.title}»`} zIndex={400}>
      {page && (
        <Stack gap="xs">
          <Checkbox.Group label="Into" value={locales} onChange={setLocales}>
            <Group gap="xs" mt={4}>
              {page.untranslated.map((l) => (
                <Checkbox key={l} value={l} label={l} />
              ))}
            </Group>
          </Checkbox.Group>
          <Text size="xs" c="dimmed">
            From the page as saved. A page made in the editor keeps its layout, only its texts are translated; each language&apos;s page is checked like any and goes live with the next release.
          </Text>
          {estimate.data && <Text size="sm">About ${estimate.data.usd} (an estimate)</Text>}
          {(error || !!problems.length) && (
            <Alert color="red" variant="light" p={6}>
              <Text size="xs">{error || problems.join("; ")}</Text>
            </Alert>
          )}
          <Button size="xs" loading={pending} disabled={!locales.length || !estimate.data || !!problems.length} onClick={() => onTranslate(locales)}>
            Translate
          </Button>
        </Stack>
      )}
    </Modal>
  );
}
