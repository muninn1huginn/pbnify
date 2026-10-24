/** The landing's other sections: the Module Universe, the boot terminal, the marquees, the gallery, the statistics. */
import { useEffect, useRef, useState, type CSSProperties } from "react";

import { useFx } from "./fx";
import { useCountUp, useInView, useTypewriter } from "./hooks";
import { useModuleDialog } from "./ModuleDialog";
import { MODULES } from "./modules";
import { useParticles } from "./particles";
import { Sprite, type SpriteName } from "./sprites";
import { Reveal, RetroButton, SectionTitle } from "./ui";
import { Win98Window } from "./win98";

// --- the Module Universe -------------------------------------------------------------------------------------

// each module's spot in the universe (desktop): % from the left, px from the top, a tilt, how it floats
const SPOTS: [number, number, number][] = [
  [4, 30, -8], [24, 0, 6], [44, 50, -4], [66, 10, 9], [84, 60, -10],
  [8, 250, 7], [28, 300, -6], [50, 260, 5], [70, 290, -7], [88, 230, 4],
]; // prettier-ignore

export function FeatureUniverse() {
  const open = useModuleDialog();
  const { burst } = useParticles();
  return (
    <section className="rl-section" id="modules">
      <SectionTitle kicker="C:\PBNIFY\MODULES\*.*">MODULE UNIVERSE</SectionTitle>
      <p className="rl-lead">Ten modules, one console. Point at one, click it for what it does.</p>
      <ul className="rl-universe">
        {MODULES.map((m, i) => {
          const [x, y, r] = SPOTS[i % SPOTS.length];
          return (
            <li key={m.id} className="rl-orbit" style={{ "--x": `${x}%`, "--y": `${y}px`, "--r": `${r}deg`, "--d": `${-i * 0.9}s` } as CSSProperties}>
              <Reveal className="rl-object-wrap" style={{ "--i": i } as CSSProperties}>
                <button
                  type="button"
                  className={`rl-object rl-object-${m.shape}`}
                  onClick={(e) => {
                    const b = e.currentTarget.getBoundingClientRect();
                    burst(b.left + b.width / 2, b.top + b.height / 2, 30);
                    open(m);
                  }}
                  aria-describedby={`rl-tip-${m.id}`}
                >
                  <Sprite name={m.shape} size={72} />
                  <span className="rl-object-name">{m.exe}</span>
                </button>
                <span className="rl-tip" role="tooltip" id={`rl-tip-${m.id}`}>
                  {m.name}: {m.blurb}
                </span>
              </Reveal>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// --- the boot terminal ---------------------------------------------------------------------------------------

const BOOT = [
  "> INITIALIZING PBNIFY...",
  "> LOADING MODULES... [##########] 100%",
  "> CONNECTING SYSTEM COMPONENTS...",
  "> AI GENERATOR READY",
  "> PUBLISHING ENGINE READY",
  "> DEPLOYMENT ENGINE READY",
  "> REDIRECT MANAGER READY",
  "> SYSTEM ONLINE",
  "> WELCOME, OPERATOR_",
];

function tone(line: string) {
  if (line.includes("READY")) return "is-ok";
  if (line.includes("ONLINE") || line.includes("WELCOME")) return "is-hot";
  if (line.includes("[")) return "is-warn";
  return "";
}

export function LiveTerminal() {
  const fx = useFx();
  const el = useRef<HTMLDivElement>(null);
  const out = useRef<HTMLDivElement>(null);
  const seen = useInView(el, { once: true, margin: "0px 0px -20% 0px" });
  const [run, setRun] = useState(0);
  const { shown, done, current } = useTypewriter(BOOT, { active: seen, instant: !fx.motion, speed: 22, pause: 320, key: run });
  const typed = shown.filter((l) => l !== null).join("").length;
  useEffect(() => {
    out.current?.scrollTo({ top: out.current.scrollHeight }); // the terminal's own scroll, never the page's
  }, [typed]);
  return (
    <section className="rl-section" id="terminal">
      <SectionTitle kicker="C:\> BOOT.LOG">LIVE TERMINAL</SectionTitle>
      <div ref={el} className={`rl-crt${run ? " is-restart" : ""}`} key={run}>
        <div className="rl-crt-glass">
          <div ref={out} className="rl-crt-out" aria-live="off">
            {shown.map((l, i) =>
              l === null ? null : (
                <div key={i} className={`rl-crt-line ${tone(BOOT[i])}`}>
                  {l}
                  {i === current && <span className="rl-caret">█</span>}
                </div>
              ),
            )}
          </div>
        </div>
      </div>
      <div className="rl-crt-actions">
        <RetroButton onClick={() => setRun((n) => n + 1)} disabled={!done && fx.motion}>
          ↻ Restart sequence
        </RetroButton>
        <span className="rl-demo-tag">VISUAL ONLY — NO COMMAND IS RUN</span>
      </div>
    </section>
  );
}

// --- marquees ------------------------------------------------------------------------------------------------

const MARQUEE = "★ PBNIFY ★ SYSTEM ONLINE ★ BUILD ★ GENERATE ★ DEPLOY ★ AUTOMATE ";

export function RetroMarquee() {
  return (
    <div className="rl-marquees" aria-hidden>
      {[
        { cls: "", speed: 38 },
        { cls: " is-reverse", speed: 26 },
        { cls: " is-slow", speed: 60 },
      ].map((row, i) => (
        <div key={i} className={`rl-marquee${row.cls}`} style={{ "--speed": `${row.speed}s` } as CSSProperties}>
          <div className="rl-marquee-track fx-loop">
            <span>{MARQUEE.repeat(4)}</span>
            <span>{MARQUEE.repeat(4)}</span>
          </div>
        </div>
      ))}
    </div>
  );
}

// --- the gallery ---------------------------------------------------------------------------------------------

const GALLERY: { name: SpriteName; label: string; motion: string }[] = [
  { name: "floppy", label: "3½\" floppy (click it)", motion: "bob" },
  { name: "crt", label: "CRT monitor", motion: "tilt" },
  { name: "cd", label: "CD-ROM", motion: "spin" },
  { name: "pc", label: "Pixel PC", motion: "bob" },
  { name: "star", label: "Blinking star", motion: "blink" },
  { name: "mail", label: "You've got mail", motion: "tilt" },
  { name: "cursor", label: "The cursor", motion: "bob" },
  { name: "star", label: "Another star", motion: "blink" },
];

export function PixelGallery() {
  const { burst } = useParticles();
  const [inserted, setInserted] = useState(0);
  return (
    <section className="rl-section" id="gallery">
      <SectionTitle kicker="C:\MY DOCUMENTS\ART">PIXEL ART GALLERY</SectionTitle>
      <ul className="rl-gallery">
        {GALLERY.map((g, i) => (
          <li key={i}>
            <Reveal style={{ "--i": i } as CSSProperties}>
              {g.name === "floppy" ? (
                <button
                  type="button"
                  className="rl-frame rl-frame-btn"
                  onClick={(e) => {
                    const b = e.currentTarget.getBoundingClientRect();
                    burst(b.left + b.width / 2, b.top + b.height / 2, 70, ["#0000FF", "#00FFFF", "#FFFFFF", "#C0C0C0"]);
                    setInserted((n) => n + 1);
                  }}
                  aria-label="Insert the floppy disk"
                >
                  <span key={inserted} className={`rl-art ${inserted ? "is-insert" : `is-${g.motion}`}`}>
                    <Sprite name={g.name} size={88} />
                  </span>
                  <span className="rl-frame-label">{inserted ? `A:\\ READING… (${inserted})` : g.label}</span>
                </button>
              ) : (
                <figure className="rl-frame">
                  <span className={`rl-art is-${g.motion} fx-loop`} style={{ animationDelay: `${-i * 0.4}s` }}>
                    <Sprite name={g.name} size={88} />
                  </span>
                  <figcaption className="rl-frame-label">{g.label}</figcaption>
                </figure>
              )}
            </Reveal>
          </li>
        ))}
      </ul>
    </section>
  );
}

// --- statistics (demo) ---------------------------------------------------------------------------------------

const STATS = [
  { label: "PAGES GENERATED", value: 48213, suffix: "" },
  { label: "DEPLOYS TODAY", value: 1337, suffix: "" },
  { label: "NEON EMITTED", value: 9001, suffix: " lm" },
  { label: "REDIRECTS SERVED", value: 640, suffix: "K" },
];

function Stat({ s, active, instant }: { s: (typeof STATS)[number]; active: boolean; instant: boolean }) {
  const v = useCountUp(s.value, { active, instant });
  return (
    <div className="rl-stat">
      <span className="rl-stat-num">
        {v.toLocaleString("en-US")}
        {s.suffix}
      </span>
      <span className="rl-stat-label">{s.label}</span>
    </div>
  );
}

const SPARK = [3, 7, 4, 9, 6, 12, 8, 14, 10, 16, 13, 18];

export function SystemStatistics() {
  const fx = useFx();
  const el = useRef<HTMLDivElement>(null);
  const seen = useInView(el, { once: true });
  const path = SPARK.map((v, i) => `${i === 0 ? "M" : "L"}${(i / (SPARK.length - 1)) * 200},${60 - v * 3}`).join(" ");
  return (
    <section className="rl-section" id="stats">
      <SectionTitle kicker="C:\> STATS.EXE /DEMO">SYSTEM STATISTICS</SectionTitle>
      <div ref={el}>
        <Win98Window title="STATS.EXE — demo data" icon="📊" className="rl-stats-win">
          <p className="rl-demo-tag">DEMO — NOT THE PLATFORM'S REAL NUMBERS</p>
          <div className="rl-stats">
            {STATS.map((s) => (
              <Stat key={s.label} s={s} active={seen} instant={!fx.motion} />
            ))}
          </div>
          <div className="rl-stats-graphs">
            <svg viewBox="0 0 200 64" className={`rl-spark${seen ? " is-in" : ""}`} aria-label="Demo trend line" role="img">
              <path d={path} pathLength={1} />
            </svg>
            <div className="rl-eq" aria-hidden>
              {Array.from({ length: 12 }, (_, i) => (
                <span key={i} className="fx-loop" style={{ animationDelay: `${-i * 0.13}s` }} />
              ))}
            </div>
          </div>
        </Win98Window>
      </div>
    </section>
  );
}
