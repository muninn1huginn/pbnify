/**
 * PBNify, huge: neon glow, an RGB split that glitches now and then (FULL), more on hover, a 3D tilt following the
 * pointer. A click bursts pixels and runs a rainbow; five quick clicks open the hidden screen (EasterEggs).
 */
import { useRef, useState, type PointerEvent } from "react";

import { useSecret } from "./EasterEggs";
import { useFx } from "./fx";
import { useParticles } from "./particles";

export default function GlitchLogo() {
  const fx = useFx();
  const { burst } = useParticles();
  const secret = useSecret();
  const el = useRef<HTMLButtonElement>(null);
  const clicks = useRef<number[]>([]);
  const [rainbow, setRainbow] = useState(0);

  const tilt = (e: PointerEvent) => {
    if (!fx.motion || fx.lite || !el.current) return;
    const r = el.current.getBoundingClientRect();
    el.current.style.setProperty("--rx", `${((e.clientY - r.top) / r.height - 0.5) * -14}deg`);
    el.current.style.setProperty("--ry", `${((e.clientX - r.left) / r.width - 0.5) * 18}deg`);
  };
  const untilt = () => {
    el.current?.style.setProperty("--rx", "0deg");
    el.current?.style.setProperty("--ry", "0deg");
  };
  const click = (e: React.MouseEvent) => {
    const r = el.current!.getBoundingClientRect();
    burst(e.clientX || r.left + r.width / 2, e.clientY || r.top + r.height / 2, 90);
    setRainbow((n) => n + 1);
    const now = Date.now();
    clicks.current = [...clicks.current.filter((t) => now - t < 3000), now];
    if (clicks.current.length >= 5) {
      clicks.current = [];
      secret.open();
    }
  };

  return (
    <button
      ref={el}
      type="button"
      className="rl-logo"
      data-rainbow={rainbow % 2 ? "a" : rainbow ? "b" : undefined}
      onPointerMove={tilt}
      onPointerLeave={untilt}
      onClick={click}
      aria-label="PBNify logo (click it)"
    >
      <span className="rl-logo-text" data-text="PBNify">
        PBNify
      </span>
      <span className="rl-logo-sub" aria-hidden>
        ™ v98.SE
      </span>
    </button>
  );
}
