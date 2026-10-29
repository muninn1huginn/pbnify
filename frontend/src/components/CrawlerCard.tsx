import { Alert, Anchor, Button, Card, Code, Collapse, Group, Select, Stack, Table, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api, post, put, type CrawlerAction, type CrawlerRule, type NetworkRule, type SiteCrawlerPolicy } from "../api";
import { ActionBadge, NETWORK_ACTIONS, actionsFor } from "../pages/crawler/shared";
import { fmtDate } from "./common";
import { notifyOk } from "./notify";

const SOURCE: Record<string, string> = { default: "platform rule", site: "this site" };

/** The site's crawler access policy: what applies and why; admins set per-site overrides, apply and roll back. */
export default function CrawlerCard({ siteId, isAdmin }: { siteId: number; isAdmin: boolean }) {
  const qc = useQueryClient();
  const key = ["site-crawler", siteId];
  const policy = useQuery({ queryKey: key, queryFn: () => api<SiteCrawlerPolicy>(`/sites/${siteId}/crawler_policy/`) });
  const rules = useQuery({ queryKey: ["crawler-rules"], queryFn: () => api<CrawlerRule[]>("/crawler/rules/"), enabled: isAdmin });
  const netRules = useQuery({ queryKey: ["crawler-network-rules"], queryFn: () => api<NetworkRule[]>("/crawler/network-rules/"), enabled: isAdmin });
  const [showConfig, setShowConfig] = useState(false);
  // "ua:<id>" a User-Agent rule, "net:<id>" a network rule
  const [ruleId, setRuleId] = useState<string | null>(null);
  const [action, setAction] = useState<string | null>(null);
  const [kind, id] = ruleId?.split(":") ?? [];
  const picked = kind === "ua" ? rules.data?.find((r) => String(r.id) === id) : undefined;
  const set = useMutation({
    mutationFn: (value: CrawlerAction | null) =>
      put<SiteCrawlerPolicy>(`/sites/${siteId}/crawler_policy/`, { [kind === "net" ? "network_overrides" : "overrides"]: { [id]: value } }),
    onSuccess: (p) => (notifyOk("Saved: apply to send it to the server"), qc.setQueryData(key, p), setRuleId(null), setAction(null)),
  });
  const apply = useMutation({
    mutationFn: () => post<{ id: number; status: string }>("/crawler/apply/", { site_ids: [siteId], reason: "site policy" }),
    onSuccess: (r) => (notifyOk(`Apply #${r.id}: ${r.status}`), qc.invalidateQueries({ queryKey: key })),
  });
  const rollback = useMutation({
    mutationFn: () => post<{ restored: boolean; policy: SiteCrawlerPolicy }>(`/sites/${siteId}/crawler_rollback/`),
    onSuccess: (r) => (notifyOk(r.restored ? "Previous config restored" : "Nothing to restore"), qc.setQueryData(key, r.policy)),
  });
  const p = policy.data;
  if (!p) return null;
  const last = p.last_result;
  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs">
        <Text fw={600}>Crawler access</Text>
        <Group gap="xs">
          {isAdmin && p.deployed && p.pending && (
            <Button size="xs" onClick={() => apply.mutate()} loading={apply.isPending}>
              Apply
            </Button>
          )}
          {isAdmin && p.deployed && p.has_previous && (
            <Button size="xs" variant="default" onClick={() => window.confirm("Put the previous Caddy config back?") && rollback.mutate()} loading={rollback.isPending}>
              Roll back config
            </Button>
          )}
          {isAdmin && (
            <Anchor component={Link} to="/crawler-access" size="sm">
              All rules
            </Anchor>
          )}
        </Group>
      </Group>
      <Stack gap="xs">
        {p.pending && p.deployed && (
          <Alert color="yellow" variant="light" py={6}>
            The server does not have this policy yet.
          </Alert>
        )}
        {last.at && !last.ok && (
          <Alert color="red" variant="light" py={6}>
            Last apply {last.rolled_back ? "rolled back" : "failed"}: {last.error}
          </Alert>
        )}
        {p.gate && (
          <Alert color="violet" variant="light" py={6}>
            Behind the gate{" "}
            <Anchor component={Link} to="/crawler-access?tab=gates" size="sm">
              {p.gate.name}
            </Anchor>
            : open only to {p.gate.user_agents} bot(s) by User-Agent and {p.gate.networks} network(s); everyone else gets {p.gate.status}
            {p.gate.template ? ` (${p.gate.template})` : ""}.
          </Alert>
        )}
        {p.networks.length > 0 && (
          <Table verticalSpacing={4}>
            <Table.Tbody>
              {p.networks.map((e) => (
                <Table.Tr key={e.rule}>
                  <Table.Td>
                    {e.name}
                    <Text span size="xs" c="dimmed">
                      {" "}
                      · {e.networks} network{e.networks === 1 ? "" : "s"}, any User-Agent
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <ActionBadge action={e.action} />
                  </Table.Td>
                  <Table.Td>
                    <Text size="xs" c="dimmed">
                      {SOURCE[e.source] ?? e.source}
                      {e.template ? ` · page ${e.template}` : ""}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
        {p.entries.filter((e) => e.action !== "allow").length === 0 ? (
          p.networks.length === 0 && (
            <Text size="sm" c="dimmed">
              No rule acts on this site: every client gets the site.
            </Text>
          )
        ) : (
          <Table verticalSpacing={4}>
            <Table.Tbody>
              {p.entries
                .filter((e) => e.action !== "allow" || e.source !== "default")
                .map((e) => (
                  <Table.Tr key={e.rule}>
                    <Table.Td>{e.name}</Table.Td>
                    <Table.Td>
                      <ActionBadge action={e.action} />
                    </Table.Td>
                    <Table.Td>
                      <Text size="xs" c="dimmed">
                        {SOURCE[e.source] ?? e.source.replace(/^experiment:(\d+):/, "A/B test #$1, variant ")}
                        {e.template ? ` · page ${e.template}` : ""}
                      </Text>
                    </Table.Td>
                  </Table.Tr>
                ))}
            </Table.Tbody>
          </Table>
        )}
        {p.scoped && (
          <Alert color="blue" variant="light" py={6}>
            <Text size="sm">
              Controlled A/B test: requests from {p.scoped.scope.length ? p.scoped.scope.join(", ") : "no enabled source (nobody)"} get instead:
            </Text>
            {p.scoped.entries
              .filter((e) => e.source.startsWith("experiment:"))
              .map((e) => (
                <Group key={e.rule} gap={6} mt={4}>
                  <Text size="sm">{e.name}</Text>
                  <ActionBadge action={e.action} />
                  {e.template && (
                    <Text size="xs" c="dimmed">
                      page {e.template}
                    </Text>
                  )}
                </Group>
              ))}
          </Alert>
        )}
        {isAdmin && rules.data && netRules.data && (
          <Group align="end" gap="xs">
            <Select
              size="xs"
              label="Override for this site"
              placeholder="Rule…"
              searchable
              w={200}
              data={[
                ...(netRules.data.length ? [{ group: "By address", items: netRules.data.map((r) => ({ value: `net:${r.id}`, label: r.name })) }] : []),
                { group: "By User-Agent", items: rules.data.map((r) => ({ value: `ua:${r.id}`, label: r.name })) },
              ]}
              value={ruleId}
              onChange={(v) => {
                setRuleId(v);
                const [k, i] = v?.split(":") ?? [];
                setAction(i ? ((k === "net" ? p.network_overrides : p.overrides)[i] ?? null) : null);
              }}
            />
            <Select
              size="xs"
              w={190}
              placeholder="Action…"
              data={[
                { value: "clear", label: "Follow the platform rule" },
                ...(kind === "net" ? NETWORK_ACTIONS : actionsFor(picked?.category).filter((a) => !a.disabled)),
              ]}
              value={action}
              onChange={setAction}
              disabled={!ruleId}
            />
            <Button
              size="xs"
              variant="light"
              disabled={!ruleId || !action}
              loading={set.isPending}
              onClick={() => ruleId && action && set.mutate(action === "clear" ? null : (action as CrawlerAction))}
            >
              Set
            </Button>
          </Group>
        )}
        <Group gap="xs">
          <Text size="xs" c="dimmed">
            {p.applied_at ? `Applied ${fmtDate(p.applied_at)}` : "Not applied yet"}
            {p.logging && " · access log on"}
          </Text>
          {p.caddy && (
            <Anchor size="xs" onClick={() => setShowConfig((v) => !v)}>
              {showConfig ? "Hide" : "Show"} Caddy rules
            </Anchor>
          )}
        </Group>
        <Collapse in={showConfig}>
          <Code block style={{ fontSize: 11 }}>
            {p.caddy}
          </Code>
        </Collapse>
      </Stack>
    </Card>
  );
}
