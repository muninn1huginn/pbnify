/**
 * One overlay canvas for the short-lived pixels: bursts (a click anywhere, the logo, a floppy).
 * Its loop runs only while some pixel is alive and stops by itself; at most MAX pixels exist at once.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, type ReactNode } from "react";

import { useFx } from "./fx";

export const NEON = ["#7ff0b6", "#3fbf82", "#a6ffd3", "#dff7ea", "#2f9b68"]; // the brand's greens (brand.css)
const MAX = 400;

type Pixel = { x: number; y: number; vx: number; vy: number; life: number; ttl: number; size: number; color: string; gravity: number; glow?: boolean };
type Api = { burst: (x: number, y: number, count?: number, colors?: string[]) => void };

const Ctx = createContext<Api>({ burst: () => {} });
export const useParticles = () => useContext(Ctx);

export function ParticleLayer({ children }: { children: ReactNode }) {
  const fx = useFx();
  const canvas = useRef<HTMLCanvasElement>(null);
  const pixels = useRef<Pixel[]>([]);
  const frame = useRef(0);

  const run = useCallback(() => {
    if (frame.current) return;
    let last = performance.now();
    const tick = (now: number) => {
      const c = canvas.current;
      const ctx = c?.getContext("2d");
      if (!c || !ctx) return void (frame.current = 0);
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      if (c.width !== Math.round(innerWidth * dpr) || c.height !== Math.round(innerHeight * dpr)) {
        c.width = Math.round(innerWidth * dpr);
        c.height = Math.round(innerHeight * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, innerWidth, innerHeight);
      const alive: Pixel[] = [];
      for (const p of pixels.current) {
        p.life += dt;
        if (p.life >= p.ttl) continue;
        p.vy += p.gravity * dt;
        p.x += p.vx * dt;
        p.y += p.vy * dt;
        const fade = 1 - p.life / p.ttl;
        ctx.fillStyle = p.color;
        if (p.glow) {
          ctx.globalAlpha = fade * 0.18; // a soft square of light around it: cheaper than a blur
          ctx.fillRect(Math.round(p.x - p.size), Math.round(p.y - p.size), p.size * 3, p.size * 3);
        }
        ctx.globalAlpha = fade;
        ctx.fillRect(Math.round(p.x), Math.round(p.y), p.size, p.size); // square: pixels, not dots
        alive.push(p);
      }
      pixels.current = alive;
      if (alive.length) frame.current = requestAnimationFrame(tick);
      else {
        ctx.clearRect(0, 0, innerWidth, innerHeight);
        frame.current = 0;
      }
    };
    frame.current = requestAnimationFrame(tick);
  }, []);

  useEffect(() => () => cancelAnimationFrame(frame.current), []);

  const add = useCallback(
    (list: Pixel[]) => {
      pixels.current = pixels.current.concat(list).slice(-MAX);
      run();
    },
    [run],
  );

  // a click's short burst: a mouse, FX full, not on a small screen
  const clicks = fx.loops && !fx.lite;
  useEffect(() => {
    if (!clicks) return;
    const down = (e: PointerEvent) => {
      if (e.pointerType !== "mouse" || e.button !== 0) return;
      add(
        Array.from({ length: 12 }, () => {
          const a = Math.random() * Math.PI * 2;
          const v = 60 + Math.random() * 120;
          return { x: e.clientX, y: e.clientY, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 40, life: 0, ttl: 0.3 + Math.random() * 0.2, size: 2 + ((Math.random() * 2) | 0) * 2, color: NEON[(Math.random() * NEON.length) | 0], gravity: 240, glow: true };
        }),
      );
    };
    addEventListener("pointerdown", down, { passive: true });
    return () => removeEventListener("pointerdown", down);
  }, [clicks, add]);

  const api = useMemo<Api>(
    () => ({
      burst: (x, y, count = 48, colors = NEON) => {
        if (!fx.motion) return;
        const n = fx.loops ? count : Math.ceil(count / 3);
        add(
          Array.from({ length: n }, () => {
            const a = Math.random() * Math.PI * 2;
            const v = 120 + Math.random() * 260;
            return { x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 120, life: 0, ttl: 0.7 + Math.random() * 0.6, size: 4 + ((Math.random() * 3) | 0) * 2, color: colors[(Math.random() * colors.length) | 0], gravity: 520 };
          }),
        );
      },
    }),
    [fx.motion, fx.loops, add],
  );

  return (
    <Ctx.Provider value={api}>
      {children}
      <canvas ref={canvas} className="rl-particles" aria-hidden />
    </Ctx.Provider>
  );
}
