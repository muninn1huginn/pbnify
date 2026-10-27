/** The canvas: the site's page as its builder renders it (editor mode: each block in a wrapper with its id), in a
 * frame that runs none of the page's scripts (sandbox without allow-scripts) while the editor reaches into it (same
 * origin). A frame that runs nothing gets no events either: a transparent layer over it takes the pointer, finds the
 * block under it (elementFromPoint, the zoom undone) and passes the wheel on. Changes are patched in place, block by
 * block, with their live CSS: the page is not reloaded for each one. A right click opens the block's menu (onMenu);
 * a double click on a block of text edits its words in place, in a field laid over it (Enter or leaving it keeps
 * them, Escape does not). */
import { Center, Loader, Text, Textarea } from "@mantine/core";
import { useCallback, useEffect, useRef, useState } from "react";

const EDITOR_CSS = `
[data-ve]{cursor:default;transition:outline-color .1s}
[data-ve][data-ve-hover]{outline:1px dashed #7c5cff;outline-offset:2px}
[data-ve][data-ve-selected]{outline:2px solid #7c5cff!important;outline-offset:2px}
a{pointer-events:auto}
`;

export default function Canvas({ src, width, zoom, order, rendered, css, selected, onSelect, state = "normal", onMenu, textOf, onText }: {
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
}) {
  const [inline, setInline] = useState<{ id: string; text: string; top: number; left: number; width: number; height: number } | null>(null);
  const frame = useRef<HTMLIFrameElement>(null);
  const anchor = useRef<{ parent: Element; before: Node | null } | null>(null);
  const shown = useRef<Record<string, string>>({}); // the HTML each block was last given (the frame's is reformatted)
  const [ready, setReady] = useState(false);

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
    <div style={{ height: "100%", overflow: "auto", background: "var(--mantine-color-gray-light)", padding: 16 }}>
      <div style={{ width: width * zoom, margin: "0 auto", position: "relative" }}>
        {!ready && (
          <Center pos="absolute" inset={0}>
            <Loader size="sm" />
          </Center>
        )}
        <div
          data-testid="canvas-layer"
          style={{ position: "absolute", top: 0, left: 0, width: width * zoom, height: "calc(100vh - 150px)", zIndex: 1, cursor: "default" }}
          onMouseMove={(e) => hover(blockAt(e, e.currentTarget))}
          onMouseLeave={() => hover(null)}
          onClick={(e) => {
            const hit = blockAt(e, e.currentTarget);
            onSelect(hit ? hit.getAttribute("data-ve") : null);
          }}
          onWheel={(e) => (inline && keep(), doc()?.scrollingElement?.scrollBy(e.deltaX, e.deltaY))}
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
