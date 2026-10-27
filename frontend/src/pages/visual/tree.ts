/** The page's blocks as a tree of one level: a section holds blocks, a block holds nothing. Every change makes a new
 * tree and keeps every other block as it was (the same object, the same id): the editor's history and the canvas
 * compare by that. */
import type { Block } from "./api";
import { newId } from "./style";

export const isSection = (b: Block) => b.type === "section";

/** Where a block is: its parent section's id (null: the page) and its place there. */
export function locate(blocks: Block[], id: string): { parent: string | null; index: number } | null {
  const top = blocks.findIndex((b) => b.id === id);
  if (top >= 0) return { parent: null, index: top };
  for (const s of blocks) {
    const i = (s.children ?? []).findIndex((c) => c.id === id);
    if (i >= 0) return { parent: s.id, index: i };
  }
  return null;
}

export function find(blocks: Block[], id: string | null): Block | null {
  if (!id) return null;
  for (const b of blocks) {
    if (b.id === id) return b;
    const c = (b.children ?? []).find((x) => x.id === id);
    if (c) return c;
  }
  return null;
}

export function allIds(blocks: Block[]): Set<string> {
  return new Set(blocks.flatMap((b) => [b.id, ...(b.children ?? []).map((c) => c.id)]));
}

/** The list a block lives in, changed by `fn`; everything else untouched. */
function withList(blocks: Block[], parent: string | null, fn: (list: Block[]) => Block[]): Block[] {
  if (parent === null) return fn(blocks);
  return blocks.map((b) => (b.id === parent ? { ...b, children: fn(b.children ?? []) } : b));
}

export function update(blocks: Block[], next: Block): Block[] {
  const at = locate(blocks, next.id);
  if (!at) return blocks;
  return withList(blocks, at.parent, (list) => list.map((b) => (b.id === next.id ? next : b)));
}

export function remove(blocks: Block[], id: string): Block[] {
  const at = locate(blocks, id);
  if (!at) return blocks;
  return withList(blocks, at.parent, (list) => list.filter((b) => b.id !== id));
}

/** One step up (-1) or down (+1) among its siblings. */
export function shift(blocks: Block[], id: string, step: number): Block[] {
  const at = locate(blocks, id);
  if (!at) return blocks;
  return withList(blocks, at.parent, (list) => {
    const to = at.index + step;
    if (to < 0 || to >= list.length) return list;
    const next = [...list];
    const [b] = next.splice(at.index, 1);
    next.splice(to, 0, b);
    return next;
  });
}

/** `block` put into `parent` (null: the page) at `index`; a section never goes into a section. */
export function insert(blocks: Block[], parent: string | null, index: number, block: Block): Block[] {
  if (parent !== null && isSection(block)) return blocks;
  return withList(blocks, parent, (list) => [...list.slice(0, index), block, ...list.slice(index)]);
}

/** A block moved before `target` (in target's list), or into the section `target` when `into`. */
export function moveTo(blocks: Block[], id: string, target: string, into = false): Block[] {
  const block = find(blocks, id);
  if (!block || id === target) return blocks;
  const without = remove(blocks, id);
  if (into) {
    const s = find(without, target);
    if (!s || !isSection(s) || isSection(block)) return blocks;
    return insert(without, target, (s.children ?? []).length, block);
  }
  const at = locate(without, target);
  if (!at || (at.parent !== null && isSection(block))) return blocks;
  return insert(without, at.parent, at.index, block);
}

/** A block put before or after `target` (in target's list), or into the section `target`; where it already is: the
 * same tree. */
export function place(blocks: Block[], id: string, target: string, where: "before" | "after" | "into"): Block[] {
  if (where === "into") return moveTo(blocks, id, target, true);
  const block = find(blocks, id);
  const from = locate(blocks, id);
  if (!block || !from || id === target) return blocks;
  const without = remove(blocks, id);
  const at = locate(without, target);
  if (!at || (at.parent !== null && isSection(block))) return blocks;
  const index = at.index + (where === "after" ? 1 : 0);
  if (at.parent === from.parent && index === from.index) return blocks;
  return insert(without, at.parent, index, block);
}

/** A block out of its section, right after it. */
export function moveOut(blocks: Block[], id: string): Block[] {
  const at = locate(blocks, id);
  if (!at || at.parent === null) return blocks;
  const block = find(blocks, id)!;
  const without = remove(blocks, id);
  const parent = locate(without, at.parent)!;
  return insert(without, null, parent.index + 1, block);
}

/** A copy with new ids (its children's too), right after the block. */
export function duplicate(blocks: Block[], id: string): { blocks: Block[]; copy: Block | null } {
  const at = locate(blocks, id);
  const block = find(blocks, id);
  if (!at || !block) return { blocks, copy: null };
  const taken = allIds(blocks);
  const fresh = () => {
    const x = newId(taken);
    taken.add(x);
    return x;
  };
  const copy: Block = { ...structuredClone(block), id: fresh() };
  if (copy.children) copy.children = copy.children.map((c) => ({ ...c, id: fresh() }));
  return { blocks: insert(blocks, at.parent, at.index + 1, copy), copy };
}
