/** The canvas: the site's page as its builder renders it (editor mode: each block in a wrapper with its id), in a
 * frame that runs none of the page's scripts (sandbox without allow-scripts) while the editor reaches into it (same
 * origin). A frame that runs nothing gets no events either: a transparent layer over it takes the pointer, finds the
 * block under it (elementFromPoint, the zoom undone) and passes the wheel on. Changes are patched in place, block by
 * block, with their live CSS: the page is not reloaded for each one. A right click opens the block's menu (onMenu);
 * a double click on a block of text edits its words in place, in a field laid over it (Enter or leaving it keeps
 * them, Escape does not). A block dragged on it goes before or after the block it is dropped on (above or below it;
 * beside it in a section of columns or a row), or into a section dropped in its middle; a section only among the
 * page's sections. Space held (or the middle button) and a drag pans the page. */
import { Center, Loader, Text, Textarea } from "@mantine/core";
import { useCallback, useEffect, useRef, useState } from "react";

export type Where = "before" | "after" | "into";
type Drop = { target: string; where: Where; across: boolean; top: number; left: number; width: number; height: number };
const DRAG_PX = 5; // a press that moves less is a click
const EDGE_PX = 40; // a drag this near the top or bottom scrolls the page

const EDITOR_CSS = `
[data-ve]{cursor:default;transition:outline-color .1s}
[data-ve][data-ve-hover]{outline:1px dashed #7c5cff;outline-offset:2px}
[data-ve][data-ve-selected]{outline:2px solid #7c5cff!important;outline-offset:2px}
a{pointer-events:auto}
`;

export default function Canvas({ src, width, zoom, order, rendered, css, selected, onSelect, state = "normal", onMenu, textOf, onText, onMove }: {
  src: string | null;
  width: number;
  zoom: number;
  /** the block ids in the page's order */
  order: string[];
  rendered: Record<string, string>;
  css: string;
  selected: string | null;
  onSelect: (id: string | null) => void;
  /** the selected block shown in its hover state (its rules: [data-ve-state="hover"], apps/builder/blockstyle.py) */
  state?: "normal" | "hover";
  /** the block's menu at a point of the window */
  onMenu?: (id: string, x: number, y: number) => void;
  /** a block's words to edit in place (null: not a block of text, or not editable here) */
  textOf?: (id: string) => string | null;
  onText?: (id: string, text: string) => void;
  /** a block dragged on the canvas and dropped */
  onMove?: (id: string, target: string, where: Where) => void;
}) {
  const [inline, setInline] = useState<{ id: string; text: string; top: number; left: number; width: number; height: number } | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const anchor = useRef<{ parent: Element; before: Node | null } | null>(null);
  const shown = useRef<Record<string, string>>({}); // the HTML each block was last given (the frame's is reformatted)
  const [ready, setReady] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const press = useRef<{ el: Element; x: number; y: number; dragging: boolean } | null>(null);
  const pan = useRef<{ x: number; y: number } | null>(null);
  const clicked = useRef(true); // false: the press was a drag or a pan, not a click
  const [drop, setDrop] = useState<Drop | null>(null);
  const [space, setSpace] = useState(false);
  const [grabbing, setGrabbing] = useState(false);

  const doc = () => frame.current?.contentDocument ?? null;

  const onLoad = useCallback(() => {
    const d = doc();
    if (!d) return;
    const blocks = d.querySelectorAll("[data-ve]");
    if (blocks.length) {
      const last = blocks[blocks.length - 1];
      anchor.current = { parent: blocks[0].parentElement!, before: last.nextSibling };
    }
    for (const [id, text] of [["ve-editor", EDITOR_CSS], ["ve-live", ""]]) {
      const tag = d.createElement("style");
      tag.id = id;
      tag.textContent = text;
      d.head.appendChild(tag);
    }
    setReady(true);
  }, []);

  // the blocks as rendered, in order: changed ones replaced, new ones created, removed ones taken out
  useEffect(() => {
    const d = doc();
    const at = anchor.current;
    if (!ready || !d || !at) return;
    const tpl = d.createElement("template");
    const existing = new Map(Array.from(at.parent.querySelectorAll(":scope > [data-ve]")).map((el) => [el.getAttribute("data-ve")!, el]));
    for (const id of order) {
      const html = rendered[id];
      let el = existing.get(id) ?? null;
      if (html !== undefined && (!el || shown.current[id] !== html)) {
        tpl.innerHTML = html;
        const fresh = tpl.content.firstElementChild;
        if (fresh) {
          if (el) el.replaceWith(fresh);
          el = fresh;
          shown.current[id] = html;
        }
      }
      if (el) at.parent.insertBefore(el, at.before);
      existing.delete(id);
    }
    existing.forEach((el) => el.remove());
  }, [ready, order, rendered]);

  useEffect(() => {
    const live = doc()?.getElementById("ve-live");
    if (ready && live) live.textContent = css;
  }, [ready, css]);

  useEffect(() => {
    const d = doc();
    if (!ready || !d) return;
    d.querySelectorAll("[data-ve-selected]").forEach((el) => el.removeAttribute("data-ve-selected"));
    d.querySelectorAll("[data-ve-state]").forEach((el) => el.removeAttribute("data-ve-state"));
    if (selected) {
      const el = d.querySelector(`[data-ve="${CSS.escape(selected)}"]`);
      el?.setAttribute("data-ve-selected", "");
      if (state === "hover") el?.setAttribute("data-ve-state", "hover");
      el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  }, [ready, selected, order, rendered, state]);

  useEffect(() => {
    setReady(false);
    shown.current = {};
  }, [src]);

  // the block under the pointer: the layer's point in the frame's own pixels
  const blockAt = (e: { clientX: number; clientY: number }, layer: HTMLElement): Element | null => {
    const d = doc();
    if (!d) return null;
    const r = layer.getBoundingClientRect();
    return d.elementFromPoint((e.clientX - r.left) / zoom, (e.clientY - r.top) / zoom)?.closest("[data-ve]") ?? null;
  };
  // where the dragged block would go: the block under the pointer (for a section, the page's section it is in)
  const dropAt = (e: { clientX: number; clientY: number }, layer: HTMLElement): Drop | null => {
    const from = press.current?.el;
    let hit = blockAt(e, layer);
    if (!from || !hit || from.contains(hit)) return null;
    const section = (el: Element) => el.getAttribute("data-ve-type") === "section";
    if (section(from)) while (hit.parentElement?.closest("[data-ve]")) hit = hit.parentElement.closest("[data-ve]")!;
    if (from.contains(hit)) return null;
    const r = hit.getBoundingClientRect();
    const host = hit.parentElement;
    const cs = host ? doc()?.defaultView?.getComputedStyle(host) : null;
    const across = !!cs && ((cs.display.includes("flex") && !cs.flexDirection.startsWith("column")) || (cs.display.includes("grid") && cs.gridTemplateColumns.trim().split(/\s+/).length > 1));
    const l = layer.getBoundingClientRect();
    const t = across ? ((e.clientX - l.left) / zoom - r.left) / r.width : ((e.clientY - l.top) / zoom - r.top) / r.height;
    const where: Where = section(hit) && !section(from) && t > 0.25 && t < 0.75 ? "into" : t < 0.5 ? "before" : "after";
    return { target: hit.getAttribute("data-ve")!, where, across, top: r.top * zoom, left: r.left * zoom, width: r.width * zoom, height: r.height * zoom };
  };
  const endDrag = () => {
    press.current = null;
    pan.current = null;
    setDrop(null);
    setGrabbing(false);
  };
  // Space held pans (not while typing in a field)
  useEffect(() => {
    const typing = (e: KeyboardEvent) => e.target instanceof HTMLElement && (e.target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName));
    const down = (e: KeyboardEvent) => e.key === " " && !typing(e) && (e.preventDefault(), setSpace(true));
    const up = (e: KeyboardEvent) => e.key === " " && setSpace(false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => (window.removeEventListener("keydown", down), window.removeEventListener("keyup", up));
  }, []);

  const editInPlace = (e: { clientX: number; clientY: number }, layer: HTMLElement) => {
    const hit = blockAt(e, layer);
    const id = hit?.getAttribute("data-ve");
    const text = id ? textOf?.(id) : null;
    if (!hit || !id || text == null) return;
    const r = (hit.firstElementChild ?? hit).getBoundingClientRect();
    setInline({ id, text, top: r.top * zoom, left: r.left * zoom, width: Math.max(r.width * zoom, 160), height: r.height * zoom });
  };
  const keep = () => {
    if (inline) onText?.(inline.id, inline.text);
    setInline(null);
  };
  const hover = (el: Element | null) => {
    doc()?.querySelectorAll("[data-ve-hover]").forEach((x) => x !== el && x.removeAttribute("data-ve-hover"));
    el?.setAttribute("data-ve-hover", "");
  };

  if (!src)
    return (
      <Center h="100%">
        <Text c="dimmed" size="sm">
          This page is not in the site&apos;s next release (a QA blocker): it cannot be shown on the canvas.
        </Text>
      </Center>
    );
  return (
    <div ref={scroller} style={{ height: "100%", overflow: "auto", background: "var(--mantine-color-gray-light)", padding: 16 }}>
      <div style={{ width: width * zoom, margin: "0 auto", position: "relative" }}>
        {!ready && (
          <Center pos="absolute" inset={0}>
            <Loader size="sm" />
          </Center>
        )}
        <div
          data-testid="canvas-layer"
          style={{ position: "absolute", top: 0, left: 0, width: width * zoom, height: "calc(100vh - 150px)", zIndex: 1, cursor: grabbing ? "grabbing" : space ? "grab" : drop ? "move" : "default" }}
          onMouseDown={(e) => {
            clicked.current = true;
            if (e.button === 1 || (e.button === 0 && space)) {
              e.preventDefault();
              pan.current = { x: e.clientX, y: e.clientY };
              setGrabbing(true);
              return;
            }
            const hit = e.button === 0 && onMove && !inline ? blockAt(e, e.currentTarget) : null;
            if (hit) press.current = { el: hit, x: e.clientX, y: e.clientY, dragging: false };
          }}
          onMouseMove={(e) => {
            const layer = e.currentTarget;
            if (pan.current) {
              const dx = e.clientX - pan.current.x;
              const dy = e.clientY - pan.current.y;
              pan.current = { x: e.clientX, y: e.clientY };
              scroller.current?.scrollBy(-dx, 0);
              doc()?.scrollingElement?.scrollBy(0, -dy / zoom);
              clicked.current = false;
              return;
            }
            const p = press.current;
            if (p && !p.dragging && Math.hypot(e.clientX - p.x, e.clientY - p.y) > DRAG_PX) {
              p.dragging = true;
              clicked.current = false;
              hover(null);
            }
            if (!p?.dragging) return hover(blockAt(e, layer));
            const r = layer.getBoundingClientRect();
            const edge = e.clientY - r.top < EDGE_PX ? -1 : r.bottom - e.clientY < EDGE_PX ? 1 : 0;
            if (edge) doc()?.scrollingElement?.scrollBy(0, edge * 24);
            setDrop(dropAt(e, layer));
          }}
          onMouseUp={() => {
            const p = press.current;
            if (p?.dragging && drop) onMove?.(p.el.getAttribute("data-ve")!, drop.target, drop.where);
            endDrag();
          }}
          onMouseLeave={() => (hover(null), endDrag())}
          onClick={(e) => {
            if (!clicked.current) return;
            const hit = blockAt(e, e.currentTarget);
            onSelect(hit ? hit.getAttribute("data-ve") : null);
          }}
          onWheel={(e) => (inline && keep(), doc()?.scrollingElement?.scrollBy(e.deltaX, e.deltaY), press.current?.dragging && setDrop(dropAt(e, e.currentTarget)))}
          onDoubleClick={(e) => editInPlace(e, e.currentTarget)}
          onContextMenu={(e) => {
            const hit = blockAt(e, e.currentTarget);
            if (!hit || !onMenu) return;
            e.preventDefault();
            const id = hit.getAttribute("data-ve")!;
            onSelect(id);
            onMenu(id, e.clientX, e.clientY);
          }}
        />
        {drop && (
          <div
            data-testid="canvas-drop"
            data-where={drop.where}
            style={{
              position: "absolute",
              zIndex: 2,
              pointerEvents: "none",
              borderRadius: 2,
              ...(drop.where === "into"
                ? { top: drop.top, left: drop.left, width: drop.width, height: drop.height, border: "2px dashed #7c5cff", background: "rgba(124, 92, 255, .08)" }
                : drop.across
                  ? { top: drop.top, left: drop.where === "before" ? drop.left - 2 : drop.left + drop.width - 1, width: 3, height: drop.height, background: "#7c5cff" }
                  : { top: drop.where === "before" ? drop.top - 2 : drop.top + drop.height - 1, left: drop.left, width: drop.width, height: 3, background: "#7c5cff" }),
            }}
          />
        )}
        {inline && (
          <Textarea
            data-testid="inline-text"
            aria-label="Text in place"
            autoFocus
            autosize
            minRows={1}
            value={inline.text}
            onChange={(e) => setInline({ ...inline, text: e.currentTarget.value })}
            onBlur={keep}
            onKeyDown={(e) => {
              if (e.key === "Escape") setInline(null);
              else if (e.key === "Enter" && !e.shiftKey) (e.preventDefault(), keep());
            }}
            style={{ position: "absolute", zIndex: 2, top: inline.top, left: inline.left, width: inline.width }}
            styles={{ input: { minHeight: inline.height, fontSize: 14, boxShadow: "0 0 0 2px #7c5cff" } }}
          />
        )}
        <iframe
          ref={frame}
          title="Canvas"
          src={src}
          onLoad={onLoad}
          sandbox="allow-same-origin"
          style={{
            width,
            height: `calc((100vh - 150px) / ${zoom})`,
            border: "1px solid var(--mantine-color-default-border)",
            background: "#fff",
            transform: `scale(${zoom})`,
            transformOrigin: "0 0",
            display: "block",
          }}
        />
      </div>
    </div>
  );
}
