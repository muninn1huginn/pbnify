/**
 * The hidden things: a joke system popup once a visit (after a while, never over the page's middle, never taking
 * the focus), the hidden retro screen (the Konami code, or five clicks on the logo; Esc, a key or a click closes
 * it), and a pixel UFO crossing the sky now and then (FULL). None of them blocks the navigation.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import { useFx } from "./fx";
import { usePageVisible, useRandomInterval } from "./hooks";
import { Win98Window } from "./win98";

const KONAMI = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"];
const JOKES = [
  "PBNIFY.EXE has performed an illegal operation: having too much fun.\n\nIf the problem persists, keep scrolling.",
  "Your mouse has moved. Windows must restart for the change to take effect.\n\n(Just kidding. Nothing restarts.)",
  "Low on neon. Please insert more neon to continue.",
];

const Ctx = createContext<{ open: () => void }>({ open: () => {} });
export const useSecret = () => useContext(Ctx);

function SecretScreen({ onClose }: { onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const prev = document.activeElement as HTMLElement | null;
    box.current?.focus();
    const key = () => onClose();
    // the next key closes it (the one that opened it is already handled)
    const t = setTimeout(() => addEventListener("keydown", key), 50);
    return () => {
      clearTimeout(t);
      removeEventListener("keydown", key);
      prev?.focus?.();
    };
  }, [onClose]);
  return (
    <div ref={box} className="rl-secret" role="dialog" aria-modal="true" aria-label="Hidden screen" tabIndex={-1} onClick={onClose}>
      <div className="rl-secret-inner">
        <p className="rl-secret-title"> PBNIFY </p>
        <p>A fatal exception 0E has occurred at 0028:C0FFEE in VXD NEON(01).</p>
        <p>The current website will be made more awesome.</p>
        <p>* You found the hidden screen. Congratulations, OPERATOR.</p>
        <p>* Press any key to return to the chaotic internet _</p>
        <pre aria-hidden>{`   ___  ___  _  __ _  ___
  / _ \\/ _ )/ |/ /(_)/ _/_ __
 / ___/ _  /    // // _/ // /
/_/  /____/_/|_//_//_/ \\_, /
                      /___/`}</pre>
      </div>
    </div>
  );
}

export function EasterEggs({ children }: { children: ReactNode }) {
  const fx = useFx();
  const visible = usePageVisible();
  const [secret, setSecret] = useState(false);
  const [popup, setPopup] = useState<string | null>(null);
  const [ufo, setUfo] = useState(0);
  const shown = useRef(false);
  const typed = useRef<string[]>([]);

  const open = useCallback(() => setSecret(true), []);
  const close = useCallback(() => setSecret(false), []);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      typed.current = [...typed.current, e.key.length === 1 ? e.key.toLowerCase() : e.key].slice(-KONAMI.length);
      if (typed.current.join() === KONAMI.join()) {
        typed.current = [];
        setSecret(true);
      }
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  }, []);

  // the popup: once, 25–45 s into the visit
  useEffect(() => {
    if (shown.current) return;
    const t = setTimeout(
      () => {
        shown.current = true;
        setPopup(JOKES[(Math.random() * JOKES.length) | 0]);
      },
      25000 + Math.random() * 20000,
    );
    return () => clearTimeout(t);
  }, []);

  useRandomInterval(() => setUfo((n) => n + 1), [18000, 40000], fx.loops && visible && !fx.lite);

  const api = useMemo(() => ({ open }), [open]);
  return (
    <Ctx.Provider value={api}>
      {children}
      {ufo > 0 && fx.loops && (
        <div key={ufo} className="rl-ufo" aria-hidden>
          <svg viewBox="0 0 16 8" width="64" height="32" shapeRendering="crispEdges">
            <rect x="5" y="0" width="6" height="3" fill="#00FFFF" />
            <rect x="1" y="3" width="14" height="3" fill="#C0C0C0" />
            <rect x="3" y="4" width="2" height="1" fill="#FFFF00" />
            <rect x="7" y="4" width="2" height="1" fill="#FF00CC" />
            <rect x="11" y="4" width="2" height="1" fill="#B6FF00" />
            <rect x="4" y="6" width="8" height="2" fill="#9900FF" />
          </svg>
        </div>
      )}
      {popup && (
        <div className="rl-popup" role="status">
          <Win98Window title="System Error" icon="⚠" onClose={() => setPopup(null)}>
            <div className="rl-popup-body">
              <span className="rl-popup-icon" aria-hidden>
                ⚠
              </span>
              <p>{popup}</p>
            </div>
            <div className="rl-popup-actions">
              <button type="button" className="rl-btn" onClick={() => setPopup(null)}>
                OK
              </button>
              <button type="button" className="rl-btn" onClick={() => (setPopup(null), setSecret(true))}>
                Details &gt;&gt;
              </button>
            </div>
          </Win98Window>
        </div>
      )}
      {secret && <SecretScreen onClose={close} />}
    </Ctx.Provider>
  );
}
