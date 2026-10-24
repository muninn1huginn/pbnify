/**
 * The landing's back: a canvas (three layers of stars at their own speeds, pixels rising, a synthwave grid running
 * to the horizon, moved a little by the pointer and the scroll) under CSS layers (light blobs, floating retro
 * symbols, scanlines, a rare glitch band). FULL animates it all; LOW draws the canvas once and keeps it still;
 * OFF draws it once without the grid's motion either. A hidden tab stops the loop.
 */
import { useEffect, useRef, useState } from "react";

import { useFx } from "./fx";
import { usePageVisible, useRaf, useRandomInterval } from "./hooks";
import { NEON } from "./particles";

type Star = { x: number; y: number; z: number; tw: number };
type Mote = { x: number; y: number; v: number; size: number; color: string };

const SYMBOLS = ["★", "◆", "☺", "♫", "⌂", "▲", "●", "✦", "◘", "♦", "☼", "Ω"];

function seed(n: number, m: number) {
  const stars: Star[] = Array.from({ length: n }, () => ({ x: Math.random(), y: Math.random(), z: 1 + ((Math.random() * 3) | 0), tw: Math.random() * 6 }));
  const motes: Mote[] = Array.from({ length: m }, () => ({ x: Math.random(), y: Math.random(), v: 0.02 + Math.random() * 0.05, size: 2 + ((Math.random() * 3) | 0) * 2, color: NEON[(Math.random() * NEON.length) | 0] }));
  return { stars, motes };
}

export default function RetroBackground() {
  const fx = useFx();
  const visible = usePageVisible();
  const canvas = useRef<HTMLCanvasElement>(null);
  const world = useRef(seed(fx.lite ? 70 : 220, fx.lite ? 16 : 54));
  const pointer = useRef({ x: 0, y: 0, tx: 0, ty: 0 });
  const time = useRef(0);
  const [glitch, setGlitch] = useState(false);

  useEffect(() => {
    world.current = seed(fx.lite ? 70 : 220, fx.lite ? 16 : 54);
  }, [fx.lite]);

  useEffect(() => {
    if (!fx.loops || fx.lite) return;
    const move = (e: PointerEvent) => {
      pointer.current.tx = e.clientX / innerWidth - 0.5;
      pointer.current.ty = e.clientY / innerHeight - 0.5;
    };
    addEventListener("pointermove", move, { passive: true });
    return () => removeEventListener("pointermove", move);
  }, [fx.loops, fx.lite]);

  const draw = (dt: number) => {
    const c = canvas.current;
    const ctx = c?.getContext("2d");
    if (!c || !ctx) return;
    const dpr = 1; // square pixels and thin lines: a denser canvas only costs more to fill and upload every frame
    const w = innerWidth;
    const h = innerHeight;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
      c.width = Math.round(w * dpr);
      c.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    time.current += dt;
    const t = time.current;
    const p = pointer.current;
    p.x += (p.tx - p.x) * Math.min(1, dt * 3);
    p.y += (p.ty - p.y) * Math.min(1, dt * 3);
    const scroll = scrollY;

    ctx.fillStyle = "#101413";
    ctx.fillRect(0, 0, w, h);

    // stars: the nearer the layer, the more it moves with the pointer and the scroll
    for (const s of world.current.stars) {
      const x = (((s.x * w + p.x * 18 * s.z) % w) + w) % w;
      const y = (((s.y * h - scroll * 0.05 * s.z + p.y * 12 * s.z) % h) + h) % h;
      const twinkle = 0.45 + 0.55 * Math.abs(Math.sin(t * 1.3 + s.tw));
      ctx.globalAlpha = twinkle * (0.35 + s.z * 0.2);
      ctx.fillStyle = s.z === 3 ? "#dff7ea" : s.z === 2 ? "#7ff0b6" : "#3fbf82";
      ctx.fillRect(Math.round(x), Math.round(y), s.z, s.z);
    }

    // pixels rising
    for (const m of world.current.motes) {
      m.y -= m.v * dt;
      if (m.y < -0.05) {
        m.y = 1.05;
        m.x = Math.random();
      }
      ctx.globalAlpha = 0.4;
      ctx.fillStyle = m.color;
      ctx.fillRect(Math.round(m.x * w + Math.sin(t + m.x * 20) * 10), Math.round(m.y * h), m.size, m.size);
    }

    // the grid: lines to a vanishing point, rows running towards the viewer
    const horizon = h * 0.62;
    const vx = w / 2 + p.x * 60;
    ctx.globalAlpha = 1;
    const sky = ctx.createLinearGradient(0, horizon - 80, 0, horizon + 4);
    sky.addColorStop(0, "rgba(63,191,130,0)");
    sky.addColorStop(1, "rgba(63,191,130,0.22)");
    ctx.fillStyle = sky;
    ctx.fillRect(0, horizon - 80, w, 84);
    ctx.strokeStyle = "rgba(127,240,182,0.22)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = -16; i <= 16; i++) {
      ctx.moveTo(vx + i * 6, horizon);
      ctx.lineTo(w / 2 + i * (w / 9), h);
    }
    const run = (t * 0.35) % 1;
    for (let i = 0; i < 14; i++) {
      const d = (i + run) / 14;
      const y = horizon + (h - horizon) * d * d;
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
    }
    ctx.stroke();
    ctx.globalAlpha = 1;
  };

  // LOW and OFF: one still frame (and again on resize)
  useEffect(() => {
    if (fx.loops) return;
    draw(0);
    const again = () => draw(0);
    addEventListener("resize", again);
    return () => removeEventListener("resize", again);
  }, [fx.loops, fx.lite]); // draw reads refs only: the same function every render

  useRaf(draw, fx.loops && visible);
  useRandomInterval(() => {
    setGlitch(true);
    setTimeout(() => setGlitch(false), 180);
  }, [7000, 16000], fx.loops && visible);

  return (
    <div className="rl-bg" aria-hidden>
      <canvas ref={canvas} className="rl-bg-canvas" />
      <div className="rl-blob rl-blob-a fx-loop" />
      <div className="rl-blob rl-blob-b fx-loop" />
      <div className="rl-blob rl-blob-c fx-loop" />
      {!fx.lite &&
        SYMBOLS.map((s, i) => (
          <span key={i} className="rl-float fx-loop" style={{ left: `${(i * 83) % 97}%`, top: `${(i * 37) % 90}%`, animationDelay: `${-i * 1.7}s`, animationDuration: `${14 + (i % 5) * 4}s`, color: NEON[i % NEON.length] }}>
            {s}
          </span>
        ))}
      <div className="rl-scanlines" />
      <div className="rl-noise fx-loop" />
      {glitch && <div className="rl-glitch-band" style={{ top: `${10 + Math.random() * 70}%` }} />}
    </div>
  );
}
