/**
 * The app's logo, big: the globe mark (brand.css moves it) in a green halo and the wordmark, tilting a little
 * towards the pointer. A click bursts green pixels; five quick clicks bring the laser cat: it slides in, its eyes
 * fire at the globe, the globe bursts into pixels, the cat leaves and the globe comes back together.
 */
import { useEffect, useRef, useState, type PointerEvent } from "react";

import { BrandMark, Wordmark } from "../components/Brand";
import { useFx } from "./fx";
import { useParticles } from "./particles";
import { Sprite } from "./sprites";

const CAT = 128; // px wide; the sprite is 16 × 14 cells of 8 px
const CAT_EYES = [
  [4 * 8, 7 * 8],
  [12 * 8, 7 * 8],
]; // the eyes' centres in the cat, px

type Attack = { cat: { x: number; y: number }; target: { x: number; y: number }; phase: "in" | "fire" | "out" };

export default function GlitchLogo() {
  const fx = useFx();
  const { burst } = useParticles();
  const el = useRef<HTMLButtonElement>(null);
  const globe = useRef<HTMLSpanElement>(null);
  const clicks = useRef<number[]>([]);
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  const [attack, setAttack] = useState<Attack | null>(null);
  const [destroyed, setDestroyed] = useState(false);

  useEffect(() => () => timers.current.forEach(clearTimeout), []);

  const tilt = (e: PointerEvent) => {
    if (!fx.motion || fx.lite || !el.current) return;
    const r = el.current.getBoundingClientRect();
    el.current.style.setProperty("--rx", `${((e.clientY - r.top) / r.height - 0.5) * -10}deg`);
    el.current.style.setProperty("--ry", `${((e.clientX - r.left) / r.width - 0.5) * 14}deg`);
  };
  const untilt = () => {
    el.current?.style.setProperty("--rx", "0deg");
    el.current?.style.setProperty("--ry", "0deg");
  };

  const laserCat = () => {
    const g = globe.current!.getBoundingClientRect();
    const target = { x: g.left + g.width * 0.55, y: g.top + g.height * 0.4 }; // the globe, not the stem of the P
    const cat = { x: Math.max(8, g.left - CAT - 150), y: Math.max(8, g.top - 70) };
    const at = (ms: number, fn: () => void) => timers.current.push(setTimeout(fn, ms));
    setAttack({ cat, target, phase: "in" });
    at(450, () => setAttack((a) => a && { ...a, phase: "fire" }));
    at(950, () => {
      setDestroyed(true);
      burst(target.x, target.y, 160);
    });
    at(1250, () => setAttack((a) => a && { ...a, phase: "out" }));
    at(1700, () => setAttack(null));
    at(2400, () => setDestroyed(false));
  };

  const click = (e: React.MouseEvent) => {
    const r = el.current!.getBoundingClientRect();
    burst(e.clientX || r.left + r.width / 2, e.clientY || r.top + r.height / 2, 70);
    if (attack || destroyed || !fx.motion) return;
    const now = Date.now();
    clicks.current = [...clicks.current.filter((t) => now - t < 3000), now];
    if (clicks.current.length >= 5) {
      clicks.current = [];
      laserCat();
    }
  };

  return (
    <>
      <button
        ref={el}
        type="button"
        className={`rl-logo pb-on-dark${attack?.phase === "fire" ? " is-hit" : ""}`}
        data-destroyed={destroyed || undefined}
        onPointerMove={tilt}
        onPointerLeave={untilt}
        onClick={click}
        aria-label="PBNify logo (click it)"
      >
        <span ref={globe} className="pb-halo rl-globe">
          <BrandMark size={fx.lite ? 140 : 210} animated={fx.loops} />
        </span>
        <Wordmark size={fx.lite ? 46 : 76} />
      </button>
      {attack && (
        <div className="rl-cat-attack" aria-hidden>
          {attack.phase === "fire" && (
            <svg className="rl-lasers" width="100%" height="100%">
              {CAT_EYES.map(([ex, ey], i) => (
                <line key={i} x1={attack.cat.x + ex} y1={attack.cat.y + ey} x2={attack.target.x + (i ? 8 : -8)} y2={attack.target.y} pathLength={1} />
              ))}
            </svg>
          )}
          <div className={`rl-cat is-${attack.phase}`} style={{ left: attack.cat.x, top: attack.cat.y }}>
            <Sprite name="cat" size={CAT} />
          </div>
        </div>
      )}
    </>
  );
}
