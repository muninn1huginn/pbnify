/** The site's image library for a restored or migrated page: an image is put in the text, or in place of the selected
 * image (its size and class stay the page's). The page keeps the console's address of it, which the site's build turns
 * into its own copy (apps/cms/images.py). Uploads and the rights review are the AI Generator's library (MediaLibrary),
 * opened from here; an image whose rights are not shown keeps the page from being published. */
import { Badge, Button, Drawer, Group, Image, Modal, ScrollArea, SimpleGrid, Stack, Text, TextInput, Tooltip } from "@mantine/core";
import { IconPhotoPlus } from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import type { AiMedia } from "../../api";
import { Loading } from "../../components/common";
import { MediaLibrary, useMedia } from "../aigen/Media";
import { useAiMeta } from "../aigen/shared";

/** The address a page keeps for a library image (apps/cms/images.py EDITOR_SRC). */
export const librarySrc = (id: number) => `/api/ai-generator/media/${id}/file/`;

export default function SiteImages({
  site,
  opened,
  replacing,
  currentAlt,
  onClose,
  onPick,
  onAddress,
}: {
  site: number;
  opened: boolean;
  /** an image of the page is selected: the chosen one takes its place */
  replacing: boolean;
  currentAlt: string;
  onClose: () => void;
  onPick: (src: string, alt: string) => void;
  /** an address on the site instead (an image the restored site has already) */
  onAddress: () => void;
}) {
  const qc = useQueryClient();
  const media = useMedia(site);
  const meta = useAiMeta();
  const [library, setLibrary] = useState(false);
  const [alt, setAlt] = useState(currentAlt);
  useEffect(() => setAlt(currentAlt), [currentAlt, opened]);
  // the library as it is now: an image may have been added elsewhere since it was last shown
  useEffect(() => {
    if (opened) qc.invalidateQueries({ queryKey: ["ai-media", site] });
  }, [opened, qc, site]);
  const pick = (a: AiMedia) => onPick(librarySrc(a.id), alt.trim() || Object.values(a.alt)[0] || "");
  return (
    <Modal opened={opened} onClose={onClose} size="lg" title={replacing ? "Replace the image" : "Insert an image"}>
      <Stack gap="xs">
        <Text size="xs" c="dimmed">
          {replacing ? "The chosen image takes the selected one's place; its size on the page stays as it was." : "The image goes where the cursor is."} The page can be published once an approver confirmed
          the image's rights.
        </Text>
        <TextInput size="xs" label="Alternative text" description="What the image shows (empty: the library's own)" value={alt} onChange={(e) => setAlt(e.currentTarget.value)} />
        <Group gap="xs">
          <Button size="xs" variant="light" leftSection={<IconPhotoPlus size={14} />} onClick={() => setLibrary(true)}>
            Manage the library (upload, stock, rights)…
          </Button>
          <Button size="xs" variant="subtle" onClick={onAddress}>
            An address on the site…
          </Button>
        </Group>
        {!media.data ? (
          <Loading />
        ) : !media.data.length ? (
          <Text size="xs" c="dimmed">
            The library is empty: add an image first.
          </Text>
        ) : (
          <ScrollArea.Autosize mah={420}>
            <SimpleGrid cols={{ base: 2, sm: 4 }} spacing={6}>
              {media.data.map((a) => (
                <Stack key={a.id} gap={2} p={4} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }} data-testid={`site-image-${a.id}`}>
                  <Image src={librarySrc(a.id)} alt={a.filename} h={80} fit="cover" radius="sm" />
                  <Text size="xs" truncate title={a.filename}>
                    {a.filename}
                  </Text>
                  <Group gap={4} justify="space-between" wrap="nowrap">
                    <Tooltip label={a.problems.length ? a.problems.join("; ") : "It can be published"} multiline w={220}>
                      <Badge size="xs" variant="light" color={a.problems.length ? (a.status === "rejected" ? "red" : "yellow") : "teal"}>
                        {a.problems.length ? a.status : "ok"}
                      </Badge>
                    </Tooltip>
                    <Button size="compact-xs" variant="default" disabled={a.status === "rejected"} onClick={() => pick(a)}>
                      {replacing ? "Use here" : "Insert"}
                    </Button>
                  </Group>
                </Stack>
              ))}
            </SimpleGrid>
          </ScrollArea.Autosize>
        )}
      </Stack>
      <Drawer
        opened={library}
        onClose={() => {
          setLibrary(false);
          qc.invalidateQueries({ queryKey: ["ai-media", site] });
        }}
        position="right"
        size="xl"
        title="Image library"
        zIndex={400}
      >
        {meta.data ? <MediaLibrary siteId={site} meta={meta.data} /> : <Loading />}
      </Drawer>
    </Modal>
  );
}
