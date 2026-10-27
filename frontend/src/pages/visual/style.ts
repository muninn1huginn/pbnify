/** The responsive model (apps/builder/blockstyle.py): desktop first, a narrower breakpoint over the wider ones. */
import type { BlockStyle, Breakpoint, StyleKey } from "./api";

export const ORDER: Breakpoint[] = ["base", "tablet", "mobile_l", "mobile_p"];

/** What a breakpoint shows: {property: [value, the breakpoint it comes from]}. */
export function effective(style: BlockStyle | undefined, bp: Breakpoint): Record<string, [string | boolean, Breakpoint]> {
  const out: Record<string, [string | boolean, Breakpoint]> = {};
  for (const key of ORDER.slice(0, ORDER.indexOf(bp) + 1)) {
    for (const [name, value] of Object.entries(style?.[key] ?? {})) out[name] = [value, key];
  }
  return out;
}

/** The style with one property set (or cleared, value undefined) on one breakpoint; empty breakpoints dropped. */
export function withProp(style: BlockStyle | undefined, bp: StyleKey, name: string, value: string | boolean | undefined): BlockStyle | undefined {
  const next: BlockStyle = { ...(style ?? {}) };
  const props = { ...(next[bp] ?? {}) };
  if (value === undefined || value === "") delete props[name];
  else props[name] = value;
  if (Object.keys(props).length) next[bp] = props;
  else delete next[bp];
  return Object.keys(next).length ? next : undefined;
}

export function newId(taken: Set<string>): string {
  const abc = "abcdefghijklmnopqrstuvwxyz0123456789";
  for (;;) {
    const id = "b" + Array.from({ length: 8 }, () => abc[Math.floor(Math.random() * abc.length)]).join("");
    if (!taken.has(id)) return id;
  }
}
