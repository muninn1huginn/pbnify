/** One setting for many sites: these rules (User-Agent or network ones) answer so on the chosen sites, a
 * project's or all of them, or a seeded share of those (a half that can be shown, repeated and reshuffled). Saved
 * as per-site settings; the sites then wait for an apply like any other change. */
import { Alert, Badge, Button, Group, Modal, NumberInput, SegmentedControl, Select, Stack, Text } from "@mantine/core";
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { post } from "../../api";
import { ProjectSelect } from "../../components/common";
import { notifyError, notifyOk } from "../../components/notify";
import { SitesMultiSelect } from "./SiteSelect";
import { NETWORK_ACTIONS, actionsFor, useInvalidate } from "./shared";

type Preview = { sites: number; of: number; sample: string[]; seed: string };
const DEFAULT = "default";
const newSeed = () => Math.random().toString(36).slice(2, 10);

type Picked = { id: number; name: string; category?: string };

export function SetForSites({
  rules,
  network = false,
  opened,
  onClose,
  onDone,
}: {
  rules: Picked[];
  /** network rules: saved as the sites' network_overrides, with the actions a network rule may take */
  network?: boolean;
  opened: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const invalidate = useInvalidate();
  const [action, setAction] = useState<string | null>(null);
  const [target, setTarget] = useState("chosen");
  const [siteIds, setSiteIds] = useState<string[]>([]);
  const [project, setProject] = useState<string | null>(null);
  const [share, setShare] = useState<number>(100);
  const [seed, setSeed] = useState(newSeed);
  const scope =
    target === "all" ? { all: true } : target === "project" ? (project ? { project: Number(project) } : null) : siteIds.length ? { site_ids: siteIds.map(Number) } : null;
  const body = scope && { ...scope, share, seed };
  const preview = useQuery({
    queryKey: ["crawler-set-preview", body],
    queryFn: () => post<Preview>("/crawler/overrides/bulk/", { ...body, dry_run: true }),
    enabled: opened && !!body,
    placeholderData: keepPreviousData,
  });
  const save = useMutation({
    mutationFn: () =>
      post<Preview>("/crawler/overrides/bulk/", {
        ...body,
        [network ? "network_overrides" : "overrides"]: Object.fromEntries(rules.map((r) => [r.id, action === DEFAULT ? null : action])),
      }),
    onSuccess: (r) => {
      notifyOk(`Set for ${r.sites} site${r.sites === 1 ? "" : "s"}. Apply to send it to the servers.`);
      invalidate();
      onDone();
      onClose();
    },
    onError: notifyError,
  });
  const searchEngine = rules.some((r) => r.category === "search_engines");
  const p = body ? preview.data : undefined;

  return (
    <Modal opened={opened} onClose={onClose} title="Set for sites" size="lg">
      <Stack>
        <Group gap={6}>
          {rules.map((r) => (
            <Badge key={r.id} variant="light" tt="none">
              {r.name}
            </Badge>
          ))}
        </Group>
        <Select
          label="What these sites do with them"
          placeholder="Pick an answer"
          data={[
            { value: DEFAULT, label: "Platform default (remove the site's own setting)" },
            ...(network ? NETWORK_ACTIONS : actionsFor(searchEngine ? "search_engines" : undefined)),
          ]}
          value={action}
          onChange={setAction}
        />
        <Stack gap={6}>
          <Text size="sm" fw={500}>
            Sites
          </Text>
          <SegmentedControl
            value={target}
            onChange={setTarget}
            data={[
              { value: "chosen", label: "Chosen sites" },
              { value: "project", label: "A project" },
              { value: "all", label: "All deployed sites" },
            ]}
          />
          {target === "chosen" && <SitesMultiSelect label="" value={siteIds} onChange={setSiteIds} />}
          {target === "project" && <ProjectSelect value={project} onChange={setProject} description="Its deployed sites" />}
        </Stack>
        <Group align="flex-end" gap="xs">
          <NumberInput label="Share of them" suffix="%" min={1} max={100} w={130} value={share} onChange={(v) => setShare(Math.min(100, Math.max(1, Number(v) || 100)))} />
          {[100, 50, 25].map((v) => (
            <Button key={v} size="xs" variant={share === v ? "filled" : "default"} onClick={() => setShare(v)}>
              {v === 100 ? "All" : v === 50 ? "Half" : "Quarter"}
            </Button>
          ))}
          {share < 100 && (
            <Button size="xs" variant="subtle" onClick={() => setSeed(newSeed())}>
              Pick other sites
            </Button>
          )}
        </Group>
        {share < 100 && (
          <Text size="xs" c="dimmed">
            The sites are picked by the seed {seed}: the same seed always picks the same ones.
          </Text>
        )}
        {p && (
          <Alert variant="light" color={p.sites ? "blue" : "gray"} title={`${p.sites} of ${p.of} site${p.of === 1 ? "" : "s"}`}>
            <Text size="sm">
              {p.sample.join(", ")}
              {p.sites > p.sample.length ? ` and ${p.sites - p.sample.length} more` : ""}
            </Text>
          </Alert>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!action || !p?.sites}>
            {p?.sites ? `Set for ${p.sites} site${p.sites === 1 ? "" : "s"}` : "Set"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
