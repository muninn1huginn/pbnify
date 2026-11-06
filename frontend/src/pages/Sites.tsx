import { Anchor, Button, Card, Checkbox, Group, Modal, NumberInput, SegmentedControl, Select, Stack, Table, Text, Textarea, TextInput, Title, Tooltip } from "@mantine/core";
import { IconEdit, IconFolder, IconTag } from "@tabler/icons-react";
import { useDebouncedValue, useDisclosure } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { CsvLink } from "../components/Export";
import { RegistrarDomainInput, RegistrarDomainsPicker } from "../components/RegistrarDomainInput";
import { BulkCsvModal } from "./aigen/BulkCsv";
import { api, filesLink, post, qs, type Domain, type DomainPick, type Job, type Page, type ProvidersResponse, type Server, type SiteDetail } from "../api";
import { Loading, Pager, ProjectSelect, StatusBadge, fmtDate, labelOf, useMe, useMeta, useProjects } from "../components/common";
import { useCurrentProject } from "../components/project";
import { notifyError, notifyOk } from "../components/notify";
import { BulkTagsModal, ManageTagsModal, TagBadges, TagFilter } from "../components/tags";

export function NewSiteModal({ opened, onClose, domain: fixed }: { opened: boolean; onClose: () => void; domain?: { id: number; name: string } }) {
  const meta = useMeta();
  const navigate = useNavigate();
  const [mode, setMode] = useState("new");
  const [search, setSearch] = useState("");
  const [debounced] = useDebouncedValue(search, 250);
  const [domain, setDomain] = useState<string | null>(null);
  const [newDomain, setNewDomain] = useState("");
  const [registrar, setRegistrar] = useState<string | null>(null);
  const [dns, setDns] = useState<string | null>(null);
  const [server, setServer] = useState<string | null>(null);
  const servers = useQuery({ queryKey: ["servers", "for-new-site"], queryFn: () => api<Page<Server>>("/servers/"), enabled: opened });
  // "ai": a generated site written by the AI Generator; "wayback": restored from the archive; "migrate": the
  // operator's own live site copied by its URL (apps.migration)
  const [method, setMethod] = useState("ai");
  const kind = ({ ai: "generated", wayback: "wayback", migrate: "migrated" } as Record<string, string>)[method];
  const [sourceUrl, setSourceUrl] = useState("");
  const [migrateMode, setMigrateMode] = useState("full");
  const [renderJs, setRenderJs] = useState(false);
  const [noJs, setNoJs] = useState(false);
  const [locale, setLocale] = useState("en");
  const current = useCurrentProject().id;
  const [project, setProject] = useState<string | null>(current);
  useEffect(() => {
    if (opened) setProject(current);
  }, [opened, current]);
  const existing = Boolean(fixed) || mode === "existing";
  const domains = useQuery({
    queryKey: ["domains-free", debounced],
    queryFn: () => api<Page<Domain>>(`/domains/${qs({ q: debounced, has_site: "false" })}`),
    enabled: opened && !fixed && mode === "existing",
  });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersResponse>("/providers/"), enabled: opened });
  const dnsOptions = (providers.data?.providers ?? [])
    .filter((p) => p.kind === "dns" && p.is_active)
    .map((p) => ({ value: String(p.id), label: `${p.name} (${p.api_type})` }));
  // Empty = automatic: a random real DNS account per domain (or the tunnel's account for a tunnel server).
  const dnsValue = dns;
  const create = useMutation({
    mutationFn: () =>
      post<SiteDetail>("/sites/", {
        ...(existing ? { domain: Number(fixed?.id ?? domain) } : { new_domain: newDomain, registrar: registrar ? Number(registrar) : null }),
        dns_provider: dnsValue ? Number(dnsValue) : null,
        server: server ? Number(server) : null,
        kind,
        locale,
        ...(project ? { project: Number(project) } : {}),
      }),
    onSuccess: async (site) => {
      if (method === "migrate") {
        // the site exists either way: a refused start is shown on its Migration tab, where it can be started again
        await post(`/sites/${site.id}/migration/start/`, { source_url: sourceUrl.trim(), mode: migrateMode, render_js: renderJs, strip_scripts: noJs }).catch(notifyError);
      }
      onClose();
      navigate(method === "ai" ? `/sites/${site.id}?tab=ai` : method === "migrate" ? `/sites/${site.id}?tab=migration` : `/sites/${site.id}`);
    },
  });
  const ready = (existing ? Boolean(fixed || domain) : Boolean(newDomain.trim() && registrar)) && (method !== "migrate" || (/^https?:\/\/\S+\.\S+/.test(sourceUrl.trim())));
  return (
    <Modal opened={opened} onClose={onClose} title={fixed ? `New site on ${fixed.name}` : "New site"} size="lg">
      <Stack>
        {!fixed && (
          <SegmentedControl
            value={mode}
            onChange={setMode}
            data={[
              { value: "new", label: "New domain" },
              { value: "existing", label: "Domain from the list" },
            ]}
          />
        )}
        {!fixed &&
          (mode === "existing" ? (
            <Select
              label="Domain"
              description="Domains that do not have a site yet"
              searchable
              searchValue={search}
              onSearchChange={setSearch}
              data={domains.data?.results.map((d) => ({ value: String(d.id), label: d.name })) ?? []}
              value={domain}
              onChange={setDomain}
              nothingFoundMessage="No free domains"
            />
          ) : (
            <>
              <Select
                label="Registrar"
                description="The account the domain is in: Launch checks it there and never buys it"
                data={meta.data?.registrars.map((r) => ({ value: String(r.id), label: r.name })) ?? []}
                value={registrar}
                onChange={setRegistrar}
              />
              <RegistrarDomainInput registrar={registrar} value={newDomain} onChange={setNewDomain} />
            </>
          ))}
        <ProjectSelect value={project} onChange={setProject} />
        <Select
          label="Server"
          description="Automatic: chosen at launch (least loaded with room); the site page shows the choice and why"
          data={(servers.data?.results ?? [])
            .filter((s) => s.status !== "deleted")
            .map((s) => ({ value: String(s.id), label: `${s.name} · ${s.provider_name} · ${s.site_count}/${s.capacity}${s.ingress === "cloudflare_tunnel" ? " · tunnel" : ""}` }))}
          value={server}
          onChange={(v) => {
            setServer(v);
            const picked = servers.data?.results.find((s) => String(s.id) === v);
            if (picked?.ingress === "cloudflare_tunnel" && picked.tunnel_provider) setDns(String(picked.tunnel_provider)); // the tunnel's DNS account
          }}
          clearable
          placeholder="Automatic"
        />
        <Select
          label="DNS provider"
          description="Launch creates the zone here and points the registrar's name servers at it"
          data={dnsOptions}
          value={dnsValue}
          onChange={setDns}
          clearable
          placeholder="Automatic (random account, spreads the network)"
        />
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            How the site is made
          </Text>
          <SegmentedControl
            value={method}
            onChange={setMethod}
            data={[
              { value: "ai", label: "AI Generator" },
              { value: "wayback", label: "Web Archive" },
              { value: "migrate", label: "Migrate a website" },
            ]}
          />
          <Text size="xs" c="dimmed">
            {method === "ai"
              ? "Claude writes a draft from your topic; you review, approve and deploy it on the AI Generator tab."
              : method === "wayback"
                ? "Restores an archived copy of the domain from the Wayback Machine."
                : "Copies a live website you own to this domain: you review the copy, an admin approves it, then it deploys."}
          </Text>
        </Stack>
        {method === "migrate" && (
          <Stack gap="xs">
            <TextInput label="Source website" placeholder="https://old-site.com/" value={sourceUrl} onChange={(e) => setSourceUrl(e.currentTarget.value)} required />
            <SegmentedControl
              size="xs"
              value={migrateMode}
              onChange={setMigrateMode}
              data={[
                { value: "full", label: "Full website" },
                { value: "selected", label: "Selected pages" },
              ]}
            />
            {meta.data?.migration_renderer && (
              <Checkbox
                checked={renderJs}
                onChange={(e) => setRenderJs(e.currentTarget.checked)}
                label="Render pages written by JavaScript (isolated browser)"
                description="Opened in an isolated browser; the copy keeps what the scripts drew but not the scripts, so menus and widgets they run stay static."
              />
            )}
            <Checkbox checked={noJs} onChange={(e) => setNoJs(e.currentTarget.checked)} label="Remove all JavaScript" description="Trackers and other sites' scripts are always removed. This also removes the site's own scripts (menus, sliders), and the site is served with scripts forbidden." />
          </Stack>
        )}
        <TextInput label="Locale" value={locale} onChange={(e) => setLocale(e.currentTarget.value)} />
        <Button onClick={() => create.mutate()} disabled={!ready} loading={create.isPending}>
          Create
        </Button>
      </Stack>
    </Modal>
  );
}

function AddDomainsModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const meta = useMeta();
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [registrar, setRegistrar] = useState<string | null>(null);
  const current = useCurrentProject().id;
  const [project, setProject] = useState<string | null>(current);
  useEffect(() => {
    if (opened) setProject(current);
  }, [opened, current]);
  const typed = text.split(/[\s,;]+/).map((n) => n.trim()).filter(Boolean);
  const names = [...new Set([...picked, ...typed.map((n) => n.toLowerCase())])];
  const create = useMutation({
    mutationFn: () => post<{ created: number; skipped_existing: string[] }>("/domains/bulk_create/", { names, registrar, ...(project ? { project: Number(project) } : {}) }),
    onSuccess: (r) => {
      notifyOk(`Added ${r.created} domains${r.skipped_existing.length ? `, ${r.skipped_existing.length} already existed` : ""}`);
      qc.invalidateQueries({ queryKey: ["domains"] });
      setText("");
      setPicked([]);
      onClose();
    },
  });
  return (
    <Modal opened={opened} onClose={onClose} title="Add domains" size="lg">
      <Stack>
        <Select
          label="Registrar"
          description="The account the domains are in"
          clearable
          data={meta.data?.registrars.map((r) => ({ value: String(r.id), label: r.name })) ?? []}
          value={registrar}
          onChange={(v) => (setRegistrar(v), setPicked([]))}
        />
        <RegistrarDomainsPicker registrar={registrar} value={picked} onChange={setPicked} />
        <Textarea
          label="Other domains"
          description="One per line, or separated by commas/spaces. Paste a CSV column straight in. Sites can be created on them afterwards."
          autosize
          minRows={3}
          maxRows={12}
          value={text}
          onChange={(e) => setText(e.currentTarget.value)}
        />
        <ProjectSelect value={project} onChange={setProject} />
        <Group justify="space-between">
          <Text size="sm" c="dimmed">
            {names.length} domains
          </Text>
          <Button onClick={() => create.mutate()} disabled={!names.length} loading={create.isPending}>
            Add
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Domains and the sites on them, in one table: every site has a domain, a domain may not have a site yet. */
export default function SitesPage() {
  const meta = useMeta();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const siteStatus = params.get("status") ?? "";
  const kind = params.get("kind") ?? "";
  const domainStatus = params.get("domain_status") ?? "";
  const hasSite = params.get("has_site") ?? "";
  const expiring = params.get("expiring_days") ?? "";
  const tags = params.get("tags") ?? "";
  const project = useCurrentProject().id ?? "";
  const isAdmin = useMe().data?.role === "admin";
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<DomainPick[]>([]);
  const [tagging, setTagging] = useState(false);
  const [managingTags, setManagingTags] = useState(false);
  const [newOpened, newModal] = useDisclosure();
  const [addOpened, addModal] = useDisclosure();
  const [csvOpened, csvModal] = useDisclosure();
  const [siteFor, setSiteFor] = useState<{ id: number; name: string } | null>(null);
  const [maxPrice, setMaxPrice] = useState<number | string>(15);
  useEffect(() => {
    setPage(1);
    setSelected([]);
  }, [project]);

  const setFilter = (key: string, value: string | null) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
    setPage(1);
  };

  // one set of filters for the page, the CSV and "select all"
  const filters = { q: debouncedQ, site_status: siteStatus, site_kind: kind, status: domainStatus, has_site: hasSite, expiring_days: expiring, tags, project };
  const { data, isLoading } = useQuery({
    queryKey: ["domains", "with-sites", filters, page],
    queryFn: () => api<Page<Domain>>(`/domains/${qs({ ...filters, page })}`),
    placeholderData: keepPreviousData,
  });
  const rows = data?.results ?? [];
  const isSelected = (d: DomainPick) => selected.some((x) => x.id === d.id);
  const toggle = (d: DomainPick) => setSelected(isSelected(d) ? selected.filter((x) => x.id !== d.id) : [...selected, d]);
  const allSelected = rows.length > 0 && rows.every(isSelected);
  const total = data?.count ?? 0;
  const selectAll = useMutation({
    mutationFn: () => api<DomainPick[]>(`/domains/matching/${qs(filters)}`),
    onSuccess: setSelected,
  });
  const siteIds = selected.flatMap((d) => (d.site ? [d.site.id] : []));
  const purchasable = selected.filter((d) => ["candidate", "checked"].includes(d.status)).length;
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["domains"] });
    qc.invalidateQueries({ queryKey: ["sites"] });
    qc.invalidateQueries({ queryKey: ["jobs"] });
  };

  const bulk = useMutation({
    mutationFn: (what: "launch" | "redeploy") => post<Job[]>(`/sites/${what}/`, { ids: siteIds }),
    onSuccess: (jobs) => {
      const failed = jobs.filter((j) => j.status === "failed").length;
      notifyOk(`${jobs.length} jobs started${failed ? `, ${failed} failed immediately — see Jobs` : ""}`);
      setSelected([]);
      refresh();
    },
  });
  const approve = useMutation({
    mutationFn: () => post<{ approved: number }>("/domains/approve_purchase/", { ids: selected.map((d) => d.id), max_price: maxPrice }),
    onSuccess: (r) => {
      notifyOk(`Approved for purchase: ${r.approved}`);
      setSelected([]);
      refresh();
    },
  });

  const [moving, setMoving] = useState(false);
  const [moveTo, setMoveTo] = useState<string | null>(null);
  const projects = useProjects();
  const move = useMutation({
    mutationFn: () => post<{ moved: number; refused: string[] }>("/domains/move/", { ids: selected.map((d) => d.id), project: Number(moveTo) }),
    onSuccess: (r) => {
      notifyOk(`Moved: ${r.moved}${r.refused.length ? `; not moved (only their project's owner can): ${r.refused.join(", ")}` : ""}`);
      setMoving(false);
      setSelected([]);
      refresh();
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  const archiveSiteIds = selected.flatMap((d) => (d.site && d.site.kind === "wayback" ? [d.site.id] : []));
  const [startingOver, setStartingOver] = useState(false);
  const [resetSettings, setResetSettings] = useState(false);
  const [reanalyze, setReanalyze] = useState(true);
  const startOver = useMutation({
    mutationFn: () =>
      post<{ done: string[]; skipped: Record<string, string> }>("/sites/wayback_start_over/", {
        ids: archiveSiteIds,
        settings: resetSettings,
        analyze: reanalyze,
      }),
    onSuccess: (r) => {
      const skipped = Object.entries(r.skipped);
      notifyOk(`Started over: ${r.done.length}${skipped.length ? `; skipped ${skipped.map(([d, e]) => `${d} (${e})`).join("; ")}` : ""}`);
      setStartingOver(false);
      refresh();
    },
  });
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");
  const [everything, setEverything] = useState(true);
  const phrase = `delete ${selected.length}`;
  // Deleting runs as background jobs (one per domain): while any is unfinished the list refreshes itself.
  const [watchingDeletes, setWatchingDeletes] = useState(false);
  const deletesLeft = useQuery({
    queryKey: ["jobs", "deleting"],
    queryFn: () => api<Page<Job>>(`/jobs/${qs({ job_type: "delete_domain", status: "pending,running,waiting" })}`),
    enabled: watchingDeletes,
    refetchInterval: 3000,
  });
  useEffect(() => {
    if (!watchingDeletes || !deletesLeft.data) return;
    refresh();
    if (deletesLeft.data.count === 0) setWatchingDeletes(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [deletesLeft.data]);
  const bulkDelete = useMutation({
    mutationFn: () =>
      post<{ jobs: Job[]; kept: string[] }>("/domains/bulk_delete/", {
        ids: selected.map((d) => d.id),
        everything,
        confirm: typed,
      }),
    onSuccess: (r) => {
      const failed = r.jobs.filter((j) => j.status === "failed");
      notifyOk(
        `Deleting ${r.jobs.length} in the background` +
          (r.kept.length ? `; kept ${r.kept.length} domains without a site` : "") +
          (failed.length ? `; failed right away: ${failed.map((j) => `${j.object_repr} (${j.error})`).join("; ")}` : "") +
          (r.jobs.length ? " — progress on the Jobs page" : ""),
      );
      setSelected([]);
      setDeleting(false);
      setTyped("");
      setWatchingDeletes(true);
      refresh();
    },
  });

  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Sites</Title>
        <Group gap="xs">
          <Button variant="light" onClick={addModal.open}>
            Add domains
          </Button>
          <Button variant="light" onClick={csvModal.open}>
            Import from CSV
          </Button>
          <Button onClick={newModal.open}>New site</Button>
        </Group>
      </Group>
      <NewSiteModal opened={newOpened} onClose={newModal.close} />
      <AddDomainsModal opened={addOpened} onClose={addModal.close} />
      <BulkCsvModal opened={csvOpened} onClose={csvModal.close} />
      {siteFor && <NewSiteModal opened onClose={() => setSiteFor(null)} domain={siteFor} />}
      <Group align="end" gap="xs">
        <TextInput placeholder="Search domain or brand" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={220} />
        <Select
          placeholder="Site"
          clearable
          data={[
            { value: "true", label: "With a site" },
            { value: "false", label: "Without a site" },
          ]}
          value={hasSite || null}
          onChange={(v) => setFilter("has_site", v)}
          w={150}
        />
        <Select placeholder="Site status" clearable data={meta.data?.site_statuses ?? []} value={siteStatus || null} onChange={(v) => setFilter("status", v)} w={160} />
        <Select placeholder="Type" clearable data={meta.data?.site_kinds ?? []} value={kind || null} onChange={(v) => setFilter("kind", v)} w={200} />
        <Select
          placeholder="Domain status"
          clearable
          data={meta.data?.domain_statuses ?? []}
          value={domainStatus || null}
          onChange={(v) => setFilter("domain_status", v)}
          w={160}
        />
        <TagFilter value={tags} onChange={(v) => setFilter("tags", v)} />
        {isAdmin && (
          <Button size="xs" variant="subtle" color="gray" leftSection={<IconTag size={14} />} onClick={() => setManagingTags(true)}>
            Manage tags
          </Button>
        )}
        {expiring && (
          <Button size="xs" variant="light" color="orange" onClick={() => setFilter("expiring_days", null)}>
            Expiring in ≤{expiring} days ✕
          </Button>
        )}
        <div style={{ marginLeft: "auto" }}>
          <CsvLink href={`/api/domains/export/${qs(filters)}`} />
        </div>
      </Group>
      <ManageTagsModal opened={managingTags} onClose={() => setManagingTags(false)} />
      <BulkTagsModal opened={tagging} onClose={() => setTagging(false)} ids={selected.map((d) => d.id)} />
      {selected.length > 0 && (
        <Card withBorder padding="sm" bg="var(--mantine-primary-color-light)">
          <Group align="end">
            <Text size="sm" fw={600}>
              {selected.length} selected{siteIds.length !== selected.length ? ` (${siteIds.length} with a site)` : ""}
            </Text>
            {allSelected && total > selected.length && (
              <Button size="xs" variant="subtle" onClick={() => selectAll.mutate()} loading={selectAll.isPending}>
                Select all {total} matching
              </Button>
            )}
            <Button size="xs" variant="light" color="gray" leftSection={<IconTag size={14} />} onClick={() => setTagging(true)}>
              Tags
            </Button>
            <Button size="xs" variant="light" color="gray" leftSection={<IconFolder size={14} />} onClick={() => setMoving(true)}>
              Move to project
            </Button>
            <Button size="xs" onClick={() => bulk.mutate("launch")} disabled={!siteIds.length} loading={bulk.isPending && bulk.variables === "launch"}>
              Launch
            </Button>
            <Button size="xs" variant="light" onClick={() => bulk.mutate("redeploy")} disabled={!siteIds.length} loading={bulk.isPending && bulk.variables === "redeploy"}>
              Rebuild & redeploy
            </Button>
            {purchasable > 0 && isAdmin && (
              <>
                <NumberInput size="xs" w={130} prefix="$" label="Max price each" value={maxPrice} onChange={setMaxPrice} min={1} />
                <Button size="xs" variant="light" onClick={() => approve.mutate()} loading={approve.isPending}>
                  Approve purchase ({purchasable})
                </Button>
              </>
            )}
            {archiveSiteIds.length > 0 && (
              <Button size="xs" variant="light" color="orange" onClick={() => setStartingOver(true)}>
                Start over archive ({archiveSiteIds.length})
              </Button>
            )}
            <Button size="xs" variant="light" color="red" onClick={() => setDeleting(true)}>
              Delete
            </Button>
            <Button size="xs" variant="subtle" onClick={() => setSelected([])}>
              Clear
            </Button>
          </Group>
          <Text size="xs" c="dimmed" mt={4}>
            Launch = purchase (if approved) → DNS → server → build → deploy → HTTPS health check. Each site is an independent, idempotent job.
          </Text>
        </Card>
      )}
      <Modal opened={moving} onClose={() => setMoving(false)} title={`Move ${selected.length} to a project`}>
        <Stack>
          <Text size="sm" c="dimmed">
            The domains go with their sites, jobs and notifications: from now on the people of the new project see them, and the people of their
            old project no longer do. Only a project's owner (or an admin) can take a domain out of it.
          </Text>
          <Select
            label="Project"
            searchable
            data={(projects.data?.results ?? []).map((p) => ({ value: String(p.id), label: `${p.name} (${p.owner_name})` }))}
            value={moveTo}
            onChange={setMoveTo}
          />
          <Group justify="end">
            <Button variant="default" onClick={() => setMoving(false)}>
              Cancel
            </Button>
            <Button onClick={() => move.mutate()} disabled={!moveTo} loading={move.isPending}>
              Move {selected.length}
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal opened={startingOver} onClose={() => setStartingOver(false)} title={`Start over the archive copy of ${archiveSiteIds.length} sites?`}>
        <Stack>
          <Text size="sm">
            {selected
              .filter((d) => d.site?.kind === "wayback")
              .map((d) => d.name)
              .join(", ")}
          </Text>
          <Text size="sm">
            Deletes their archive listings, downloads, processed copies and reports. Live sites keep serving their current release
            until the next launch. Sites with a wayback job still running are skipped.
          </Text>
          <Checkbox
            checked={resetSettings}
            onChange={(e) => setResetSettings(e.currentTarget.checked)}
            label="Also reset snapshot dates and scopes to automatic"
          />
          <Checkbox checked={reanalyze} onChange={(e) => setReanalyze(e.currentTarget.checked)} label="Analyze the archives again right away" />
          <Group justify="end">
            <Button variant="default" onClick={() => setStartingOver(false)}>
              Cancel
            </Button>
            <Button color="orange" onClick={() => startOver.mutate()} loading={startOver.isPending}>
              Start over {archiveSiteIds.length}
            </Button>
          </Group>
        </Stack>
      </Modal>
      <Modal opened={deleting} onClose={() => setDeleting(false)} title={`Delete ${selected.length}?`}>
        <Stack>
          <Text size="sm">{selected.map((d) => d.name).join(", ")}</Text>
          <Text size="sm">This cannot be undone. Live sites stop being served right away.</Text>
          <Checkbox
            checked={everything}
            onChange={(e) => setEverything(e.currentTarget.checked)}
            label="Remove everything"
            description="Also delete the DNS zones, point the name servers back to the registrars and remove the domains from the platform (with or without a site). The domains stay registered to you. Untick to delete only the sites and keep the domains."
          />
          <TextInput label={`Type "${phrase}" to confirm`} value={typed} onChange={(e) => setTyped(e.currentTarget.value)} data-autofocus />
          <Group justify="end">
            <Button variant="default" onClick={() => setDeleting(false)}>
              Cancel
            </Button>
            <Button color="red" onClick={() => bulkDelete.mutate()} loading={bulkDelete.isPending} disabled={typed.trim().toLowerCase() !== phrase}>
              Delete {selected.length}
            </Button>
          </Group>
        </Stack>
      </Modal>
      {isLoading ? (
        <Loading />
      ) : (
        <Table.ScrollContainer minWidth={900}>
          <Table striped highlightOnHover verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={36}>
                  <Checkbox
                    checked={allSelected}
                    onChange={() => setSelected(allSelected ? selected.filter((x) => !rows.some((d) => d.id === x.id)) : [...selected, ...rows.filter((d) => !isSelected(d))])}
                    aria-label="Select page"
                  />
                </Table.Th>
                <Table.Th>Domain</Table.Th>
                <Table.Th>Site</Table.Th>
                <Table.Th>Type</Table.Th>
                {!project && <Table.Th>Project</Table.Th>}
                <Table.Th>Domain status</Table.Th>
                <Table.Th>Registrar</Table.Th>
                <Table.Th>Server</Table.Th>
                <Table.Th ta="center">Content · Files</Table.Th>
                <Table.Th>
                  <Tooltip label="Last 7 days: visitors a day · Googlebot requests" withArrow>
                    <span>Traffic 7d</span>
                  </Tooltip>
                </Table.Th>
                <Table.Th>Expires</Table.Th>
                <Table.Th>Live since</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((d) => (
                <Table.Tr key={d.id}>
                  <Table.Td>
                    <Checkbox checked={isSelected(d)} onChange={() => toggle(d)} aria-label={`Select ${d.name}`} />
                  </Table.Td>
                  <Table.Td>
                    {d.site ? (
                      <Anchor component={Link} to={`/sites/${d.site.id}`} fw={500}>
                        {d.name}
                      </Anchor>
                    ) : (
                      <Text fw={500} size="sm">
                        {d.name}
                      </Text>
                    )}
                    {d.site?.brand_name && (
                      <Text size="xs" c="dimmed">
                        {d.site.brand_name}
                      </Text>
                    )}
                    <TagBadges tags={d.tags} onPick={(t) => setFilter("tags", String(t.id))} />
                  </Table.Td>
                  <Table.Td>
                    {d.site ? (
                      <StatusBadge value={d.site.status} label={labelOf(meta.data?.site_statuses, d.site.status)} />
                    ) : (
                      <Button size="compact-xs" variant="light" onClick={() => setSiteFor({ id: d.id, name: d.name })}>
                        Create site
                      </Button>
                    )}
                  </Table.Td>
                  <Table.Td>{d.site ? labelOf(meta.data?.site_kinds, d.site.kind) : "—"}</Table.Td>
                  {!project && <Table.Td>{d.project_name ?? "—"}</Table.Td>}
                  <Table.Td>
                    <StatusBadge value={d.status} label={labelOf(meta.data?.domain_statuses, d.status)} />
                  </Table.Td>
                  <Table.Td>{d.registrar_name ?? "—"}</Table.Td>
                  <Table.Td style={{ whiteSpace: "nowrap" }}>{d.site?.server_name ?? "—"}</Table.Td>
                  <Table.Td ta="center">
                    <Group gap={4} justify="center" wrap="nowrap">
                      {d.site?.has_content && (
                        <Button
                          size="compact-xs"
                          variant="light"
                          color="grape"
                          component={Link}
                          to={`/sites/${d.site.id}/content`}
                          leftSection={<IconEdit size={13} />}
                          aria-label={`Content of ${d.name}`}
                        >
                          Content
                        </Button>
                      )}
                      {d.site?.server_id && d.site.files_path ? (
                        <Button
                          size="compact-xs"
                          variant="light"
                          component={Link}
                          to={filesLink(d.site.server_id, d.site.files_path)}
                          leftSection={<IconFolder size={13} />}
                          aria-label={`Files of ${d.name}`}
                        >
                          Files
                        </Button>
                      ) : null}
                      {!d.site?.has_content && !(d.site?.server_id && d.site.files_path) && "—"}
                    </Group>
                  </Table.Td>
                  <Table.Td style={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
                    {d.site?.traffic ? (
                      <Anchor component={Link} to={`/sites/${d.site.id}?tab=traffic`} size="sm" c="inherit">
                        {d.site.traffic.visitors_per_day}/day
                        <Text span size="xs" c="dimmed">{` · G ${d.site.traffic.googlebot}`}</Text>
                      </Anchor>
                    ) : (
                      "—"
                    )}
                  </Table.Td>
                  <Table.Td>{d.expires_at ?? "—"}</Table.Td>
                  <Table.Td>{fmtDate(d.site?.went_live_at ?? null)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {data && <Pager count={data.count} page={page} onChange={setPage} />}
    </Stack>
  );
}
