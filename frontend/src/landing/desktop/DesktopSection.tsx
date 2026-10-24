/**
 * A Windows 98 desktop: icons that open windows; windows dragged by their title bar (a mouse or a pen; the arrow
 * keys on a focused title bar), minimized to the desktop's taskbar, closed, raised by a click, and the whole
 * desktop reset. They start apart, laid out by their real sizes (Auto Arrange lays them out again; it keeps doing so
 * on a resize until a window is moved by hand). On a phone the windows stand one under another and do not drag (it
 * would fight the scroll).
 */
import { useEffect, useLayoutEffect, useReducer, useRef, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";

import { useFx } from "../fx";
import { Win98Window } from "../win98";
import { AboutWindow, DownloadWindow, ModulesWindow, SystemWindow, TerminalWindow } from "./windows";

type Id = "system" | "modules" | "about" | "terminal" | "download";
type Win = { x: number; y: number; z: number; state: "open" | "min" | "closed" };
type Pos = Partial<Record<Id, { x: number; y: number }>>;
/** x, y in px of the desktop. auto: laid out by arrange() (again on a resize), until a window is moved by hand; rev: a new layout is due. */
type State = { wins: Record<Id, Win>; top: number; auto: boolean; rev: number; height: number };
type Action =
  | { t: "focus" | "min" | "close" | "open"; id: Id }
  | { t: "move"; id: Id; x: number; y: number }
  | { t: "place"; pos: Pos; height: number }
  | { t: "arrange" }
  | { t: "reset" };

const DEFS: { id: Id; title: string; icon: string; w: number; body: () => ReactNode }[] = [
  { id: "system", title: "SYSTEM.EXE", icon: "🖥", w: 300, body: () => <SystemWindow /> },
  { id: "modules", title: "MODULES.EXE", icon: "💾", w: 360, body: () => <ModulesWindow /> },
  { id: "about", title: "ABOUT.TXT", icon: "📄", w: 400, body: () => <AboutWindow /> },
  { id: "terminal", title: "TERMINAL.EXE", icon: "⌨", w: 330, body: () => <TerminalWindow /> },
  { id: "download", title: "FACTS.EXE", icon: "💡", w: 300, body: () => <DownloadWindow /> },
];

// the order windows are laid out in, row by row from the top left: ABOUT.TXT, the one to read, first
const ORDER: Id[] = ["about", "system", "download", "modules", "terminal"];
// which window starts in front (the last)
const STACK: Id[] = ["system", "modules", "terminal", "download", "about"];
const GAP = 14;
const MIN_HEIGHT = 680;

function initial(rev = 0): State {
  const wins = {} as Record<Id, Win>;
  DEFS.forEach((d) => (wins[d.id] = { x: 0, y: 0, z: STACK.indexOf(d.id) + 1, state: "open" })); // placed before the first paint
  return { wins, top: DEFS.length, auto: true, rev, height: MIN_HEIGHT };
}

type Rect = { x: number; y: number; w: number; h: number };

/**
 * Where the open windows go so that none covers another: each takes the highest, then leftmost, free spot clear of
 * the icons (next to or under the ones already placed); the desktop grows when they do not fit its height.
 */
function arrange(desk: HTMLElement, wins: Record<Id, Win>): { pos: Pos; height: number } {
  const width = desk.clientWidth;
  const icons = desk.querySelector<HTMLElement>(".rl-icons")!;
  const left = icons.offsetLeft + icons.offsetWidth + GAP; // beside the icons
  const below = icons.offsetTop + icons.offsetHeight + GAP; // under them, the whole width
  const bar = desk.querySelector<HTMLElement>(".rl-desk-bar")!.offsetHeight;
  const placed: Rect[] = [];
  const pos: Pos = {};
  for (const id of ORDER) {
    const el = desk.querySelector<HTMLElement>(`[data-win="${id}"]`);
    if (wins[id].state !== "open" || !el) continue;
    const [w, h] = [el.offsetWidth, el.offsetHeight];
    const right = width - GAP - w;
    const spots = [{ x: left, y: GAP }, { x: right, y: GAP }, { x: GAP, y: below }, ...placed.flatMap((r) => [{ x: r.x + r.w + GAP, y: r.y }, { x: r.x, y: r.y + r.h + GAP }, { x: GAP, y: r.y + r.h + GAP }, { x: right, y: r.y + r.h + GAP }])];
    const free = (p: { x: number; y: number }) => p.x >= (p.y >= below ? GAP : left) && p.x <= right && !placed.some((r) => p.x < r.x + r.w + GAP && p.x + w + GAP > r.x && p.y < r.y + r.h + GAP && p.y + h + GAP > r.y);
    const spot = spots.filter(free).sort((a, b) => a.y - b.y || a.x - b.x)[0] ?? {
      x: Math.max(0, Math.min(left, right)), // wider than the room right of the icons: as far left as it fits, under the rest
      y: Math.max(GAP, ...placed.map((r) => r.y + r.h + GAP)),
    };
    placed.push({ ...spot, w, h });
    pos[id] = spot;
  }
  return { pos, height: Math.max(MIN_HEIGHT, ...placed.map((r) => r.y + r.h + GAP + bar)) };
}

function reducer(s: State, a: Action): State {
  if (a.t === "reset") return initial(s.rev + 1);
  if (a.t === "arrange") return { ...s, auto: true, rev: s.rev + 1 };
  if (a.t === "place") {
    const ids = Object.keys(a.pos) as Id[];
    if (a.height === s.height && ids.every((id) => s.wins[id].x === a.pos[id]!.x && s.wins[id].y === a.pos[id]!.y)) return s; // a resize that changes nothing
    const wins = { ...s.wins };
    ids.forEach((id) => (wins[id] = { ...wins[id], ...a.pos[id] }));
    return { ...s, wins, height: a.height };
  }
  const w = s.wins[a.id];
  const set = (patch: Partial<Win>, raise = false): State => ({ ...s, top: raise ? s.top + 1 : s.top, wins: { ...s.wins, [a.id]: { ...w, ...patch, ...(raise ? { z: s.top + 1 } : {}) } } });
  switch (a.t) {
    case "focus":
      return w.z === s.top ? s : set({}, true);
    case "move":
      return { ...set({ x: a.x, y: a.y }), auto: false };
    case "min":
      return set({ state: "min" });
    case "close":
      return set({ state: "closed" });
    case "open":
      return set({ state: "open" }, true);
  }
}

export default function DesktopSection() {
  const fx = useFx();
  const [s, dispatch] = useReducer(reducer, undefined, initial);
  const desk = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: Id; dx: number; dy: number; frame: number } | null>(null);
  const flow = fx.lite; // windows in a column, no dragging
  const state = useRef(s);
  state.current = s;

  /** a spot for a window inside the desktop, its title bar above the desktop's taskbar */
  const clamp = (id: Id, x: number, y: number) => {
    const d = desk.current!;
    const el = d.querySelector<HTMLElement>(`[data-win="${id}"]`)!;
    const bar = d.querySelector<HTMLElement>(".rl-desk-bar")!.offsetHeight;
    return { x: Math.round(Math.min(Math.max(0, x), d.clientWidth - el.offsetWidth)), y: Math.round(Math.min(Math.max(0, y), d.clientHeight - bar - 34)) };
  };
  // the open windows laid out by their sizes, or (once one was moved by hand) only kept inside the desktop
  const fit = () => {
    const d = desk.current;
    if (!d || flow) return;
    const { wins, auto, height } = state.current;
    if (auto) return dispatch({ t: "place", ...arrange(d, wins) });
    const pos: Pos = {};
    DEFS.forEach(({ id }) => wins[id].state === "open" && (pos[id] = clamp(id, wins[id].x, wins[id].y)));
    dispatch({ t: "place", pos, height });
  };
  const opened = DEFS.map((d) => +(s.wins[d.id].state === "open")).join("");
  useLayoutEffect(fit, [s.rev, s.auto && opened, flow]); // before the paint: the windows never show in a pile
  useEffect(() => {
    const d = desk.current;
    if (!d || flow || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => fit()); // a narrower window, a font that loaded late
    ro.observe(d);
    d.querySelectorAll(".rl-desk-win").forEach((el) => ro.observe(el));
    return () => ro.disconnect();
  }, [opened, flow]); // fit reads the state through a ref

  const down = (id: Id) => (e: PointerEvent<HTMLDivElement>) => {
    dispatch({ t: "focus", id });
    if (flow || e.button !== 0 || (e.target as HTMLElement).closest("button")) return;
    const el = (e.currentTarget.parentElement as HTMLElement).getBoundingClientRect();
    drag.current = { id, dx: e.clientX - el.left, dy: e.clientY - el.top, frame: 0 };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current;
    if (!d) return;
    const { clientX, clientY } = e;
    cancelAnimationFrame(d.frame);
    d.frame = requestAnimationFrame(() => {
      const r = desk.current!.getBoundingClientRect();
      dispatch({ t: "move", id: d.id, ...clamp(d.id, clientX - r.left - d.dx, clientY - r.top - d.dy) });
    });
  };
  const up = () => (drag.current = null);
  const keys = (id: Id) => (e: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowLeft: [-16, 0], ArrowRight: [16, 0], ArrowUp: [0, -16], ArrowDown: [0, 16] }[e.key];
    if (!step || flow) return;
    e.preventDefault();
    const w = s.wins[id];
    dispatch({ t: "move", id, ...clamp(id, w.x + step[0], w.y + step[1]) });
  };

  return (
    <section className="rl-section" id="desktop">
      <div ref={desk} className={`rl-desktop${flow ? " is-flow" : ""}`} style={flow ? undefined : { height: s.height }}>
        <ul className="rl-icons">
          {DEFS.map((d) => (
            <li key={d.id}>
              <button type="button" onClick={() => dispatch({ t: "open", id: d.id })} aria-label={`Open ${d.title}`}>
                <span className="rl-icon-glyph" aria-hidden>
                  {d.icon}
                </span>
                <span>{d.title}</span>
              </button>
            </li>
          ))}
        </ul>
        {DEFS.map((d) => {
          const w = s.wins[d.id];
          if (w.state !== "open") return null;
          return (
            <Win98Window
              key={d.id}
              data-win={d.id}
              title={d.title}
              icon={d.icon}
              active={w.z === s.top}
              className={`rl-desk-win${fx.motion ? " rl-pop" : ""}`}
              style={flow ? undefined : { left: w.x, top: w.y, zIndex: w.z, width: d.w }}
              onPointerDown={() => dispatch({ t: "focus", id: d.id })}
              onMinimize={() => dispatch({ t: "min", id: d.id })}
              onClose={() => dispatch({ t: "close", id: d.id })}
              titleBar={{
                onPointerDown: down(d.id),
                onPointerMove: move,
                onPointerUp: up,
                onPointerCancel: up,
                onKeyDown: keys(d.id),
                tabIndex: flow ? undefined : 0,
                "aria-label": flow ? undefined : `${d.title}: move with the arrow keys`,
              }}
            >
              {d.body()}
            </Win98Window>
          );
        })}
        <div className="rl-desk-bar">
          {DEFS.filter((d) => s.wins[d.id].state !== "closed").map((d) => {
            const w = s.wins[d.id];
            const front = w.state === "open" && w.z === s.top;
            return (
              <button
                key={d.id}
                type="button"
                className={`rl-desk-task${front ? " is-down" : ""}`}
                onClick={() => dispatch(w.state === "min" ? { t: "open", id: d.id } : front ? { t: "min", id: d.id } : { t: "focus", id: d.id })}
                aria-label={`${d.title}${w.state === "min" ? " (minimized)" : ""}`}
              >
                <span aria-hidden>{d.icon}</span> {d.title}
              </button>
            );
          })}
          {!flow && (
            <button type="button" className="rl-desk-task rl-desk-arrange" onClick={() => dispatch({ t: "arrange" })}>
              ▦ Auto Arrange
            </button>
          )}
          <button type="button" className="rl-desk-task" onClick={() => dispatch({ t: "reset" })}>
            ↺ Reset desktop
          </button>
        </div>
      </div>
    </section>
  );
}
