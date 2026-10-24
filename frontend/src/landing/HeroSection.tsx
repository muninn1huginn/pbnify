/** The first screen: the logo, the title typed out, the two ways in. */
import { useRef } from "react";

import GlitchLogo from "./GlitchLogo";
import { useFx } from "./fx";
import { useInView, useTypewriter } from "./hooks";
import { RetroButton } from "./ui";

const TITLE = ["WELCOME TO PBNIFY.NET", "YOUR WEBSITE CONTROL SYSTEM IS ONLINE"];

export default function HeroSection() {
  const fx = useFx();
  const el = useRef<HTMLElement>(null);
  const seen = useInView(el, { once: true });
  const { shown, current } = useTypewriter(TITLE, { active: seen, instant: !fx.motion, speed: 55, pause: 400 });
  return (
    <section ref={el} className="rl-hero" id="top">
      <div className="rl-online">
        <span className="pb-live-dot" aria-hidden /> ALL SYSTEMS ONLINE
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
