/**
 * How much the landing moves: FULL (everything), LOW (transitions and reveals, no decorative loops), OFF (no
 * motion at all, every function kept). The visitor's choice is remembered in this browser; without one, a
 * visitor asking the system for reduced motion gets OFF. A phone or a touch screen gets the same levels with
 * fewer particles and no cursor effects (`lite`).
 */
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

export type FxLevel = "full" | "low" | "off";

const KEY = "pb-landing-fx";

function stored(): FxLevel | null {
  try {
    const v = localStorage.getItem(KEY);
    return v === "full" || v === "low" || v === "off" ? v : null;
  } catch {
    return null;
  }
}

export function useMatch(query: string): boolean {
  const [matches, setMatches] = useState(() => typeof matchMedia !== "undefined" && matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const on = () => setMatches(m.matches);
    on();
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, [query]);
  return matches;
}

type Fx = {
  level: FxLevel;
  setLevel: (l: FxLevel) => void;
  /** decorative loops run (FULL only) */
  loops: boolean;
  /** anything moves at all (FULL, LOW) */
  motion: boolean;
  /** a small or touch screen: fewer particles, no cursor effects, no window dragging */
  lite: boolean;
};

const Ctx = createContext<Fx | null>(null);

export function FxProvider({ children }: { children: ReactNode }) {
  const reduced = useMatch("(prefers-reduced-motion: reduce)");
  const lite = useMatch("(max-width: 899px), (pointer: coarse)");
  const [choice, setChoice] = useState<FxLevel | null>(stored);
  const level = choice ?? (reduced ? "off" : "full");
  const value = useMemo<Fx>(
    () => ({
      level,
      setLevel: (l) => {
        setChoice(l);
        try {
          localStorage.setItem(KEY, l);
        } catch {
          // private mode: the choice lasts this visit
        }
      },
      loops: level === "full",
      motion: level !== "off",
      lite,
    }),
    [level, lite],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useFx(): Fx {
  const fx = useContext(Ctx);
  if (!fx) throw new Error("useFx outside FxProvider");
  return fx;
}
