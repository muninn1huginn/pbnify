/** The taskbar, fixed at the foot: Start (the sections and the sign-in), quick links, the FX switch, the clock. */
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { useFx, type FxLevel } from "./fx";

export const SECTIONS = [
  { id: "desktop", label: "Desktop", icon: "🖥" },
  { id: "modules", label: "Modules", icon: "💾" },
  { id: "terminal", label: "Terminal", icon: "⌨" },
  { id: "gallery", label: "Gallery", icon: "★" },
  { id: "stats", label: "Statistics", icon: "📊" },
];

export function scrollToSection(id: string, smooth: boolean) {
  document.getElementById(id)?.scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
}

function Clock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 15000);
    return () => clearInterval(t);
  }, []);
  return <time className="rl-clock">{now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>;
}

export function FxSwitch() {
  const fx = useFx();
  return (
    <div className="rl-fx" role="radiogroup" aria-label="Animation level">
      <span className="rl-fx-label" aria-hidden>
        FX:
      </span>
      {(["full", "low", "off"] as FxLevel[]).map((l) => (
        <button key={l} type="button" role="radio" aria-checked={fx.level === l} className={`rl-fx-opt${fx.level === l ? " is-on" : ""}`} onClick={() => fx.setLevel(l)}>
          {l.toUpperCase()}
        </button>
      ))}
    </div>
  );
}

export default function RetroNavigation() {
  const fx = useFx();
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => !menu.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    addEventListener("pointerdown", away);
    addEventListener("keydown", esc);
    return () => (removeEventListener("pointerdown", away), removeEventListener("keydown", esc));
  }, [open]);
  const go = (id: string) => {
    setOpen(false);
    scrollToSection(id, fx.motion);
  };
  return (
    <nav className="rl-taskbar" aria-label="Sections">
      <div className="rl-start-wrap" ref={menu}>
        <button type="button" className={`rl-start${open ? " is-down" : ""}`} aria-expanded={open} aria-controls="rl-start-menu" onClick={() => setOpen((o) => !o)}>
          <span className="rl-start-logo" aria-hidden>
            ◧
          </span>
          Start
        </button>
        {open && (
          <div className="rl-start-menu" id="rl-start-menu">
            <div className="rl-start-side" aria-hidden>
              PBNify<b>98</b>
            </div>
            <ul>
              {SECTIONS.map((s) => (
                <li key={s.id}>
                  <button type="button" onClick={() => go(s.id)}>
                    <span aria-hidden>{s.icon}</span> {s.label}
                  </button>
                </li>
              ))}
              <li className="rl-start-sep" aria-hidden />
              <li>
                <Link to="/login" onClick={() => setOpen(false)}>
                  <span aria-hidden>🔑</span> Log in…
                </Link>
              </li>
            </ul>
          </div>
        )}
      </div>
      <div className="rl-task-links">
        {SECTIONS.map((s) => (
          <button key={s.id} type="button" className="rl-task" onClick={() => go(s.id)}>
            <span aria-hidden>{s.icon}</span> {s.label}
          </button>
        ))}
      </div>
      <div className="rl-tray">
        <FxSwitch />
        <Clock />
      </div>
    </nav>
  );
}
