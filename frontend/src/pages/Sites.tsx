import { Anchor, Button, Card, Checkbox, Group, Modal, SegmentedControl, Select, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { useDebouncedValue, useDisclosure } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { api, post, qs, type Domain, type Job, type Page, type ProvidersResponse, type SiteDetail, type SiteRow } from "../api";
import { Loading, Pager, StatusBadge, fmtDate, labelOf, useMeta } from "../components/common";
import { notifyOk } from "../components/notify";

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
  const [kind, setKind] = useState<string | null>("generated");
  const [locale, setLocale] = useState("en");
  const [template, setTemplate] = useState<string | null>(null);
  const existing = Boolean(fixed) || mode === "existing";
  const domains = useQuery({
    queryKey: ["domains-free", debounced],
    queryFn: () => api<Page<Domain>>(`/domains/${qs({ q: debounced, has_site: "false" })}`),
    enabled: opened && !fixed && mode === "existing",
  });
  const providers = useQuery({ queryKey: ["providers"], queryFn: () => api<ProvidersResponse>("/providers/"), enabled: opened });
  const dnsOptions = (providers.data?.providers ?? [])
    .filter((p) => p.kind === "dns" && p.is_active)
    .map((p) => ({ value: String(p.id), label: `${p.name} (${p.api_type})`, fake: p.api_type === "fake" }));
  // Default to a real DNS provider: "automatic" picks the least loaded one, which may be a test fake.
  const dnsValue = dns ?? dnsOptions.find((o) => !o.fake)?.value ?? null;
  const create = useMutation({
    mutationFn: () =>
      post<SiteDetail>("/sites/", {
        ...(existing ? { domain: Number(fixed?.id ?? domain) } : { new_domain: newDomain, registrar: registrar ? Number(registrar) : null }),
        dns_provider: dnsValue ? Number(dnsValue) : null,
        kind,
        locale,
        template: template ? Number(template) : null,
      }),
    onSuccess: (site) => {
      onClose();
      navigate(`/sites/${site.id}`);
    },
  });
  const ready = existing ? Boolean(fixed || domain) : Boolean(newDomain.trim() && registrar);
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
              <TextInput label="Domain" placeholder="example.com" value={newDomain} onChange={(e) => setNewDomain(e.currentTarget.value)} />
              <Select
                label="Registrar"
                description="The account the domain is in: Launch checks it there and never buys it"
                data={meta.data?.registrars.map((r) => ({ value: String(r.id), label: r.name })) ?? []}
                value={registrar}
                onChange={setRegistrar}
              />
            </>
          ))}
        <Select
          label="DNS provider"
          description="Launch creates the zone here and points the registrar's name servers at it"
          data={dnsOptions}
          value={dnsValue}
          onChange={setDns}
          clearable
          placeholder="Automatic"
        />
        <Group grow>
          <Select label="Type" data={meta.data?.site_kinds ?? []} value={kind} onChange={setKind} allowDeselect={false} />
          <TextInput label="Locale" value={locale} onChange={(e) => setLocale(e.currentTarget.value)} />
          <Select
            label="Template"
            clearable
            data={meta.data?.templates.map((t) => ({ value: String(t.id), label: t.name })) ?? []}
            value={template}
            onChange={setTemplate}
          />
        </Group>
        <Button onClick={() => create.mutate()} disabled={!ready || !kind} loading={create.isPending}>
          Create
        </Button>
      </Stack>
    </Modal>
  );
}

export default function SitesPage() {
  const meta = useMeta();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const kind = params.get("kind") ?? "";
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<number[]>([]);
  const [newOpened, newModal] = useDisclosure();

  const setFilter = (key: string, value: string | null) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
    setPage(1);
  };

  const { data, isLoading } = useQuery({
    queryKey: ["sites", debouncedQ, status, kind, page],
    queryFn: () => api<Page<SiteRow>>(`/sites/${qs({ q: debouncedQ, status, kind, page })}`),
    placeholderData: keepPreviousData,
  });

  const bulk = useMutation({
    mutationFn: (what: "launch" | "redeploy") => post<Job[]>(`/sites/${what}/`, { ids: selected }),
    onSuccess: (jobs) => {
      const failed = jobs.filter((j) => j.status === "failed").length;
      notifyOk(`${jobs.length} jobs started${failed ? `, ${failed} failed immediately — see Jobs` : ""}`);
      setSelected([]);
      qc.invalidateQueries({ queryKey: ["sites"] });
      qc.invalidateQueries({ queryKey: ["jobs"] });
    },
  });

  const rows = data?.results ?? [];
  const [deleting, setDeleting] = useState(false);
  const [typed, setTyped] = useState("");
  const [everything, setEverything] = useState(true);
  const phrase = `delete ${selected.length} sites`;
  const bulkDelete = useMutation({
    mutationFn: () => post<{ deleted: string[]; failed: Record<string, string> }>("/sites/bulk_delete/", { ids: selected, everything, confirm: typed }),
    onSuccess: (r) => {
      const failed = Object.entries(r.failed);
      notifyOk(`Deleted ${r.deleted.length}${failed.length ? `; not deleted: ${failed.map(([d, e]) => `${d} (${e})`).join("; ")}` : ""}`);
      setSelected(failed.length ? rows.filter((s) => s.domain_name in r.failed).map((s) => s.id) : []);
      setDeleting(false);
      setTyped("");
      qc.invalidateQueries({ queryKey: ["sites"] });
      qc.invalidateQueries({ queryKey: ["domains"] });
    },
  });

  const allSelected = rows.length > 0 && rows.every((s) => selected.includes(s.id));

  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Sites</Title>
        <Button onClick={newModal.open}>New site</Button>
      </Group>
      <NewSiteModal opened={newOpened} onClose={newModal.close} />
      <Group align="end">
        <TextInput placeholder="Search domain or brand" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={240} />
        <Select placeholder="Status" clearable data={meta.data?.site_statuses ?? []} value={status || null} onChange={(v) => setFilter("status", v)} w={180} />
        <Select placeholder="Type" clearable data={meta.data?.site_kinds ?? []} value={kind || null} onChange={(v) => setFilter("kind", v)} w={220} />
      </Group>
      {selected.length > 0 && (
        <Card withBorder padding="sm" bg="var(--mantine-primary-color-light)">
          <Group>
            <Text size="sm" fw={600}>
              {selected.length} selected
            </Text>
            <Button size="xs" onClick={() => bulk.mutate("launch")} loading={bulk.isPending && bulk.variables === "launch"}>
              Launch
            </Button>
            <Button size="xs" variant="light" onClick={() => bulk.mutate("redeploy")} loading={bulk.isPending && bulk.variables === "redeploy"}>
              Rebuild & redeploy
            </Button>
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
      <Modal opened={deleting} onClose={() => setDeleting(false)} title={`Delete ${selected.length} sites?`}>
        <Stack>
          <Text size="sm">
            {rows
              .filter((s) => selected.includes(s.id))
              .map((s) => s.domain_name)
              .join(", ")}
          </Text>
          <Text size="sm">This cannot be undone. Live sites stop being served right away.</Text>
          <Checkbox
            checked={everything}
            onChange={(e) => setEverything(e.currentTarget.checked)}
            label="Remove everything"
            description="Also delete their DNS zones, point the name servers back to the registrars and remove the domains from the platform. The domains stay registered to you."
          />
          <TextInput label={`Type "${phrase}" to confirm`} value={typed} onChange={(e) => setTyped(e.currentTarget.value)} data-autofocus />
          <Group justify="end">
            <Button variant="default" onClick={() => setDeleting(false)}>
              Cancel
            </Button>
            <Button color="red" onClick={() => bulkDelete.mutate()} loading={bulkDelete.isPending} disabled={typed.trim().toLowerCase() !== phrase}>
              Delete {selected.length} sites
            </Button>
          </Group>
        </Stack>
      </Modal>
      {isLoading ? (
        <Loading />
      ) : (
        <Table.ScrollContainer minWidth={760}>
          <Table striped highlightOnHover verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th w={36}>
                  <Checkbox
                    checked={allSelected}
                    onChange={() => setSelected(allSelected ? [] : rows.map((s) => s.id))}
                    aria-label="Select page"
                  />
                </Table.Th>
                <Table.Th>Domain</Table.Th>
                <Table.Th>Brand</Table.Th>
                <Table.Th>Type</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th>Locale</Table.Th>
                <Table.Th>Server</Table.Th>
                <Table.Th>Live since</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((s) => (
                <Table.Tr key={s.id}>
                  <Table.Td>
                    <Checkbox
                      checked={selected.includes(s.id)}
                      onChange={() => setSelected(selected.includes(s.id) ? selected.filter((x) => x !== s.id) : [...selected, s.id])}
                      aria-label={`Select ${s.domain_name}`}
                    />
                  </Table.Td>
                  <Table.Td>
                    <Anchor component={Link} to={`/sites/${s.id}`} fw={500}>
                      {s.domain_name}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>{s.brand_name ?? "—"}</Table.Td>
                  <Table.Td>{labelOf(meta.data?.site_kinds, s.kind)}</Table.Td>
                  <Table.Td>
                    <StatusBadge value={s.status} label={labelOf(meta.data?.site_statuses, s.status)} />
                  </Table.Td>
                  <Table.Td>{s.locale}</Table.Td>
                  <Table.Td>{s.server_name ?? "—"}</Table.Td>
                  <Table.Td>{fmtDate(s.went_live_at)}</Table.Td>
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
