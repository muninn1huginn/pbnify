/** Deployed sites picked by searching on the server (/crawler/sites/): with thousands of sites the page never
 * loads them all. The picked ones keep their labels while the search moves on. */
import { MultiSelect, Select } from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { api, qs, type CrawlerSite } from "../../api";

type Found = { count: number; results: CrawlerSite[] };

function useSiteSearch(search: string) {
  const [q] = useDebouncedValue(search.trim(), 250);
  return useQuery({
    queryKey: ["crawler-sites", q],
    queryFn: () => api<Found>(`/crawler/sites/${qs({ q })}`),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });
}

/** Options = what the search found + what is already picked (its labels remembered), the count in the hint. */
function useOptions(search: string, picked: string[]) {
  const found = useSiteSearch(search);
  const labels = useRef(new Map<string, string>());
  for (const s of found.data?.results ?? []) labels.current.set(String(s.id), s.domain);
  const data = [
    ...picked.map((v) => ({ value: v, label: labels.current.get(v) ?? `#${v}` })),
    ...(found.data?.results ?? []).filter((s) => !picked.includes(String(s.id))).map((s) => ({ value: String(s.id), label: s.domain })),
  ];
  const more = (found.data?.count ?? 0) - (found.data?.results.length ?? 0);
  return { data, more, loading: found.isFetching };
}

export function SitesMultiSelect({ value, onChange, label, description }: { value: string[]; onChange: (v: string[]) => void; label: string; description?: string }) {
  const [search, setSearch] = useState("");
  const { data, more } = useOptions(search, value);
  return (
    <MultiSelect
      label={label}
      description={description}
      placeholder="Type to search the deployed sites"
      data={data}
      value={value}
      onChange={onChange}
      searchable
      searchValue={search}
      onSearchChange={setSearch}
      filter={({ options }) => options} // the server has filtered already
      nothingFoundMessage="No deployed site matches"
      rightSectionWidth={more > 0 ? 90 : undefined}
      rightSection={more > 0 ? <span style={{ fontSize: 11, opacity: 0.6 }}>+{more} more</span> : undefined}
    />
  );
}

export function SiteSelect({ value, onChange, label }: { value: string | null; onChange: (v: string | null) => void; label: string }) {
  const [search, setSearch] = useState("");
  const { data } = useOptions(search, value ? [value] : []);
  return (
    <Select
      label={label}
      placeholder="Type to search the deployed sites"
      data={data}
      value={value}
      onChange={(v) => (onChange(v), setSearch(""))}
      searchable
      searchValue={search}
      onSearchChange={setSearch}
      filter={({ options }) => options}
      nothingFoundMessage="No deployed site matches"
    />
  );
}
