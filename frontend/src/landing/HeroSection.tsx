/** The first screen: the logo, the title typed out, the system's chatter, the two ways in. */
import { useEffect, useRef, useState } from "react";

import GlitchLogo from "./GlitchLogo";
import { useFx } from "./fx";
import { useInView, useTypewriter } from "./hooks";
import { RetroButton } from "./ui";

const TITLE = ["WELCOME TO PBNIFY.EXE", "YOUR WEBSITE CONTROL SYSTEM IS ONLINE"];
const CHATTER = [
  "C:\\> 10 MODULES LOADED",
  "Y2K COMPLIANT ✔",
  "BEST VIEWED IN 800×600",
  "NEON LEVELS: CRITICAL",
  "DIAL-UP NOT REQUIRED",
  "CACHE: 640K (ENOUGH FOR ANYONE)",
];

function Chatter() {
  const fx = useFx();
  const [i, setI] = useState(0);
  useEffect(() => {
    if (!fx.motion) return;
    const t = setInterval(() => setI((n) => (n + 1) % CHATTER.length), 2600);
    return () => clearInterval(t);
  }, [fx.motion]);
  return (
    <div className="rl-chatter" aria-live="off">
      {[0, 1, 2].map((k) => (
        <span key={`${i}-${k}`} className="rl-chip" style={{ animationDelay: `${k * 0.12}s` }}>
          {CHATTER[(i + k) % CHATTER.length]}
        </span>
      ))}
    </div>
  );
}

export default function HeroSection() {
  const fx = useFx();
  const el = useRef<HTMLElement>(null);
  const seen = useInView(el, { once: true });
  const { shown, current } = useTypewriter(TITLE, { active: seen, instant: !fx.motion, speed: 55, pause: 400 });
  return (
    <section ref={el} className="rl-hero" id="top">
      <div className="rl-construction fx-loop" aria-hidden>
        ▲ UNDER CONSTRUCTION ▲
      </div>
      <GlitchLogo />
      <h1 className="rl-hero-title" aria-label={TITLE[0]}>
        <span aria-hidden>
          {shown[0]}
          {current === 0 && <span className="rl-caret">█</span>}
        </span>
      </h1>
      <p className="rl-hero-sub" aria-label={TITLE[1]}>
        <span aria-hidden>
          {shown[1] !== null ? `> ${shown[1]}` : " "}
          {current !== 0 && <span className="rl-caret">_</span>}
        </span>
      </p>
      <Chatter />
      <div className="rl-hero-actions">
        <RetroButton to="/login" big>
          <span aria-hidden>▶ </span>ENTER CONTROL PANEL
        </RetroButton>
        <RetroButton big className="rl-btn-alt" onClick={() => document.getElementById("modules")?.scrollIntoView({ behavior: fx.motion ? "smooth" : "auto" })}>
          <span aria-hidden>✦ </span>EXPLORE SYSTEM
        </RetroButton>
      </div>
      <div className="rl-hero-scroll fx-loop" aria-hidden>
        ▼ SCROLL ▼
      </div>
    </section>
  );
}
