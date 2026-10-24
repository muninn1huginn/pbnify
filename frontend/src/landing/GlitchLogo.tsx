/**
 * The app's logo, big: the globe mark (brand.css moves it) in a green halo and the wordmark, tilting a little
 * towards the pointer. A click bursts green pixels; five quick clicks open the hidden screen (EasterEggs).
 */
import { useRef, type PointerEvent } from "react";

import { BrandMark, Wordmark } from "../components/Brand";
import { useSecret } from "./EasterEggs";
import { useFx } from "./fx";
import { useParticles } from "./particles";

export default function GlitchLogo() {
  const fx = useFx();
  const { burst } = useParticles();
  const secret = useSecret();
  const el = useRef<HTMLButtonElement>(null);
  const clicks = useRef<number[]>([]);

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
  const click = (e: React.MouseEvent) => {
    const r = el.current!.getBoundingClientRect();
    burst(e.clientX || r.left + r.width / 2, e.clientY || r.top + r.height / 2, 70);
    const now = Date.now();
    clicks.current = [...clicks.current.filter((t) => now - t < 3000), now];
    if (clicks.current.length >= 5) {
      clicks.current = [];
      secret.open();
    }
  };

  return (
    <button ref={el} type="button" className="rl-logo pb-on-dark" onPointerMove={tilt} onPointerLeave={untilt} onClick={click} aria-label="PBNify logo (click it)">
      <span className="pb-halo">
        <BrandMark size={fx.lite ? 140 : 210} animated={fx.loops} />
      </span>
      <Wordmark size={fx.lite ? 46 : 76} />
    </button>
  );
}
