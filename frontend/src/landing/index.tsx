/**
 * The landing for visitors who are not signed in (App.tsx shows it on / to them only): a retro desktop in the
 * app's own look (the sign-in page's green space, the globe mark, glass panels). Loaded on its own (React.lazy), so the console's pages never carry it. Its CSS is scoped to .rl.
 */
import "@fontsource/vt323/400.css";
import "./landing.css";

import { useEffect } from "react";

import { CURSORS } from "./cursor";
import DesktopSection from "./desktop/DesktopSection";
import { EasterEggs } from "./EasterEggs";
import { FxProvider, useFx } from "./fx";
import HeroSection from "./HeroSection";
import { ModuleDialogProvider } from "./ModuleDialog";
import { ParticleLayer } from "./particles";
import RetroBackground from "./RetroBackground";
import RetroFooter from "./RetroFooter";
import RetroNavigation from "./RetroNavigation";
import { FeatureUniverse, LiveTerminal, RetroMarquee } from "./sections";

function Page() {
  const fx = useFx();
  useEffect(() => {
    const before = document.title;
    document.title = "PBNIFY.NET — welcome, operator";
    return () => void (document.title = before);
  }, []);
  return (
    <div className="rl" data-fx={fx.level} data-lite={fx.lite || undefined} style={CURSORS}>
      <a className="rl-skip" href="#modules">
        Skip to the modules
      </a>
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
