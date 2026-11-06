import { Anchor, Badge, Box, Button, Group, SegmentedControl, Stack, Tabs, Text, Title, Tooltip } from "@mantine/core";
import { IconEdit, IconExternalLink, IconLayoutBoard, IconSparkles } from "@tabler/icons-react";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { type SiteDetail } from "../api";
import { AiGeneratorTab } from "./aigen";
import { Loading, StatusBadge } from "../components/common";
import { TagEditor } from "../components/tags";
import { SiteTraffic } from "./traffic/SiteTraffic";
import { MigrationTab } from "./migration/MigrationTab";
import { SiteInterlinking } from "./interlinking";
import { SiteRedirects } from "./redirects";
import { BrandTab } from "./site/Brand";
import { LaunchPath, Overview, legacyBrand } from "./site/Overview";
import { WaybackTab } from "./site/Wayback";
import { ACTIVE, JobsTable, useSite, useSiteJobs } from "./site/shared";

function PreviewTab({ site }: { site: SiteDetail }) {
  const hasRestore = Boolean(site.wayback_plan?.output_dir);
  const [source, setSource] = useState(hasRestore ? "wayback" : "build");
  const [nonce, setNonce] = useState(0);
  const urlFor = (s: string) => (s === "wayback" ? site.preview_urls.wayback : site.preview_urls.build);
  // The site is polled while a job runs and every response carries a freshly signed URL: keep the one the
  // iframe loaded until the operator switches the source or presses Reload, or the preview reloads every 3 s.
  const [src, setSrc] = useState(() => urlFor(source));
  return (
    <Stack>
      <Group justify="space-between">
        <SegmentedControl
          value={source}
          onChange={(value) => (setSource(value), setSrc(urlFor(value)))}
          data={[
            { value: "wayback", label: "Restored archive", disabled: !hasRestore },
            { value: "build", label: "Latest build" },
          ]}
        />
        <Group>
          <Button variant="subtle" size="xs" onClick={() => (setSrc(urlFor(source)), setNonce(nonce + 1))}>
            Reload
          </Button>
          <Button component="a" href={src} target="_blank" variant="subtle" size="xs" rightSection={<IconExternalLink size={14} />}>
            Open in new tab
          </Button>
        </Group>
      </Group>
      <Text size="xs" c="dimmed">
        Sandboxed: scripts from the page run in an isolated origin and cannot access your session.
      </Text>
      <iframe
        key={`${source}-${nonce}`}
        title="Site preview"
        src={src}
        sandbox="allow-scripts allow-popups"
        style={{ width: "100%", height: "75vh", border: "1px solid var(--mantine-color-default-border)", borderRadius: 8, background: "white" }}
      />
    </Stack>
  );
}

export default function SiteDetailPage() {
  const { id = "" } = useParams();
  const jobs = useSiteJobs(id);
  const busy = Boolean(jobs.data?.some((j) => ACTIVE.includes(j.status)));
  const site = useSite(id, busy);
  const qc = useQueryClient();
  const [tab, setTab] = useState<string | null>(() => new URLSearchParams(location.search).get("tab"));

  // Refresh the site while one of its jobs is running.
  useEffect(() => {
    if (!busy) qc.invalidateQueries({ queryKey: ["site", id] });
  }, [busy, id, qc]);

  if (site.isLoading || !site.data) return <Loading />;
  const s = site.data;
  const defaultTab = "overview";
  return (
    <Stack>
      <Group justify="space-between">
        <div>
          <Group gap="xs">
            <Title order={2}>{s.domain_name}</Title>
            <StatusBadge value={s.status} />
            {busy && <Badge variant="dot">job running</Badge>}
          </Group>
          <Text c="dimmed" size="sm" mb={6}>
            {s.kind === "hreflang"
              ? `Hreflang copy of ${s.hreflang.main?.domain ?? "—"}`
              : (s.brand_name ?? (s.kind === "wayback" ? "Archive migration" : "Set up in the AI Generator"))}
          </Text>
          <Box mb={6}>
            <TagEditor domainId={s.domain} tags={s.tags} />
          </Box>
          <LaunchPath path={s.overview.launch_path} />
        </div>
        <Group gap="sm">
          {s.has_content && (
            <>
              <Button component={Link} to={`/sites/${s.id}/content`} variant="light" leftSection={<IconEdit size={16} />}>
                Content
              </Button>
              {s.has_ai && (
                <Tooltip label="Pages on a canvas: blocks, styles per screen size, drafts and history" withArrow>
                  <Button component={Link} to={`/sites/${s.id}/visual`} variant="light" color="indigo" leftSection={<IconLayoutBoard size={16} />}>
                    Visual Editor
                  </Button>
                </Tooltip>
              )}
              <Tooltip label="Change a page by asking in words: Claude proposes, you review and apply" withArrow>
                <Button component={Link} to={`/sites/${s.id}/content?ai=1`} variant="light" color="violet" leftSection={<IconSparkles size={16} />}>
                  AI Editor
                </Button>
              </Tooltip>
            </>
          )}
          <Anchor href={`https://${s.domain_name}`} target="_blank" size="sm">
            https://{s.domain_name}
          </Anchor>
        </Group>
      </Group>
      <Tabs value={tab ?? defaultTab} onChange={setTab} keepMounted={false}>
        <Tabs.List>
          <Tabs.Tab value="overview">Overview</Tabs.Tab>
          {legacyBrand(s) && <Tabs.Tab value="brand">Brand profile</Tabs.Tab>}
          {s.kind === "wayback" && <Tabs.Tab value="wayback">Wayback</Tabs.Tab>}
          {s.kind === "migrated" && <Tabs.Tab value="migration">Migration</Tabs.Tab>}
          {s.kind === "generated" && <Tabs.Tab value="ai">AI Generator</Tabs.Tab>}
          <Tabs.Tab value="preview">Preview</Tabs.Tab>
          <Tabs.Tab value="traffic">Traffic</Tabs.Tab>
          <Tabs.Tab value="redirects">Redirects</Tabs.Tab>
          {s.kind !== "hreflang" && <Tabs.Tab value="interlinking">Internal links</Tabs.Tab>}
          <Tabs.Tab value="jobs">Jobs</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="overview" pt="md">
          <Overview site={s} onOpen={setTab} />
        </Tabs.Panel>
        <Tabs.Panel value="brand" pt="md">
          <BrandTab site={s} />
        </Tabs.Panel>
        <Tabs.Panel value="wayback" pt="md">
          <WaybackTab site={s} running={busy} />
        </Tabs.Panel>
        <Tabs.Panel value="ai" pt="md">
          <AiGeneratorTab siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="migration" pt="md">
          <MigrationTab siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="traffic" pt="md">
          <SiteTraffic siteId={s.id} domain={s.domain_name} />
        </Tabs.Panel>
        <Tabs.Panel value="redirects" pt="md">
          <SiteRedirects siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="interlinking" pt="md">
          <SiteInterlinking siteId={s.id} />
        </Tabs.Panel>
        <Tabs.Panel value="preview" pt="md">
          <PreviewTab site={s} />
        </Tabs.Panel>
        <Tabs.Panel value="jobs" pt="md">
          {jobs.data ? <JobsTable jobs={jobs.data} /> : <Loading />}
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}
