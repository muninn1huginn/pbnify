/**
 * A Windows 98 desktop: icons that open windows; windows dragged by their title bar (a mouse or a pen; the arrow
 * keys on a focused title bar), minimized to the desktop's taskbar, closed, raised by a click, and the whole
 * desktop reset. On a phone the windows stand one under another and do not drag (it would fight the scroll).
 */
import { useReducer, useRef, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";

import { useFx } from "../fx";
import { Win98Window } from "../win98";
import { AboutWindow, DownloadWindow, ModulesWindow, SystemWindow, TerminalWindow } from "./windows";

type Id = "system" | "modules" | "about" | "terminal" | "download";
type Win = { x: number; y: number; z: number; state: "open" | "min" | "closed" };
type State = { wins: Record<Id, Win>; top: number };
type Action = { t: "focus" | "min" | "close" | "open"; id: Id } | { t: "move"; id: Id; x: number; y: number } | { t: "reset" };

const DEFS: { id: Id; title: string; icon: string; w: number; body: () => ReactNode }[] = [
  { id: "system", title: "SYSTEM.EXE", icon: "🖥", w: 300, body: () => <SystemWindow /> },
  { id: "modules", title: "MODULES.EXE", icon: "💾", w: 360, body: () => <ModulesWindow /> },
  { id: "about", title: "ABOUT.TXT", icon: "📄", w: 440, body: () => <AboutWindow /> },
  { id: "terminal", title: "TERMINAL.EXE", icon: "⌨", w: 330, body: () => <TerminalWindow /> },
  { id: "download", title: "FACTS.EXE", icon: "💡", w: 300, body: () => <DownloadWindow /> },
];

// where each window starts, in % of the desktop (so a wide and a narrow desktop both look composed)
const START: Record<Id, [number, number]> = { system: [12, 4], modules: [38, 12], about: [44, 40], terminal: [70, 3], download: [13, 54] };
// which window starts in front (the last): ABOUT.TXT, the one to read
const STACK: Id[] = ["system", "modules", "terminal", "download", "about"];

function initial(): State {
  const wins = {} as Record<Id, Win>;
  DEFS.forEach((d) => (wins[d.id] = { x: START[d.id][0], y: START[d.id][1], z: STACK.indexOf(d.id) + 1, state: "open" }));
  return { wins, top: DEFS.length };
}

function reducer(s: State, a: Action): State {
  if (a.t === "reset") return initial();
  const w = s.wins[a.id];
  const set = (patch: Partial<Win>, raise = false) => ({ top: raise ? s.top + 1 : s.top, wins: { ...s.wins, [a.id]: { ...w, ...patch, ...(raise ? { z: s.top + 1 } : {}) } } });
  switch (a.t) {
    case "focus":
      return w.z === s.top ? s : set({}, true);
    case "move":
      return set({ x: a.x, y: a.y });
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

  const toPercent = (id: Id, left: number, top: number) => {
    const d = desk.current!.getBoundingClientRect();
    const el = desk.current!.querySelector<HTMLElement>(`[data-win="${id}"]`)!;
    const x = Math.min(Math.max(0, left), d.width - el.offsetWidth);
    const y = Math.min(Math.max(0, top), d.height - 60 - 28); // the title bar stays above the desktop's taskbar
    return { x: (x / d.width) * 100, y: (y / d.height) * 100 };
  };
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
      dispatch({ t: "move", id: d.id, ...toPercent(d.id, clientX - r.left - d.dx, clientY - r.top - d.dy) });
    });
  };
  const up = () => (drag.current = null);
  const keys = (id: Id) => (e: KeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowLeft: [-16, 0], ArrowRight: [16, 0], ArrowUp: [0, -16], ArrowDown: [0, 16] }[e.key];
    if (!step || flow) return;
    e.preventDefault();
    const d = desk.current!.getBoundingClientRect();
    const w = s.wins[id];
    dispatch({ t: "move", id, ...toPercent(id, (w.x / 100) * d.width + step[0], (w.y / 100) * d.height + step[1]) });
  };

  return (
    <section className="rl-section" id="desktop">
      <div ref={desk} className={`rl-desktop${flow ? " is-flow" : ""}`}>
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
              style={flow ? undefined : { left: `${w.x}%`, top: `${w.y}%`, zIndex: w.z, width: d.w }}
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
          <button type="button" className="rl-desk-task rl-desk-reset" onClick={() => dispatch({ t: "reset" })}>
            ↺ Reset desktop
          </button>
        </div>
      </div>
    </section>
  );
}
