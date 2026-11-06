/** The domain of a new site, typed or picked from the chosen registrar account: its domains without a site
 * (GET /domains/in_registrar/, read from the registrar's API and cached a few minutes on the server). */
import { ActionIcon, Autocomplete, Loader, Tooltip } from "@mantine/core";
import { IconRefresh } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";

interface AccountDomains {
  domains: { name: string; on_platform: boolean }[];
  supported: boolean;
  error: string;
  more?: number;
}

export function RegistrarDomainInput({
  registrar,
  value,
  onChange,
  placeholder = "example.com",
}: {
  registrar: string | null;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) {
  const qc = useQueryClient();
  const key = ["registrar-domains", registrar];
  const list = useQuery({
    queryKey: key,
    queryFn: () => api<AccountDomains>(`/domains/in_registrar/?registrar=${registrar}`),
    enabled: Boolean(registrar),
    staleTime: 60_000,
  });
  const refresh = async () => qc.setQueryData(key, await api<AccountDomains>(`/domains/in_registrar/?registrar=${registrar}&fresh=1`));
  const data = list.data;
  const description = !registrar
    ? "Choose the registrar first: its account's domains are offered here"
    : list.isLoading
      ? "Reading the registrar account…"
      : data?.error
        ? `${data.error}. Type the domain instead`
        : data
          ? `${data.domains.length}${data.more ? `+${data.more}` : ""} domains in the account without a site; or type one`
          : undefined;
  return (
    <Autocomplete
      label="Domain"
      placeholder={placeholder}
      description={description}
      data={data?.domains.map((d) => d.name) ?? []}
      value={value}
      onChange={onChange}
      limit={50}
      maxDropdownHeight={280}
      rightSection={
        list.isFetching ? (
          <Loader size="xs" />
        ) : registrar && data?.supported !== false ? (
          <Tooltip label="Read the account again" withArrow>
            <ActionIcon variant="subtle" size="sm" onClick={refresh} aria-label="Read the account again">
              <IconRefresh size={14} />
            </ActionIcon>
          </Tooltip>
        ) : null
      }
    />
  );
}
