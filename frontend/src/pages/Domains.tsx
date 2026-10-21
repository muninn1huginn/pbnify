import {
  Anchor,
  Button,
  Card,
  Checkbox,
  Group,
  Modal,
  MultiSelect,
  NumberInput,
  Select,
  Stack,
  Table,
  Text,
  Textarea,
  TextInput,
  Title,
} from "@mantine/core";
import { useDebouncedValue, useDisclosure } from "@mantine/hooks";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, qs, type Domain, type Page } from "../api";
import { Loading, Pager, StatusBadge, fmtDate, labelOf, useMeta } from "../components/common";
import { notifyOk } from "../components/notify";
import { NewSiteModal } from "./Sites";

function AddDomainsModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const meta = useMeta();
  const qc = useQueryClient();
  const [text, setText] = useState("");
  const [registrar, setRegistrar] = useState<string | null>(null);
  const [source, setSource] = useState<string | null>("manual");
  const names = text.split(/[\s,;]+/).map((n) => n.trim()).filter(Boolean);
  const create = useMutation({
    mutationFn: () => post<{ created: number; skipped_existing: string[] }>("/domains/bulk_create/", { names, registrar, source }),
    onSuccess: (r) => {
      notifyOk(`Added ${r.created} domains${r.skipped_existing.length ? `, ${r.skipped_existing.length} already existed` : ""}`);
      qc.invalidateQueries({ queryKey: ["domains"] });
      setText("");
      onClose();
    },
  });
  return (
    <Modal opened={opened} onClose={onClose} title="Add domains" size="lg">
      <Stack>
        <Textarea
          label="Domains"
          description="One per line, or separated by commas/spaces. Paste a CSV column straight in."
          autosize
          minRows={6}
          maxRows={16}
          value={text}
          onChange={(e) => setText(e.currentTarget.value)}
        />
        <Group grow>
          <Select
            label="Registrar"
            clearable
            data={meta.data?.registrars.map((r) => ({ value: String(r.id), label: r.name })) ?? []}
            value={registrar}
            onChange={setRegistrar}
          />
          <Select label="Source" data={meta.data?.domain_sources ?? []} value={source} onChange={setSource} />
        </Group>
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

export default function DomainsPage() {
  const meta = useMeta();
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [status, setStatus] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<number[]>([]);
  const [maxPrice, setMaxPrice] = useState<number | string>(15);
  const [siteFor, setSiteFor] = useState<{ id: number; name: string } | null>(null);
  const [addOpened, add] = useDisclosure();

  const { data, isLoading } = useQuery({
    queryKey: ["domains", debouncedQ, status, page],
    queryFn: () => api<Page<Domain>>(`/domains/${qs({ q: debouncedQ, status: status.join(","), page })}`),
    placeholderData: keepPreviousData,
  });

  const approve = useMutation({
    mutationFn: () => post<{ approved: number }>("/domains/approve_purchase/", { ids: selected, max_price: maxPrice }),
    onSuccess: (r) => {
      notifyOk(`Approved for purchase: ${r.approved}`);
      setSelected([]);
      qc.invalidateQueries({ queryKey: ["domains"] });
    },
  });

  const rows = data?.results ?? [];
  const allSelected = rows.length > 0 && rows.every((d) => selected.includes(d.id));

  return (
    <Stack>
      <Group justify="space-between">
        <Title order={2}>Domains</Title>
        <Button onClick={add.open}>Add domains</Button>
      </Group>
      <AddDomainsModal opened={addOpened} onClose={add.close} />
      <Group align="end">
        <TextInput placeholder="Search domain" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={240} />
        <MultiSelect
          placeholder="Status"
          data={meta.data?.domain_statuses ?? []}
          value={status}
          onChange={(v) => (setStatus(v), setPage(1))}
          clearable
          w={320}
        />
      </Group>
      {selected.length > 0 && (
        <Card withBorder padding="sm" bg="var(--mantine-primary-color-light)">
          <Group>
            <Text size="sm" fw={600}>
              {selected.length} selected
            </Text>
            <NumberInput size="xs" w={140} prefix="$" label="Max price each" value={maxPrice} onChange={setMaxPrice} min={1} />
            <Button size="xs" mt={18} onClick={() => approve.mutate()} loading={approve.isPending}>
              Approve purchase
            </Button>
            <Button size="xs" mt={18} variant="subtle" onClick={() => setSelected([])}>
              Clear
            </Button>
          </Group>
          <Text size="xs" c="dimmed" mt={4}>
            Approval only records consent. Real purchases still need PAID_OPERATIONS_ENABLED and a paid-enabled registrar.
          </Text>
        </Card>
      )}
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
                    onChange={() =>
                      setSelected(allSelected ? selected.filter((id) => !rows.some((d) => d.id === id)) : [...new Set([...selected, ...rows.map((d) => d.id)])])
                    }
                    aria-label="Select page"
                  />
                </Table.Th>
                <Table.Th>Domain</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th>Source</Table.Th>
                <Table.Th>Registrar</Table.Th>
                <Table.Th>Score</Table.Th>
                <Table.Th>Expires</Table.Th>
                <Table.Th>Site</Table.Th>
                <Table.Th>Added</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rows.map((d) => (
                <Table.Tr key={d.id}>
                  <Table.Td>
                    <Checkbox
                      checked={selected.includes(d.id)}
                      onChange={() => setSelected(selected.includes(d.id) ? selected.filter((x) => x !== d.id) : [...selected, d.id])}
                      aria-label={`Select ${d.name}`}
                    />
                  </Table.Td>
                  <Table.Td fw={500}>{d.name}</Table.Td>
                  <Table.Td>
                    <StatusBadge value={d.status} label={labelOf(meta.data?.domain_statuses, d.status)} />
                  </Table.Td>
                  <Table.Td>{labelOf(meta.data?.domain_sources, d.source)}</Table.Td>
                  <Table.Td>{d.registrar_name ?? "—"}</Table.Td>
                  <Table.Td>{d.score ?? "—"}</Table.Td>
                  <Table.Td>{d.expires_at ?? "—"}</Table.Td>
                  <Table.Td>
                    {d.site_id ? (
                      <Anchor component={Link} to={`/sites/${d.site_id}`} size="sm">
                        open
                      </Anchor>
                    ) : (
                      <Button size="compact-xs" variant="light" onClick={() => setSiteFor({ id: d.id, name: d.name })}>
                        Create site
                      </Button>
                    )}
                  </Table.Td>
                  <Table.Td>{fmtDate(d.created_at)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {data && <Pager count={data.count} page={page} onChange={setPage} />}
      {siteFor && <NewSiteModal opened onClose={() => setSiteFor(null)} domain={siteFor} />}
    </Stack>
  );
}
