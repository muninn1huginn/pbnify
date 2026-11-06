/** A site's hreflang pair on its Overview: the copy for another country (made here, on a main site), the codes and
 * x-default, the Link header both sites send, and a check of how they answer now (apps.sites.hreflang). */
import { Alert, Anchor, Badge, Button, Card, Checkbox, Code, Group, Modal, SegmentedControl, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconCheck, IconX } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, patch, post, qs, type Domain, type HreflangCheck, type HreflangState, type Page, type Server, type SiteDetail } from "../../api";
import { StatusBadge, useMeta } from "../../components/common";
import { RegistrarDomainInput } from "../../components/RegistrarDomainInput";
import { notifyOk } from "../../components/notify";
import { Rows } from "./shared";

const CODE = /^[a-z]{2,3}[-_][a-z]{2}$/i;

function CreateCopy({ site, opened, onClose }: { site: SiteDetail; opened: boolean; onClose: () => void }) {
  const meta = useMeta();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const h = site.hreflang;
  const [mainCode, setMainCode] = useState(h.main?.code || h.suggested_code);
  const [code, setCode] = useState("");
  const [xDefault, setXDefault] = useState(h.x_default);
  const [mode, setMode] = useState("new");
  const [newDomain, setNewDomain] = useState("");
  const [registrar, setRegistrar] = useState<string | null>(site.overview.domain.registrar ? String(site.overview.domain.registrar.id) : null);
  const [search, setSearch] = useState("");
  const [debounced] = useDebouncedValue(search, 250);
  const [domain, setDomain] = useState<string | null>(null);
  const [server, setServer] = useState<string | null>(null);
  const domains = useQuery({
    queryKey: ["domains-free", debounced],
    queryFn: () => api<Page<Domain>>(`/domains/${qs({ q: debounced, has_site: "false" })}`),
    enabled: opened && mode === "existing",
  });
  const servers = useQuery({ queryKey: ["servers", "for-new-site"], queryFn: () => api<Page<Server>>("/servers/"), enabled: opened });
  const create = useMutation({
    mutationFn: () =>
      post<SiteDetail>(`/sites/${site.id}/hreflang/`, {
        main_code: mainCode,
        code,
        x_default: xDefault,
        ...(mode === "existing" ? { domain: Number(domain) } : { new_domain: newDomain, registrar: registrar ? Number(registrar) : null }),
        server: server ? Number(server) : null,
      }),
    onSuccess: (copy) => {
      notifyOk(`${copy.domain_name}: hreflang copy made. Launch it to put it and the header live`);
      qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
      qc.invalidateQueries({ queryKey: ["sites"] });
      onClose();
      navigate(`/sites/${copy.id}`);
    },
  });
  const sameLanguage = CODE.test(mainCode) && CODE.test(code) && mainCode.slice(0, 2).toLowerCase() === code.slice(0, 2).toLowerCase();
  const ready = sameLanguage && mainCode.toLowerCase() !== code.toLowerCase() && (mode === "existing" ? Boolean(domain) : Boolean(newDomain.trim() && registrar));
  return (
    <Modal opened={opened} onClose={onClose} title={`Hreflang copy of ${site.domain_name}`} size="lg">
      <Stack>
        <Text size="sm" c="dimmed">
          The copy serves this site's pages on its own domain, for another country in the same language. Both sites send a Link header naming each other. It
          has no pages of its own: every deploy of this site redeploys it.
        </Text>
        <Group grow align="start">
          <TextInput label={`${site.domain_name} is for`} description="language-COUNTRY" placeholder="en-ZW" value={mainCode} onChange={(e) => setMainCode(e.currentTarget.value)} />
          <TextInput label="The copy is for" description="the same language, another country" placeholder="en-CA" value={code} onChange={(e) => setCode(e.currentTarget.value)} />
        </Group>
        {mainCode && code && !sameLanguage && (
          <Text size="xs" c="red">
            Two language-COUNTRY codes of the same language, e.g. en-ZW and en-CA.
          </Text>
        )}
        <Checkbox
          checked={xDefault}
          onChange={(e) => setXDefault(e.currentTarget.checked)}
          label={`x-default: ${site.domain_name}`}
          description="Searchers in other countries get this site"
        />
        <SegmentedControl
          value={mode}
          onChange={setMode}
          data={[
            { value: "new", label: "New domain" },
            { value: "existing", label: "Domain from the list" },
          ]}
        />
        {mode === "existing" ? (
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
              description="The account the domain is in"
              data={meta.data?.registrars.map((r) => ({ value: String(r.id), label: r.name })) ?? []}
              value={registrar}
              onChange={setRegistrar}
            />
            <RegistrarDomainInput registrar={registrar} value={newDomain} onChange={setNewDomain} placeholder="example.ca" />
          </>
        )}
        <Select
          label="Server"
          description="Automatic: chosen at launch, like any site"
          data={(servers.data?.results ?? []).filter((s) => s.status !== "deleted").map((s) => ({ value: String(s.id), label: `${s.name} · ${s.provider_name} · ${s.site_count}/${s.capacity}` }))}
          value={server}
          onChange={setServer}
          clearable
          placeholder="Automatic"
        />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => create.mutate()} disabled={!ready} loading={create.isPending}>
            Make the copy
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function EditPair({ site, opened, onClose }: { site: SiteDetail; opened: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const h = site.hreflang;
  const [mainCode, setMainCode] = useState(h.main?.code ?? "");
  const [code, setCode] = useState(h.copy?.code ?? "");
  const [xDefault, setXDefault] = useState(h.x_default);
  const save = useMutation({
    mutationFn: () => patch<HreflangState>(`/sites/${site.id}/hreflang/`, { main_code: mainCode, code, x_default: xDefault }),
    onSuccess: () => {
      notifyOk("Hreflang saved; the header is live on the deployed sites");
      qc.invalidateQueries({ queryKey: ["site", String(site.id)] });
      onClose();
    },
  });
  return (
    <Modal opened={opened} onClose={onClose} title="Hreflang codes">
      <Stack>
        <TextInput label={h.main?.domain} value={mainCode} onChange={(e) => setMainCode(e.currentTarget.value)} />
        <TextInput label={h.copy?.domain} value={code} onChange={(e) => setCode(e.currentTarget.value)} />
        <Checkbox checked={xDefault} onChange={(e) => setXDefault(e.currentTarget.checked)} label={`x-default: ${h.main?.domain}`} />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!CODE.test(mainCode) || !CODE.test(code)}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function LiveCheck({ siteId }: { siteId: number }) {
  const check = useMutation({ mutationFn: () => post<HreflangCheck>(`/sites/${siteId}/hreflang/check/`) });
  return (
    <Stack gap={4}>
      <Group>
        <Button size="compact-xs" variant="light" onClick={() => check.mutate()} loading={check.isPending}>
          Check the live header
        </Button>
      </Group>
      {check.data?.sites.map((s) => (
        <Text key={s.site} size="xs" c={s.ok === false ? "red" : s.ok ? "teal" : "dimmed"}>
          {s.ok ? <IconCheck size={12} /> : s.ok === false ? <IconX size={12} /> : null} {s.site}:{" "}
          {s.ok ? "sends both alternates" : s.detail ?? `HTTP ${s.status}: names ${s.found?.map((f) => f.hreflang).join(", ") || "nothing"}`}
        </Text>
      ))}
    </Stack>
  );
}

export function HreflangCard({ site }: { site: SiteDetail }) {
  const h = site.hreflang;
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState(false);
  const other = h.role === "copy" ? h.main : h.copy;
  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs">
        <Text fw={600}>Hreflang</Text>
        {h.role === null && !h.blocker && (
          <Button size="xs" variant="light" onClick={() => setCreating(true)}>
            Make a copy for another country
          </Button>
        )}
        {h.role !== null && (
          <Button size="xs" variant="subtle" onClick={() => setEditing(true)}>
            Change codes
          </Button>
        )}
      </Group>
      {h.role === null ? (
        <Text size="sm" c="dimmed">
          {h.blocker ?? "No copy. A copy serves this site's pages on another domain for another country, tied to it by a Link header."}
        </Text>
      ) : (
        <Stack gap="xs">
          <Rows
            rows={[
              ["This site", <Code>{(h.role === "copy" ? h.copy : h.main)?.code || "—"}</Code>],
              [
                h.role === "copy" ? "Copy of" : "Copy",
                other && (
                  <>
                    <Anchor component={Link} to={`/sites/${other.id}`} size="sm">
                      {other.domain}
                    </Anchor>{" "}
                    <Code>{other.code || "—"}</Code> <StatusBadge value={other.status} />
                  </>
                ),
              ],
              ["x-default", h.x_default ? h.main?.domain : "none"],
              [
                "Release",
                h.copy?.deployed ? (
                  h.in_step ? (
                    <Badge size="sm" color="teal" variant="light">the copy serves the main site's release</Badge>
                  ) : (
                    <Badge size="sm" color="yellow" variant="light">the copy is being brought to the main site's release</Badge>
                  )
                ) : (
                  "the copy is not deployed yet: Launch it"
                ),
              ],
            ]}
          />
          {h.header.length ? (
            <Table fz="xs" verticalSpacing={2} withRowBorders={false}>
              <Table.Tbody>
                {h.header.map((a) => (
                  <Table.Tr key={a.hreflang}>
                    <Table.Td w={90}>
                      <Code>{a.hreflang}</Code>
                    </Table.Td>
                    <Table.Td>{a.origin}/…</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          ) : (
            <Alert color="gray" variant="light" p="xs">
              <Text size="xs">No Link header yet: it goes on both sites when the copy is deployed.</Text>
            </Alert>
          )}
          {h.header.length > 0 && <LiveCheck siteId={site.id} />}
        </Stack>
      )}
      {creating && <CreateCopy site={site} opened onClose={() => setCreating(false)} />}
      {editing && <EditPair site={site} opened onClose={() => setEditing(false)} />}
    </Card>
  );
}
