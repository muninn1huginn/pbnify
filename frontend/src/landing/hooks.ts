/** The landing's motion helpers: every loop stops when its element is off screen, the tab is hidden or FX says so. */
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from "react";

/** The element is (near) the viewport. once: stays true after the first time (reveals). */
export function useInView<T extends Element>(ref: RefObject<T | null>, { once = false, margin = "0px" } = {}): boolean {
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setSeen(true);
      return;
    }
    const io = new IntersectionObserver(
      ([entry]) => {
        if (once && entry.isIntersecting) {
          setSeen(true);
          io.disconnect();
        } else if (!once) setSeen(entry.isIntersecting);
      },
      { rootMargin: margin },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [ref, once, margin]);
  return seen;
}

export function usePageVisible(): boolean {
  const [visible, setVisible] = useState(() => typeof document === "undefined" || document.visibilityState === "visible");
  useEffect(() => {
    const on = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", on);
    return () => document.removeEventListener("visibilitychange", on);
  }, []);
  return visible;
}

/** A requestAnimationFrame loop while `active`: cb(dt seconds, t seconds). The callback may change every render. */
export function useRaf(cb: (dt: number, t: number) => void, active: boolean): void {
  const fn = useRef(cb);
  fn.current = cb;
  useEffect(() => {
    if (!active) return;
    let id = 0;
    let last = performance.now();
    const tick = (now: number) => {
      const dt = Math.min(0.05, (now - last) / 1000); // a background tab's long gap is not one huge step
      last = now;
      fn.current(dt, now / 1000);
      id = requestAnimationFrame(tick);
    };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [active]);
}

/**
 * Lines typed one character at a time while `active`; `instant` shows them whole (FX off). Returns the text typed
 * so far per line and whether all of it is. `key` restarts the sequence.
 */
export function useTypewriter(lines: string[], { active, instant, speed = 28, pause = 260, key = 0 }: { active: boolean; instant: boolean; speed?: number; pause?: number; key?: number }) {
  const [pos, setPos] = useState({ line: 0, char: 0 });
  const total = lines.length;
  useEffect(() => setPos({ line: 0, char: 0 }), [key]);
  const done = instant || pos.line >= total;
  useEffect(() => {
    if (instant || !active || pos.line >= total) return;
    const atEnd = pos.char >= lines[pos.line].length;
    const t = setTimeout(
      () => setPos(atEnd ? { line: pos.line + 1, char: 0 } : { line: pos.line, char: pos.char + 1 }),
      atEnd ? pause : speed,
    );
    return () => clearTimeout(t);
  }, [active, instant, pos, lines, total, speed, pause]);
  const shown = lines.map((l, i) => (done || i < pos.line ? l : i === pos.line ? l.slice(0, pos.char) : null));
  return { shown, done, current: done ? -1 : pos.line };
}

/**
 * A box of output that follows its newest line as `content` changes, unless the reader has scrolled up in it (then
 * it stays put until they scroll back to the end). `restart` follows again from the top. Its own scroll, never the page's.
 * `content` must change whenever the box grows (a new empty line too), or the end it remembers goes stale.
 */
export function useFollowOutput<T extends HTMLElement>(content: unknown, restart: unknown = 0) {
  const ref = useRef<T>(null);
  // Where the end was when it last followed: the reader is "at the end" when nothing below it was there before this
  // change. Read from the box itself, not from its scroll event, which comes a frame late: a character typed in
  // between would pull a reader who had just scrolled up back down.
  const end = useRef(0);
  const restarted = useRef(restart);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fresh = restarted.current !== restart;
    restarted.current = restart;
    if (fresh || el.scrollTop + el.clientHeight >= end.current - 2) {
      el.scrollTop = el.scrollHeight;
      end.current = el.scrollHeight;
    }
  }, [content, restart]);
  const onScroll = () => {
    const el = ref.current;
    if (el && el.scrollTop + el.clientHeight >= el.scrollHeight - 2) end.current = el.scrollHeight; // back at the end
  };
  return { ref, onScroll };
}

/** setTimeout at a random interval while `active`, e.g. a rare glitch. */
export function useRandomInterval(cb: () => void, [min, max]: [number, number], active: boolean): void {
  const fn = useRef(cb);
  fn.current = cb;
  useEffect(() => {
    if (!active) return;
    let t: ReturnType<typeof setTimeout>;
    const next = () => {
      t = setTimeout(() => {
        fn.current();
        next();
      }, min + Math.random() * (max - min));
    };
    next();
    return () => clearTimeout(t);
  }, [min, max, active]);
}
