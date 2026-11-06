/** Domains in a registrar account, for the forms that name one: a new site's domain (typed or picked) and Add domains
 * (picked by the dozen). GET /domains/in_registrar/: the account's domains without a site, read from the registrar's
 * API and cached a few minutes on the server; ?fresh=1 reads the account again. */
import { ActionIcon, Autocomplete, Button, Group, Loader, MultiSelect, Tooltip } from "@mantine/core";
import { IconRefresh } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";

interface AccountDomains {
  domains: { name: string; on_platform: boolean }[];
  supported: boolean;
  error: string;
  more?: number;
}

function useAccountDomains(registrar: string | null) {
  const qc = useQueryClient();
  const key = ["registrar-domains", registrar];
  const list = useQuery({
    queryKey: key,
    queryFn: () => api<AccountDomains>(`/domains/in_registrar/?registrar=${registrar}`),
    enabled: Boolean(registrar),
    staleTime: 60_000,
  });
  const refresh = async () => qc.setQueryData(key, await api<AccountDomains>(`/domains/in_registrar/?registrar=${registrar}&fresh=1`));
  /** what the field says under it: what to do first, that it is reading, why there is no list, or how many */
  const describe = (count: number, what: string) =>
    !registrar
      ? "Choose the registrar first: its account's domains are offered here"
      : list.isLoading
        ? "Reading the registrar account…"
        : list.data?.error
          ? `${list.data.error}. Type the domains instead`
          : list.data
            ? `${count}${list.data.more ? "+" : ""} ${what}`
            : undefined;
  const right = list.isFetching ? (
    <Loader size="xs" />
  ) : registrar && list.data?.supported !== false ? (
    <Tooltip label="Read the account again" withArrow>
      <ActionIcon variant="subtle" size="sm" onClick={refresh} aria-label="Read the account again">
        <IconRefresh size={14} />
      </ActionIcon>
    </Tooltip>
  ) : null;
  return { domains: list.data?.domains ?? [], describe, right };
}

/** One domain for a new site: the account's domains without a site, or any typed one. */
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
  const account = useAccountDomains(registrar);
  return (
    <Autocomplete
      label="Domain"
      placeholder={placeholder}
      description={account.describe(account.domains.length, "domains in the account without a site; or type one")}
      data={account.domains.map((d) => d.name)}
      value={value}
      onChange={onChange}
      limit={50}
      maxDropdownHeight={280}
      rightSection={account.right}
    />
  );
}

/** Domains to add to the platform: the account's domains it does not track yet. */
export function RegistrarDomainsPicker({ registrar, value, onChange }: { registrar: string | null; value: string[]; onChange: (v: string[]) => void }) {
  const account = useAccountDomains(registrar);
  const missing = account.domains.filter((d) => !d.on_platform).map((d) => d.name);
  return (
    <Group align="end" gap="xs" wrap="nowrap">
      <MultiSelect
        style={{ flex: 1 }}
        label="From the registrar account"
        placeholder={missing.length ? "Search the account" : undefined}
        description={account.describe(missing.length, "domains in the account are not on the platform yet")}
        data={missing}
        value={value}
        onChange={onChange}
        searchable
        limit={100}
        maxDropdownHeight={280}
        rightSection={account.right}
      />
      <Button variant="light" onClick={() => onChange(missing)} disabled={!missing.length || value.length === missing.length}>
        All {missing.length}
      </Button>
    </Group>
  );
}
