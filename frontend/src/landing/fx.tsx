/**
 * How much the landing moves: FULL (everything) or, for a visitor whose system asks for reduced motion, OFF (no
 * motion at all, every function kept). LOW (transitions and reveals, no decorative loops) stays in the styles for
 * a later switch. A phone or a touch screen gets fewer particles and no cursor effects (`lite`).
 */
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

export type FxLevel = "full" | "low" | "off";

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
  const level: FxLevel = reduced ? "off" : "full";
  const value = useMemo<Fx>(
    () => ({
      level,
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
