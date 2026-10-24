/**
 * The hidden things: the hidden retro screen (the Konami code, or five clicks on the logo; Esc, a key or a click closes
 * it). None of them blocks the navigation.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";


const KONAMI = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"];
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
  const [secret, setSecret] = useState(false);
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


  const api = useMemo(() => ({ open }), [open]);
  return (
    <Ctx.Provider value={api}>
      {children}
      {secret && <SecretScreen onClose={close} />}
    </Ctx.Provider>
  );
}
