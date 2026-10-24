/**
 * The landing for visitors who are not signed in (App.tsx shows it on / to them only): Retro Web 90s × Windows 98
 * × cyberpunk. Loaded on its own (React.lazy), so the console's pages never carry it. Its CSS is scoped to .rl.
 */
import "@fontsource/press-start-2p/400.css";
import "@fontsource/vt323/400.css";
import "./landing.css";

import { useEffect } from "react";
import { Link } from "react-router-dom";

import DesktopSection from "./desktop/DesktopSection";
import { EasterEggs } from "./EasterEggs";
import { FxProvider, useFx } from "./fx";
import HeroSection from "./HeroSection";
import { ModuleDialogProvider } from "./ModuleDialog";
import { ParticleLayer } from "./particles";
import RetroBackground from "./RetroBackground";
import RetroFooter from "./RetroFooter";
import RetroNavigation from "./RetroNavigation";
import { FeatureUniverse, LiveTerminal, PixelGallery, RetroMarquee, SystemStatistics } from "./sections";

function Page() {
  const fx = useFx();
  useEffect(() => {
    const before = document.title;
    document.title = "PBNIFY.EXE — welcome, operator";
    return () => void (document.title = before);
  }, []);
  // the scroll as a CSS variable (one passive listener, one write a frame): parallax and rotation read it
  useEffect(() => {
    if (!fx.loops) return void document.documentElement.style.removeProperty("--rl-sy");
    let frame = 0;
    const on = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => document.documentElement.style.setProperty("--rl-sy", String(scrollY)));
    };
    on();
    addEventListener("scroll", on, { passive: true });
    return () => {
      removeEventListener("scroll", on);
      cancelAnimationFrame(frame);
      document.documentElement.style.removeProperty("--rl-sy");
    };
  }, [fx.loops]);
  return (
    <div className="rl" data-fx={fx.level} data-lite={fx.lite || undefined}>
      <a className="rl-skip" href="#modules">
        Skip to the modules
      </a>
      <Link to="/login" className="rl-btn rl-login">
        <span aria-hidden>🔑</span> LOGIN
      </Link>
      <RetroBackground />
      <ParticleLayer>
        <EasterEggs>
          <ModuleDialogProvider>
            <main className="rl-main">
              <HeroSection />
              <RetroMarquee />
              <DesktopSection />
              <FeatureUniverse />
              <LiveTerminal />
              <PixelGallery />
              <SystemStatistics />
            </main>
            <RetroFooter />
            <RetroNavigation />
          </ModuleDialogProvider>
        </EasterEggs>
      </ParticleLayer>
    </div>
  );
}

export default function LandingPage() {
  return (
    <FxProvider>
      <Page />
    </FxProvider>
  );
}
