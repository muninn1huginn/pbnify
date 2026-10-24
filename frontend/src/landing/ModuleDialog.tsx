/** A module's info, as a Windows 98 dialog: opened from MODULES.EXE or the Module Universe, closed by Esc or OK. */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import type { Module } from "./modules";
import { Sprite } from "./sprites";
import { Win98Window } from "./win98";

const Ctx = createContext<(m: Module) => void>(() => {});
export const useModuleDialog = () => useContext(Ctx);

function Dialog({ module: m, onClose }: { module: Module; onClose: () => void }) {
  const ok = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    ok.current?.focus();
    const esc = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    addEventListener("keydown", esc);
    return () => (removeEventListener("keydown", esc), prev?.focus?.());
  }, [onClose]);
  return (
    <div className="rl-modal" onPointerDown={(e) => e.target === e.currentTarget && onClose()}>
      <Win98Window title={`${m.exe} — Properties`} icon="💾" onClose={onClose} className="rl-modal-win rl-pop" role="dialog" aria-modal="true" aria-label={m.name}>
        <div className="rl-modal-head">
          <Sprite name={m.shape} size={56} />
          <div>
            <h3>{m.name}</h3>
            <p className="rl-status-live">● LIVE IN PBNIFY{m.admin ? " · ADMINS" : ""}</p>
          </div>
        </div>
        <p>{m.blurb}</p>
        <ul className="rl-modal-list">
          {m.does.map((d) => (
            <li key={d}>{d}</li>
          ))}
        </ul>
        <div className="rl-modal-actions">
          <Link to={m.to} className="rl-btn">
            Open module ▶
          </Link>
          <button ref={ok} type="button" className="rl-btn" onClick={onClose}>
            OK
          </button>
        </div>
        <p className="rl-modal-note">Signing in comes first: the module opens right after.</p>
      </Win98Window>
    </div>
  );
}

export function ModuleDialogProvider({ children }: { children: ReactNode }) {
  const [module, setModule] = useState<Module | null>(null);
  const close = useCallback(() => setModule(null), []);
  const open = useMemo(() => (m: Module) => setModule(m), []);
  return (
    <Ctx.Provider value={open}>
      {children}
      {module && <Dialog module={module} onClose={close} />}
    </Ctx.Provider>
  );
}
