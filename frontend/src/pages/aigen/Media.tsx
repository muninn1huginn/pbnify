import { Alert, Badge, Button, Card, Checkbox, FileInput, Group, Image, List, Select, SimpleGrid, Stack, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, post, postForm, type AiMedia, type AiMeta } from "../../api";
import { fmtDate } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";

type Candidate = { id: string; preview_url: string; license: string; attribution: string; proof_url: string; width: number; height: number };

export function useMedia(siteId: number) {
  return useQuery({ queryKey: ["ai-media", siteId], queryFn: () => api<AiMedia[]>(`/ai-generator/sites/${siteId}/media/`) });
}

/** The site's image library: every image with its source and licence; an approver confirms the rights. */
export function MediaLibrary({ siteId, meta }: { siteId: number; meta: AiMeta }) {
  const qc = useQueryClient();
  const media = useMedia(siteId);
  const refresh = () => qc.invalidateQueries({ queryKey: ["ai-media", siteId] });
  const [file, setFile] = useState<File | null>(null);
  const [license, setLicense] = useState<string | null>(null);
  const [attribution, setAttribution] = useState("");
  const [proof, setProof] = useState("");
  const [expires, setExpires] = useState("");
  const [people, setPeople] = useState(false);
  const [brands, setBrands] = useState(false);
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [prompt, setPrompt] = useState("");

  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      form.append("license", license ?? "");
      form.append("attribution", attribution);
      form.append("license_proof_url", proof);
      form.append("expires_at", expires);
      form.append("depicts_real_people", String(people));
      form.append("shows_third_party_brands", String(brands));
      return postForm<AiMedia>(`/ai-generator/sites/${siteId}/media/`, form);
    },
    onSuccess: () => {
      notifyOk("Image added: its rights wait for an approver");
      setFile(null);
      refresh();
    },
    onError: notifyError,
  });
  const search = useMutation({
    mutationFn: () => post<Candidate[]>(`/ai-generator/sites/${siteId}/media/stock/`, { query }),
    onSuccess: setCandidates,
    onError: notifyError,
  });
  const take = useMutation({
    mutationFn: (candidate: string) => post<AiMedia>(`/ai-generator/sites/${siteId}/media/stock/`, { candidate }),
    onSuccess: () => {
      notifyOk("Imported with its licence");
      refresh();
    },
    onError: notifyError,
  });
  const generate = useMutation({
    mutationFn: () => post<AiMedia>(`/ai-generator/sites/${siteId}/media/generate/`, { prompt }),
    onSuccess: () => {
      notifyOk("Generated: confirm its rights before it can be published");
      refresh();
    },
    onError: notifyError,
  });
  const review = useMutation({
    mutationFn: ({ id, decision }: { id: number; decision: "approve" | "reject" }) => post<AiMedia>(`/ai-generator/media/${id}/${decision}/`),
    onSuccess: refresh,
    onError: notifyError,
  });

  return (
    <Card withBorder>
      <Title order={5}>Media library</Title>
      <Text size="xs" c="dimmed" mb="sm">
        JPEG, PNG, WebP or GIF up to 5 MB; metadata (GPS, camera, author fields) is removed on upload. An image appears on the site only after an approver confirms its rights,
        with attribution or a proof where its licence needs one. No placeholder images are ever inserted.
      </Text>
      <Stack gap="xs">
        <Group align="flex-end" wrap="wrap">
          <FileInput label="Upload" placeholder="Choose an image" accept="image/jpeg,image/png,image/webp,image/gif" value={file} onChange={setFile} w={220} clearable />
          <Select label="Licence" data={meta.licenses} value={license} onChange={setLicense} w={220} />
          <TextInput label="Attribution" value={attribution} onChange={(e) => setAttribution(e.currentTarget.value)} w={200} />
          <TextInput label="Proof URL" value={proof} onChange={(e) => setProof(e.currentTarget.value)} w={200} />
          <TextInput label="Licence expires" type="date" value={expires} onChange={(e) => setExpires(e.currentTarget.value)} w={150} />
        </Group>
        <Group>
          <Checkbox label="Shows real people" checked={people} onChange={(e) => setPeople(e.currentTarget.checked)} />
          <Checkbox label="Shows other brands' products" checked={brands} onChange={(e) => setBrands(e.currentTarget.checked)} />
          <Button size="xs" onClick={() => upload.mutate()} disabled={!file || !license} loading={upload.isPending}>
            Add to the library
          </Button>
        </Group>
        {meta.stock && (
          <Group align="flex-end">
            <TextInput label="Licensed stock" placeholder="search" value={query} onChange={(e) => setQuery(e.currentTarget.value)} w={220} />
            <Button size="xs" variant="light" onClick={() => search.mutate()} disabled={!query} loading={search.isPending}>
              Search
            </Button>
            {candidates.map((c) => (
              <Button key={c.id} size="xs" variant="default" onClick={() => take.mutate(c.id)} title={`${c.attribution} · ${c.proof_url}`}>
                Import {c.id}
              </Button>
            ))}
          </Group>
        )}
        {meta.image_generation && (
          <Group align="flex-end">
            <TextInput label="Generate an image" placeholder="what it shows (no real people, no other brands)" value={prompt} onChange={(e) => setPrompt(e.currentTarget.value)} w={380} />
            <Button size="xs" variant="light" onClick={() => generate.mutate()} disabled={!prompt} loading={generate.isPending}>
              Generate
            </Button>
          </Group>
        )}
      </Stack>
      <SimpleGrid cols={{ base: 1, sm: 2, md: 3 }} mt="md">
        {(media.data ?? []).map((a) => (
          <Card key={a.id} withBorder padding="xs">
            <Image src={a.url} alt={a.filename} h={120} fit="contain" />
            <Group gap={4} mt={6}>
              <Badge size="xs" color={{ pending: "yellow", approved: "teal", rejected: "red" }[a.status]}>
                {a.status}
              </Badge>
              <Badge size="xs" variant="outline">
                {a.source_kind}
              </Badge>
              <Badge size="xs" variant="outline">
                {a.license}
              </Badge>
            </Group>
            <Text size="xs" mt={4}>
              #{a.id} {a.filename} · {a.width}×{a.height} · {fmtDate(a.created_at)}
            </Text>
            {a.attribution && <Text size="xs">© {a.attribution}</Text>}
            {a.problems.length > 0 && (
              <List size="xs" c="red">
                {a.problems.map((p) => (
                  <List.Item key={p}>{p}</List.Item>
                ))}
              </List>
            )}
            {meta.can_approve && (
              <Group gap={4} mt={6}>
                <Button size="compact-xs" color="teal" variant="light" disabled={a.status === "approved"} onClick={() => review.mutate({ id: a.id, decision: "approve" })}>
                  Confirm rights
                </Button>
                <Button size="compact-xs" color="red" variant="subtle" disabled={a.status === "rejected"} onClick={() => review.mutate({ id: a.id, decision: "reject" })}>
                  Reject
                </Button>
              </Group>
            )}
          </Card>
        ))}
      </SimpleGrid>
      {media.data && !media.data.length && (
        <Alert color="gray" variant="light" mt="sm">
          No images yet: pages are published text-only.
        </Alert>
      )}
    </Card>
  );
}
