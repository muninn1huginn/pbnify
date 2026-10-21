import { Anchor, Group, MultiSelect, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, qs, type Job, type Page } from "../api";
import { Loading, Pager, StatusBadge, fmtDate, useMeta } from "../components/common";
import { useCurrentProject } from "../components/project";

export default function JobsPage() {
  const meta = useMeta();
  const [params, setParams] = useSearchParams();
  const status = (params.get("status") ?? "").split(",").filter(Boolean);
  const [q, setQ] = useState("");
  const [debouncedQ] = useDebouncedValue(q, 300);
  const [page, setPage] = useState(1);
  const project = useCurrentProject().id;
  useEffect(() => setPage(1), [project]);

  const { data, isLoading } = useQuery({
    queryKey: ["jobs", status.join(","), debouncedQ, project, page],
    queryFn: () => api<Page<Job>>(`/jobs/${qs({ status: status.join(","), q: debouncedQ, project, page })}`),
    placeholderData: keepPreviousData,
    refetchInterval: 5000,
  });

  return (
    <Stack>
      <Title order={2}>Jobs</Title>
      <Group align="end">
        <TextInput placeholder="Search object" value={q} onChange={(e) => (setQ(e.currentTarget.value), setPage(1))} w={240} />
        <MultiSelect
          placeholder="Status"
          data={meta.data?.job_statuses ?? []}
          value={status}
          onChange={(v) => {
            const next = new URLSearchParams(params);
            if (v.length) next.set("status", v.join(","));
            else next.delete("status");
            setParams(next);
            setPage(1);
          }}
          clearable
          w={340}
        />
      </Group>
      {isLoading ? (
        <Loading />
      ) : (
        <Table.ScrollContainer minWidth={760}>
          <Table striped highlightOnHover verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>#</Table.Th>
                <Table.Th>Type</Table.Th>
                <Table.Th>Object</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th>Started</Table.Th>
                <Table.Th>Finished</Table.Th>
                <Table.Th>Error</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data?.results.map((j) => (
                <Table.Tr key={j.id}>
                  <Table.Td>
                    <Anchor component={Link} to={`/jobs/${j.id}`}>
                      {j.id}
                    </Anchor>
                  </Table.Td>
                  <Table.Td>{j.job_type}</Table.Td>
                  <Table.Td>
                    {j.target_model === "site" ? (
                      <Anchor component={Link} to={`/sites/${j.object_id}`}>
                        {j.object_repr}
                      </Anchor>
                    ) : (
                      j.object_repr
                    )}
                  </Table.Td>
                  <Table.Td>
                    <StatusBadge value={j.status} />
                  </Table.Td>
                  <Table.Td>{fmtDate(j.created_at)}</Table.Td>
                  <Table.Td>{fmtDate(j.finished_at)}</Table.Td>
                  <Table.Td maw={360}>
                    <Text size="xs" c="red" lineClamp={2}>
                      {j.error}
                    </Text>
                  </Table.Td>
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
