/** The site's image library in the editor: each image with whether a release would take it (its rights) and the
 * pages that show it; one is put on the page as an image block, or in place of the selected one's image. Uploads,
 * stock, generation and the rights review are the AI Generator's library (MediaLibrary), opened from here. */
import { Badge, Button, Drawer, Group, Image, ScrollArea, SimpleGrid, Stack, Text, Tooltip } from "@mantine/core";
import { IconPhotoPlus, IconTrash } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Loading } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { MediaLibrary } from "../aigen/Media";
import { useAiMeta } from "../aigen/shared";
import { type Asset, type Block, visualApi } from "./api";

/** "ok" when a release takes it; else why not, in a word: its review, or its rights (an approved one expired…) */
const rights = (a: Asset): [string, string] =>
  !a.problems.length ? ["ok", "teal"] : a.status === "rejected" ? ["rejected", "red"] : a.status === "pending" ? ["pending", "yellow"] : ["rights", "orange"];

export default function Assets({
  site,
  siteName,
  selected,
  onInsert,
  onReplace,
}: {
  site: number;
  siteName: string;
  /** the selected block: an image's is replaced, any other is where a new image goes after */
  selected: Block | null;
  onInsert: (a: Asset) => void;
  onReplace: (a: Asset) => void;
}) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["visual", site, "assets"], queryFn: () => visualApi.assets(site) });
  const meta = useAiMeta();
  const [library, setLibrary] = useState(false);
  const remove = useMutation({
    mutationFn: (a: Asset) => visualApi.deleteAsset(a.id),
    onSuccess: () => (qc.invalidateQueries({ queryKey: ["visual", site, "assets"] }), notifyOk("The image is out of the library")),
    onError: notifyError,
  });
  if (!list.data) return <Loading />;
  const replacing = selected?.type === "image";
  return (
    <ScrollArea h="100%" p={6}>
      <Stack gap={6}>
        <Text size="xs" c="dimmed">
          {replacing ? "Choose the image the selected image block shows." : `A new image block goes ${selected ? "after the selected block" : "at the end of the page"}.`} A release takes an image once
          an approver confirmed its rights.
        </Text>
        <Button size="xs" variant="light" leftSection={<IconPhotoPlus size={14} />} onClick={() => setLibrary(true)}>
          Manage the library (upload, stock, rights)…
        </Button>
        {!list.data.assets.length && (
          <Text size="xs" c="dimmed">
            The library is empty: add an image first.
          </Text>
        )}
        <SimpleGrid cols={2} spacing={6}>
          {list.data.assets.map((a) => (
            <Stack key={a.id} gap={2} p={4} style={{ border: "1px solid var(--mantine-color-default-border)", borderRadius: 4 }} data-testid={`asset-${a.id}`}>
              <Image src={a.url} alt={a.filename} h={70} fit="cover" radius="sm" />
              <Text size="xs" truncate title={a.filename}>
                {a.filename}
              </Text>
              <Group gap={4}>
                <Tooltip label={a.problems.length ? a.problems.join("; ") : "A release takes it"} multiline w={220}>
                  <Badge size="xs" variant="light" color={rights(a)[1]}>
                    {rights(a)[0]}
                  </Badge>
                </Tooltip>
                {!!a.used_on.length && (
                  <Tooltip label={a.used_on.join(", ")} multiline w={220}>
                    <Badge size="xs" variant="outline" color="gray">
                      {a.used_on.length} page(s)
                    </Badge>
                  </Tooltip>
                )}
              </Group>
              <Group gap={2} wrap="nowrap">
                <Button size="compact-xs" variant="default" style={{ flex: 1 }} disabled={a.status === "rejected"} onClick={() => (replacing ? onReplace(a) : onInsert(a))}>
                  {replacing ? "Use here" : "Insert"}
                </Button>
                <Tooltip label={a.used_on.length ? "Shown on pages: take it off them first" : "Delete from the library"}>
                  <Button size="compact-xs" variant="subtle" color="red" disabled={!!a.used_on.length} loading={remove.isPending && remove.variables?.id === a.id} onClick={() => window.confirm(`Delete ${a.filename} from the library? A release in use that shows it keeps it from going.`) && remove.mutate(a)} aria-label={`Delete ${a.filename}`}>
                    <IconTrash size={12} />
                  </Button>
                </Tooltip>
              </Group>
            </Stack>
          ))}
        </SimpleGrid>
      </Stack>
      <Drawer
        opened={library}
        onClose={() => {
          setLibrary(false);
          qc.invalidateQueries({ queryKey: ["visual", site, "assets"] });
        }}
        position="right"
        size="xl"
        title={`Image library of ${siteName}`}
        zIndex={400}
      >
        {meta.data ? <MediaLibrary siteId={site} meta={meta.data} /> : <Loading />}
      </Drawer>
    </ScrollArea>
  );
}
