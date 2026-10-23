/** One entry of an anchor plan: an acceptor from the catalogue, the anchor, a donor that can take it now, and
 * where on the donor. Only what the type needs is asked; the URL, the domain and the design come from the
 * acceptor and the site.
 *
 * An address is checked on the live site: a page that exists is edited, one that does not is offered as a new
 * page at that address (the operator decides). Something that looks like a duplicate is shown and made only
 * when the operator confirms it. */
import { Alert, Anchor, Button, Checkbox, Group, List, Modal, SegmentedControl, Select, Stack, Text, TextInput } from "@mantine/core";
import { IconSearch } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError, patch, post, type LpLinkKind, type LpNav, type LpPageCheck, type LpType, type Placement } from "../../api";
import { notifyOk } from "../../components/notify";
import { TYPE_LABELS, useAcceptors, useDonors, useInvalidate, useLpMeta } from "./shared";

type Form = Pick<
  Placement,
  "acceptor" | "donor_site" | "anchor_text" | "placement_type" | "source_page_url" | "new_page_topic" | "new_page_path" | "nav_placement" | "disclosure_type" | "link_kind"
> & { id?: number };

/** The duplicate reasons of a 400 from the placements API, if that is what it was. */
function duplicateReasons(error: unknown): string[] {
  const body = error instanceof ApiError ? (error.body as Record<string, unknown> | null) : null;
  return Array.isArray(body?.duplicate) ? (body.duplicate as string[]) : [];
}

function PageCheck({ check, onNewPage }: { check: LpPageCheck; onNewPage: () => void }) {
  if (check.exists)
    return (
      <Text size="xs" c="teal">
        {check.path} exists{check.title ? `: “${check.title}”` : ""}. The link is added to it.
      </Text>
    );
  return (
    <Alert color="orange" variant="light" p="xs">
      <Text size="sm">
        There is no page at {check.path}
        {check.status ? ` (HTTP ${check.status})` : ""}.
      </Text>
      {check.suggest === "new_page" ? (
        <Anchor component="button" size="sm" onClick={onNewPage}>
          Create a new page at {check.path} instead
        </Anchor>
      ) : (
        <Text size="xs">{check.detail}</Text>
      )}
    </Alert>
  );
}

export function PlacementForm({ plan, placement, onClose }: { plan: number; placement?: Placement; onClose: () => void }) {
  const meta = useLpMeta();
  const acceptors = useAcceptors();
  const donors = useDonors(true);
  const invalidate = useInvalidate();
  const [form, setForm] = useState<Partial<Form>>(
    placement ?? { anchor_text: "", placement_type: "homepage", source_page_url: "", new_page_topic: "", new_page_path: "", disclosure_type: "sponsored", link_kind: "sponsored" },
  );
  const [headerAgreed, setHeaderAgreed] = useState(placement?.nav_placement === "header");
  const [confirmDuplicate, setConfirmDuplicate] = useState(false);
  const [check, setCheck] = useState<LpPageCheck | null>(null);
  const set = <K extends keyof Form>(k: K, v: Form[K]) => {
    setForm((f) => ({ ...f, [k]: v }));
    setConfirmDuplicate(false);
    if (k === "source_page_url" || k === "donor_site") setCheck(null);
  };
  const checkPage = useMutation({
    mutationFn: () => post<LpPageCheck>("/link-placement/page-check/", { donor_site: form.donor_site, url: form.source_page_url }),
    onSuccess: setCheck,
  });
  const save = useMutation({
    mutationFn: () => {
      const body = { ...form, plan, confirm_duplicate: confirmDuplicate };
      return form.id ? patch(`/link-placement/placements/${form.id}/`, body) : post("/link-placement/placements/", body);
    },
    onSuccess: () => (notifyOk("Saved"), invalidate(), onClose()),
    // field errors and duplicates are shown in the form, next to what they are about
    meta: { handles: [400] },
  });
  const duplicates = duplicateReasons(save.error);
  const asNewPage = () => {
    setForm((f) => ({ ...f, placement_type: "new_page", new_page_path: check?.path ?? "", new_page_topic: f.new_page_topic || check?.topic || "" }));
    setCheck(null);
  };
  const donor = donors.data?.find((d) => d.id === form.donor_site);
  const type = form.placement_type ?? "homepage";
  const paid = form.link_kind !== "editorial";
  const missing =
    !form.acceptor ||
    !form.donor_site ||
    !form.anchor_text?.trim() ||
    (type === "existing_page" && !form.source_page_url?.trim()) ||
    (type === "new_page" && !form.new_page_topic?.trim()) ||
    (form.nav_placement === "header" && !headerAgreed) ||
    (duplicates.length > 0 && !confirmDuplicate);
  return (
    <Modal opened onClose={onClose} title={form.id ? "Edit placement" : "Add placement"} size="lg">
      <Stack>
        <Select
          label="Acceptor"
          placeholder="From the catalogue"
          data={(acceptors.data ?? []).filter((a) => a.status === "active").map((a) => ({ value: String(a.id), label: `${a.name} — ${a.target_url}` }))}
          value={form.acceptor ? String(form.acceptor) : null}
          onChange={(v) => set("acceptor", Number(v))}
          searchable
          required
        />
        <TextInput label="Anchor" description="The link's text, exactly as it will appear" value={form.anchor_text} onChange={(e) => set("anchor_text", e.currentTarget.value)} required />
        <Select
          label="Donor site"
          description="Live, healthy, deployed by a deploy that succeeded and not being changed now"
          placeholder="Pick a site"
          data={(donors.data ?? []).map((d) => ({ value: String(d.id), label: `${d.domain}${d.available ? "" : " — not available"}`, disabled: !d.available }))}
          value={form.donor_site ? String(form.donor_site) : null}
          onChange={(v) => set("donor_site", Number(v))}
          searchable
          required
        />
        {donor && (
          <Text size="xs" c={donor.available ? "dimmed" : "red"}>
            {donor.available
              ? `Server ${donor.server ?? "—"} · ${donor.topic || "no topic"} · ${donor.locale} · Look ${donor.look.slice(0, 8)} · ${donor.status}`
              : donor.problems.join("; ")}
          </Text>
        )}
        <div>
          <Text size="sm" fw={500} mb={4}>
            Where
          </Text>
          <SegmentedControl
            data={(["homepage", "existing_page", "new_page"] as LpType[]).map((t) => ({ value: t, label: TYPE_LABELS[t] }))}
            value={type}
            onChange={(v) => set("placement_type", v as LpType)}
          />
        </div>
        {type === "homepage" && <Text size="sm" c="dimmed">A short passage (2–4 sentences) where it fits the home page's text. Nothing else on the page changes.</Text>}
        {type === "existing_page" && (
          <>
            <Group align="end" wrap="nowrap">
              <TextInput
                style={{ flex: 1 }}
                label="Page URL"
                description={donor ? `A page of ${donor.domain}` : "A page of the donor"}
                placeholder={donor ? `https://${donor.domain}/some/page/` : "/some/page/"}
                value={form.source_page_url}
                onChange={(e) => set("source_page_url", e.currentTarget.value)}
                onBlur={() => form.donor_site && form.source_page_url?.trim() && checkPage.mutate()}
                required
              />
              <Button variant="light" leftSection={<IconSearch size={14} />} onClick={() => checkPage.mutate()} loading={checkPage.isPending} disabled={!form.donor_site || !form.source_page_url?.trim()}>
                Check
              </Button>
            </Group>
            {check && <PageCheck check={check} onNewPage={asNewPage} />}
          </>
        )}
        {type === "new_page" && (
          <>
            <TextInput label="Topic of the new page" value={form.new_page_topic} onChange={(e) => set("new_page_topic", e.currentTarget.value)} required />
            <TextInput
              label="Address"
              description="Optional: /path/ for the page; empty = from its title. It must not be a page already."
              placeholder="/tea-guide/"
              value={form.new_page_path}
              onChange={(e) => set("new_page_path", e.currentTarget.value)}
            />
            <Select
              label="Menu"
              description="The site's own footer or header menu; the header only when agreed"
              data={meta.data?.navs ?? []}
              value={form.nav_placement ?? null}
              placeholder="The default (Settings)"
              onChange={(v) => set("nav_placement", (v ?? undefined) as LpNav)}
              clearable
            />
            {form.nav_placement === "header" && <Checkbox label="The header link is agreed for this site" checked={headerAgreed} onChange={(e) => setHeaderAgreed(e.currentTarget.checked)} />}
          </>
        )}
        <Group grow align="start">
          <Select
            label="Kind of link"
            description={paid ? 'Labelled for readers, rel="sponsored"' : "An editors' choice: no label, no rel"}
            data={meta.data?.link_kinds ?? []}
            value={form.link_kind}
            allowDeselect={false}
            onChange={(v) => set("link_kind", (v ?? "sponsored") as LpLinkKind)}
          />
          {paid && <Select label="Label" description="Shown to readers next to the link" data={meta.data?.disclosures ?? []} value={form.disclosure_type} allowDeselect={false} onChange={(v) => set("disclosure_type", v ?? "sponsored")} />}
        </Group>
        {duplicates.length > 0 && (
          <Alert color="orange" variant="light" title="This looks like a duplicate">
            <List size="sm">
              {duplicates.map((d) => (
                <List.Item key={d}>{d}</List.Item>
              ))}
            </List>
            <Checkbox mt="xs" label="Place it anyway (recorded with your name)" checked={confirmDuplicate} onChange={(e) => setConfirmDuplicate(e.currentTarget.checked)} />
          </Alert>
        )}
        {save.isError && !duplicates.length && (
          <Alert color="red" variant="light">
            {save.error.message}
          </Alert>
        )}
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} loading={save.isPending} disabled={missing}>
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
