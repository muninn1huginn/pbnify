import {
  Anchor,
  Badge,
  Button,
  Checkbox,
  Group,
  Select,
  Text,
  TextInput,
  Tooltip,
} from "@mantine/core";
import { useDebouncedValue } from "@mantine/hooks";
import { IconSearch } from "@tabler/icons-react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api, qs } from "../../api";
import { Loading, StatusBadge, ago, fmtDate } from "../../components/common";
import DataTable, { type Column } from "../../components/DataTable";
import {
  CheckAllButton,
  HealthBadge,
  ProblemsList,
  RenewModal,
  RowActions,
  renewalPrice,
} from "./DomainHealth";
import { SourceMark, plural, usd, type DomainRow } from "./shared";

// One page of the list: the server filters, sorts and pages it (22 000 domains do not fit a browser table).
type Ledger = {
  rows: DomainRow[];
  count: number;
  page: number;
  page_size: number;
  /** every domain on the platform */
  totals: {
    domains: number;
    registered: number;
    yearly_cost: string;
    lapsing: number;
    at_risk: number;
  };
  /** the domains these filters match, all pages */
  matching: {
    domains: number;
    auto_renew_off: number;
    yearly_cost: string;
    purchase_price: string;
    lapsing_renewable: number;
  };
  at_risk: Pick<DomainRow, "id" | "name" | "health_problems">[];
  options: {
    registrars: { value: string; label: string }[];
    projects: { value: string; label: string }[];
    statuses: string[];
  };
};

const FILTERS = ["q", "registrar", "project", "status", "auto_renew", "expiring", "unpriced", "lapsing", "health"];

const HEALTH_FILTER = [
  { value: "problems", label: "Health problems" },
  { value: "critical", label: "At risk" },
  { value: "unchecked", label: "Not checked" },
];

const dim = (text: string | null | undefined) => (
  <Text size="xs" c="dimmed" lh={1.3}>
    {text || "—"}
  </Text>
);

// Related fields share a cell (the second one dimmed below), so the list fits without scrolling sideways; the CSV
// still has each of them as a column of its own (extraCsv).
const COLUMNS: Column<DomainRow>[] = [
  {
    key: "name",
    label: "Domain",
    value: (d) => d.name,
    render: (d) => (
      <div>
        {d.site_id ? (
          <Anchor
            component={Link}
            to={`/sites/${d.site_id}`}
            size="sm"
            fw={600}
          >
            {d.name}
          </Anchor>
        ) : (
          <Text size="sm" fw={600}>
            {d.name}
          </Text>
        )}
        {dim(d.project)}
      </div>
    ),
    extraCsv: [{ label: "Project", value: (d) => d.project }],
  },
  {
    key: "registrar",
    label: "Registrar",
    value: (d) => d.registrar,
    render: (d) => <Text size="sm">{d.registrar ?? "—"}</Text>,
  },
  {
    key: "status",
    label: "Status",
    value: (d) => d.status,
    render: (d) => <StatusBadge value={d.status} />,
  },
  {
    key: "site",
    label: "Site",
    value: (d) => d.site_status,
    render: (d) =>
      d.site_status ? (
        <div>
          <StatusBadge value={d.site_status} />
          {d.server ? dim(d.server) : null}
        </div>
      ) : (
        <Text size="sm">—</Text>
      ),
    csv: "Site status",
    extraCsv: [{ label: "Server", value: (d) => d.server }],
  },
  {
    key: "expires_at",
    label: "Expires",
    value: (d) => d.expires_at,
    render: (d) =>
      d.expires_at ? (
        <div style={{ whiteSpace: "nowrap" }}>
          <Text size="sm">{d.expires_at}</Text>
          {d.days_left != null && (
            <Badge
              size="xs"
              variant="light"
              color={
                d.days_left < 0 || (d.lapsing && d.days_left <= 30)
                  ? "red"
                  : d.days_left <= 30 || d.lapsing
                    ? "orange"
                    : "gray"
              }
            >
              {d.days_left} d
            </Badge>
          )}
        </div>
      ) : (
        <Text size="sm">—</Text>
      ),
    extraCsv: [{ label: "Days left", value: (d) => d.days_left }],
  },
  {
    key: "auto_renew",
    label: "Auto-renew",
    value: (d) => d.auto_renew,
    render: (d) =>
      d.registered ? (
        <Tooltip
          label={
            d.lapsing
              ? "Expires within 90 days and will lapse"
              : d.auto_renew
                ? "Renews at the registrar on its own"
                : "Renew it by hand at the registrar"
          }
          disabled={!d.lapsing && d.auto_renew}
        >
          <Badge
            size="sm"
            variant="light"
            color={d.auto_renew ? "teal" : "red"}
          >
            {d.auto_renew ? "on" : "off"}
          </Badge>
        </Tooltip>
      ) : (
        <Text size="sm">—</Text>
      ),
  },
  {
    key: "yearly_cost",
    label: "Per year",
    value: (d) => d.yearly_cost,
    align: "right",
    render: (d) => (
      <div style={{ whiteSpace: "nowrap" }}>
        <Text size="sm">
          {usd(d.yearly_cost)}
          <SourceMark source={d.price_source} />
        </Text>
        {d.renewal_price != null &&
          dim(
            `renews ${usd(d.renewal_price)}${d.renewal_years && d.renewal_years > 1 ? ` / ${d.renewal_years} yr` : ""}`,
          )}
      </div>
    ),
    extraCsv: [
      {
        label: "Renewal price",
        value: (d) => d.renewal_price ?? d.purchase_price,
      },
      { label: "Renewal years", value: (d) => d.renewal_years },
      { label: "Price from", value: (d) => d.price_source },
    ],
  },
  {
    key: "purchase_price",
    label: "Bought for",
    value: (d) => d.purchase_price,
    align: "right",
    render: (d) => (
      <div style={{ whiteSpace: "nowrap" }}>
        <Text size="sm">{usd(d.purchase_price)}</Text>
        {d.purchased_at ? dim(d.purchased_at) : null}
      </div>
    ),
    extraCsv: [{ label: "Bought on", value: (d) => d.purchased_at }],
  },
  {
    key: "synced_at",
    label: "Read",
    value: (d) => d.synced_at,
    render: (d) => (
      <Tooltip
        label={
          d.synced_at ? fmtDate(d.synced_at) : "Never read from the registrar"
        }
      >
        <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
          {ago(d.synced_at)}
        </Text>
      </Tooltip>
    ),
    csv: "Synced at",
  },
];

const EXPIRING = [
  { value: "30", label: "Expires in 30 days" },
  { value: "90", label: "Expires in 90 days" },
  { value: "365", label: "Expires in a year" },
];

export default function DomainsTab() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const registrar = params.get("registrar") ?? "";
  const project = params.get("project") ?? "";
  const status = params.get("status") ?? "registered"; // the domains that cost money; "all" shows the rest
  const autoRenew = params.get("auto_renew") ?? "";
  const expiring = params.get("expiring") ?? "";
  const unpriced = params.get("unpriced") === "1";
  const lapsing = params.get("lapsing") === "1";
  const healthFilter = params.get("health") ?? "";
  const sort = {
    key: params.get("sort") ?? "expires_at",
    desc: params.get("desc") === "1",
  };
  const page = Number(params.get("page") ?? 1) || 1;
  const [debouncedQ] = useDebouncedValue(q, 300);
  const filters: Record<string, string> = {
    ...Object.fromEntries(FILTERS.map((k) => [k, params.get(k) ?? ""])),
    q: debouncedQ,
    status,
  };
  const query = { ...filters, sort: sort.key, desc: sort.desc ? "1" : "" };
  const { data, isLoading } = useQuery({
    queryKey: ["costs", "domains", query, page],
    queryFn: () => api<Ledger>(`/costs/domains/${qs({ ...query, page })}`),
    placeholderData: keepPreviousData,
  });
  // what is ticked stays ticked on other pages and through other filters (the rows themselves: the modal prices them)
  const [selected, setSelected] = useState<Map<number, DomainRow>>(new Map());
  const [renewing, setRenewing] = useState<DomainRow[] | null>(null);
  const [selecting, setSelecting] = useState(false);
  const set = (key: string, value: string | null | boolean) =>
    setParams(
      (p) => {
        const v = value === true ? "1" : value || "";
        if (v) p.set(key, v);
        else p.delete(key);
        if (key !== "page") p.delete("page"); // another filter or order: from its first page
        return p;
      },
      { replace: true },
    );

  const rows = data?.rows ?? [];
  const options = {
    registrars: data?.options.registrars ?? [],
    projects: data?.options.projects ?? [],
    statuses: [
      { value: "registered", label: "Registered" },
      { value: "all", label: "All statuses" },
      ...(data?.options.statuses ?? []).map((s) => ({
        value: s,
        label: s.replace(/_/g, " "),
      })),
    ],
  };
  const selectLapsing = () => {
    setSelecting(true);
    api<Ledger>(
      `/costs/domains/${qs({ ...filters, lapsing: "1", renewable: "1", page_size: 1000 })}`,
    )
      .then((r) => setSelected(new Map(r.rows.map((d) => [d.id, d]))))
      .finally(() => setSelecting(false));
  };

  const toggle = (d: DomainRow) =>
    setSelected((s) => {
      const next = new Map(s);
      if (next.has(d.id)) next.delete(d.id);
      else next.set(d.id, d);
      return next;
    });
  const columns: Column<DomainRow>[] = [
    {
      key: "select",
      label: "",
      value: () => "",
      csv: false,
      sortable: false,
      width: 32,
      render: (d) =>
        d.registered ? (
          <Checkbox
            size="xs"
            checked={selected.has(d.id)}
            onChange={() => toggle(d)}
            aria-label={`Select ${d.name}`}
          />
        ) : null,
    },
    ...COLUMNS.slice(0, 3),
    {
      key: "health",
      label: "Health",
      value: (d) => d.health ?? "",
      render: (d) => <HealthBadge d={d} />,
      extraCsv: [
        {
          label: "Health problems",
          value: (d) => d.health_problems.map((p) => p.message).join("; "),
        },
      ],
    },
    ...COLUMNS.slice(3),
    {
      key: "actions",
      label: "",
      value: () => "",
      csv: false,
      sortable: false,
      width: 40,
      render: (d) => <RowActions d={d} onRenew={(row) => setRenewing([row])} />,
    },
  ];
  const chosen = [...selected.values()];

  if (isLoading || !data) return <Loading />;
  return (
    <>
      <ProblemsList rows={data.at_risk} total={data.totals.at_risk} />
      {chosen.length > 0 && (
        <Group
          mb="sm"
          gap="sm"
          p="xs"
          style={{
            background: "var(--mantine-primary-color-light)",
            borderRadius: 6,
          }}
        >
          <Text size="sm" fw={600}>
            {plural(chosen.length, "domain")} selected
          </Text>
          <Button size="xs" color="teal" onClick={() => setRenewing(chosen)}>
            Renew… (
            {usd(chosen.reduce((a, d) => a + (renewalPrice(d, 1) ?? 0), 0))} a
            year)
          </Button>
          <Button
            size="xs"
            variant="subtle"
            onClick={() => setSelected(new Map())}
          >
            Clear
          </Button>
        </Group>
      )}
      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(d) => d.id}
        minWidth={1000}
        empty={
          data.totals.domains ? "Nothing matches these filters" : "No domains yet"
        }
        remote={{
          count: data.count,
          page: data.page,
          pageSize: data.page_size,
          onPage: (p) => set("page", p > 1 ? String(p) : null),
          sort,
          onSort: (s) =>
            setParams(
              (p) => {
                p.set("sort", s.key);
                if (s.desc) p.set("desc", "1");
                else p.delete("desc");
                p.delete("page");
                return p;
              },
              { replace: true },
            ),
          csvHref: `/api/costs/domains/export/${qs(query)}`,
          footer: {
            name: `${data.matching.domains} domains`,
            auto_renew: `${data.matching.auto_renew_off} off`,
            yearly_cost: usd(Number(data.matching.yearly_cost)),
            purchase_price: usd(Number(data.matching.purchase_price)),
          },
        }}
        toolbar={
          <>
            <TextInput
              placeholder="Search domain, project, server"
              value={q}
              onChange={(e) => set("q", e.currentTarget.value)}
              w={220}
              leftSection={<IconSearch size={14} />}
            />
            <Select
              w={160}
              placeholder="All registrars"
              clearable
              data={options.registrars}
              value={registrar || null}
              onChange={(v) => set("registrar", v)}
            />
            <Select
              w={160}
              placeholder="All projects"
              clearable
              searchable
              data={options.projects}
              value={project || null}
              onChange={(v) => set("project", v)}
            />
            <Select
              w={150}
              data={options.statuses}
              value={status}
              allowDeselect={false}
              onChange={(v) => set("status", v === "registered" ? null : v)}
            />
            <Select
              w={140}
              placeholder="Auto-renew"
              clearable
              data={[
                { value: "on", label: "Auto-renew on" },
                { value: "off", label: "Auto-renew off" },
              ]}
              value={autoRenew || null}
              onChange={(v) => set("auto_renew", v)}
            />
            <Select
              w={170}
              placeholder="Any expiry"
              clearable
              data={EXPIRING}
              value={expiring || null}
              onChange={(v) => set("expiring", v)}
            />
            <Checkbox
              label="Without a price"
              checked={unpriced}
              onChange={(e) => set("unpriced", e.currentTarget.checked)}
              mb={8}
            />
            <Checkbox
              label="Will lapse"
              checked={lapsing}
              onChange={(e) => set("lapsing", e.currentTarget.checked)}
              mb={8}
            />
            <Select
              w={160}
              placeholder="Any health"
              clearable
              data={HEALTH_FILTER}
              value={healthFilter || null}
              onChange={(v) => set("health", v)}
            />
            <CheckAllButton />
            {data.matching.lapsing_renewable > 0 && (
              <Button
                size="xs"
                variant="light"
                color="teal"
                mb={2}
                loading={selecting}
                onClick={selectLapsing}
              >
                Select the lapsing ones
              </Button>
            )}
          </>
        }
      />
      {renewing && (
        <RenewModal
          domains={renewing}
          onClose={() => (setRenewing(null), setSelected(new Map()))}
        />
      )}
    </>
  );
}
