/** Anchor plans: a named list of placements an operator prepares together. Entries change until they run;
 * Run prepares every one not prepared yet, a few at a time (Settings). */
import { Badge, Button, Card, Group, Modal, Stack, Text, Textarea, TextInput } from "@mantine/core";
import { IconArrowLeft, IconFileImport, IconPlayerPlay, IconPlus, IconTrash } from "@tabler/icons-react";
import { useMutation } from "@tanstack/react-query";
import { useState } from "react";

import { api, post, type AnchorPlan, type LpStatus, type Placement } from "../../api";
import { QueryState, fmtDate } from "../../components/common";
import { notifyOk } from "../../components/notify";
import { ImportCsv } from "./ImportCsv";
import { PlacementForm } from "./PlacementForm";
import { PlacementsTable, usePlacements } from "./Placements";
import { LpStatusBadge, STATUS_COLORS, useInvalidate, usePlans } from "./shared";

function NewPlan({ onClose, onCreated }: { onClose: () => void; onCreated: (id: number) => void }) {
  const invalidate = useInvalidate();
  const [name, setName] = useState("");
  const [notes, setNotes] = useState("");
  const create = useMutation({
    mutationFn: () => post<AnchorPlan>("/link-placement/plans/", { name, notes }),
    onSuccess: (plan) => (invalidate(), onCreated(plan.id)),
  });
  return (
    <Modal opened onClose={onClose} title="New anchor plan">
      <Stack>
        <TextInput label="Name" value={name} onChange={(e) => setName(e.currentTarget.value)} required data-autofocus />
        <Textarea label="Notes" autosize minRows={2} value={notes} onChange={(e) => setNotes(e.currentTarget.value)} />
        <Group justify="end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => create.mutate()} loading={create.isPending} disabled={!name.trim()}>
            Create
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function Counts({ counts }: { counts: AnchorPlan["counts"] }) {
  const entries = Object.entries(counts) as [LpStatus, number][];
  if (!entries.length) return <Text size="sm" c="dimmed">empty</Text>;
  return (
    <Group gap={4}>
      {entries.map(([s, n]) => (
        <Badge key={s} variant="light" color={STATUS_COLORS[s]} radius="sm">
          {n} {s.replace(/_/g, " ")}
        </Badge>
      ))}
    </Group>
  );
}

function PlanView({ plan, onBack, onOpen }: { plan: AnchorPlan; onBack: () => void; onOpen: (id: number) => void }) {
  const invalidate = useInvalidate();
  const [form, setForm] = useState<{ placement?: Placement } | null>(null);
  const [importing, setImporting] = useState(false);
  const run = useMutation({
    mutationFn: () => post<{ started: number }>(`/link-placement/plans/${plan.id}/run/`),
    onSuccess: (r) => (notifyOk(r.started ? `${r.started} placement(s) queued` : "Nothing to prepare: every entry has run"), invalidate()),
  });
  const remove = useMutation({
    mutationFn: () => api(`/link-placement/plans/${plan.id}/`, { method: "DELETE" }),
    onSuccess: () => (notifyOk("Plan deleted"), invalidate(), onBack()),
  });
  const live = (usePlacements(plan.id).data ?? []).filter((p) => p.in_site);
  const waiting = (plan.counts.draft ?? 0) + (plan.counts.failed ?? 0);
  const question = `Delete the plan ${plan.name} and its placements?${live.length ? ` ${live.length} of them are live: their links come out of ${[...new Set(live.map((p) => p.donor_domain))].join(", ")}, rebuilt and redeployed without them.` : ""}`;
  return (
    <Stack>
      <Group justify="space-between">
        <Group>
          <Button variant="subtle" leftSection={<IconArrowLeft size={16} />} onClick={onBack}>
            Plans
          </Button>
          <div>
            <Text fw={600}>{plan.name}</Text>
            {plan.notes && (
              <Text size="sm" c="dimmed">
                {plan.notes}
              </Text>
            )}
          </div>
        </Group>
        <Group>
          <Button variant="light" leftSection={<IconPlus size={16} />} onClick={() => setForm({})}>
            Add placement
          </Button>
          <Button variant="light" leftSection={<IconFileImport size={16} />} onClick={() => setImporting(true)}>
            Import CSV
          </Button>
          <Button leftSection={<IconPlayerPlay size={16} />} onClick={() => run.mutate()} loading={run.isPending} disabled={!waiting}>
            Run {waiting ? `(${waiting})` : ""}
          </Button>
          <Button variant="subtle" color="red" leftSection={<IconTrash size={16} />} onClick={() => confirm(question) && remove.mutate()}>
            Delete
          </Button>
        </Group>
      </Group>
      {importing && <ImportCsv plan={plan.id} onClose={() => setImporting(false)} />}
      {form && <PlacementForm plan={plan.id} placement={form.placement} onClose={() => setForm(null)} />}
      <PlacementsTable plan={plan.id} onOpen={onOpen} onEdit={(p) => setForm({ placement: p })} exportName={`plan-${plan.id}`} />
    </Stack>
  );
}

export default function PlansTab({ onOpen }: { onOpen: (id: number) => void }) {
  const plans = usePlans();
  const [open, setOpen] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  if (!plans.data) return <QueryState query={plans} what="the plans" />;
  const current = plans.data.find((p) => p.id === open);
  if (current) return <PlanView plan={current} onBack={() => setOpen(null)} onOpen={onOpen} />;
  return (
    <Stack>
      <Group justify="space-between">
        <Text size="sm" c="dimmed" maw={760}>
          A plan lists placements: an acceptor, an anchor and a donor each. Run prepares them; each one is then reviewed, approved and deployed on its own.
        </Text>
        <Button leftSection={<IconPlus size={16} />} onClick={() => setCreating(true)}>
          New plan
        </Button>
      </Group>
      {creating && <NewPlan onClose={() => setCreating(false)} onCreated={(id) => (setCreating(false), setOpen(id))} />}
      {plans.data.length === 0 && (
        <Text size="sm" c="dimmed">
          No plans yet.
        </Text>
      )}
      {plans.data.map((p) => (
        <Card key={p.id} withBorder padding="sm" style={{ cursor: "pointer" }} onClick={() => setOpen(p.id)}>
          <Group justify="space-between">
            <div>
              <Group gap="xs">
                <Text fw={600}>{p.name}</Text>
                <LpStatusBadge status={p.status === "done" ? "published" : p.status === "running" ? "analyzing" : "draft"} label={p.status} />
              </Group>
              <Text size="xs" c="dimmed">
                {p.created_by_name} · {fmtDate(p.created_at)}
              </Text>
            </div>
            <Counts counts={p.counts} />
          </Group>
        </Card>
      ))}
    </Stack>
  );
}
