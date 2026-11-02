import { notifications } from "@mantine/notifications";

export function notifyError(error: unknown) {
  notifications.show({ color: "red", title: "Error", message: error instanceof Error ? error.message : String(error) });
}

export function notifyOk(message: string) {
  notifications.show({ color: "teal", message });
}

/** What a bulk action did: how many, and why the others were not (the first few reasons). */
export function notifyBulk(what: string, done: number, skipped: { id: number | string; reason: string }[]) {
  if (done || !skipped.length) notifyOk(done ? `${what}: ${done}` : "Nothing to change");
  if (!skipped.length) return;
  const reasons = skipped.slice(0, 5).map((s) => `${typeof s.id === "number" ? "#" : ""}${s.id}: ${s.reason}`);
  if (skipped.length > 5) reasons.push(`and ${skipped.length - 5} more`);
  notifications.show({ color: "orange", title: `${skipped.length} skipped`, message: reasons.join("\n"), style: { whiteSpace: "pre-line" }, autoClose: 10_000 });
}
