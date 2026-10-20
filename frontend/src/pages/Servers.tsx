import { Progress, Stack, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, qs, type Page, type Server } from "../api";
import { Loading, Pager, StatusBadge, fmtDate } from "../components/common";

export default function ServersPage() {
  const [page, setPage] = useState(1);
  const { data, isLoading } = useQuery({
    queryKey: ["servers", page],
    queryFn: () => api<Page<Server>>(`/servers/${qs({ page })}`),
  });
  return (
    <Stack>
      <Title order={2}>Servers</Title>
      {isLoading ? (
        <Loading />
      ) : (
        <Table.ScrollContainer minWidth={760}>
          <Table striped verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Name</Table.Th>
                <Table.Th>Provider</Table.Th>
                <Table.Th>IPv4</Table.Th>
                <Table.Th>Region</Table.Th>
                <Table.Th>ASN</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th w={160}>Load</Table.Th>
                <Table.Th>$/month</Table.Th>
                <Table.Th>Created</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data?.results.map((s) => (
                <Table.Tr key={s.id}>
                  <Table.Td fw={500}>{s.name}</Table.Td>
                  <Table.Td>{s.provider_name}</Table.Td>
                  <Table.Td>{s.ipv4 ?? "—"}</Table.Td>
                  <Table.Td>{s.region || "—"}</Table.Td>
                  <Table.Td>{s.asn || "—"}</Table.Td>
                  <Table.Td>
                    <StatusBadge value={s.status} />
                  </Table.Td>
                  <Table.Td>
                    <Progress value={(100 * s.site_count) / Math.max(1, s.capacity)} size="sm" />
                    <Text size="xs" c="dimmed">
                      {s.site_count} / {s.capacity} sites{s.site_count === 0 ? " — idle cost" : ""}
                    </Text>
                  </Table.Td>
                  <Table.Td>{s.monthly_cost}</Table.Td>
                  <Table.Td>{fmtDate(s.created_at)}</Table.Td>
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
