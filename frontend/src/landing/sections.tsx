/** The landing's other sections: the Module Universe, the boot terminal, the marquees. */
import { useEffect, useRef, useState, type CSSProperties } from "react";

import { useFx } from "./fx";
import { useInView, useTypewriter } from "./hooks";
import { useModuleDialog } from "./ModuleDialog";
import { MODULES } from "./modules";
import { useParticles } from "./particles";
import { Sprite } from "./sprites";
import { Reveal, RetroButton, SectionTitle } from "./ui";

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

// A launch as PBNify runs it: the launch_site job's nine steps (apps/pipeline/launch.py) in its log's words, for
// pbnify.net. A replay: nothing runs, the address is a documentation one (203.0.113.0/24).
const BOOT = [
  "$ pbnify launch pbnify.net",
  "> job #1042 launch_site · pbnify.net · queued",
  "[1/9] validate ........ brand approved, release r7 approved",
  "[2/9] register_domain . pbnify.net registered (purchase approved)",
  "[3/9] setup_dns_zone .. zone created, nameservers set at the registrar",
  "[4/9] assign_server ... node-eu-01 (203.0.113.10): room for the site",
  "[5/9] prepare_server .. ansible: hardened, caddy ready",
  "[6/9] dns_records ..... @ A 203.0.113.10 · www CNAME pbnify.net",
  "[7/9] build_and_upload  release r7 built and uploaded to the node",
  "[8/9] activate ........ caddy snippet validated, reloaded",
  "[9/9] health_check .... https://pbnify.net → 200, certificate valid",
  "> job #1042 succeeded in 3m 12s",
  "> PBNIFY.NET IS LIVE ●",
];

function tone(line: string) {
  if (line.startsWith("$")) return "is-warn";
  if (line.startsWith("[")) return "is-ok";
  if (line.includes("LIVE") || line.includes("succeeded")) return "is-hot";
  return "";
}

export function LiveTerminal() {
  const fx = useFx();
  const el = useRef<HTMLDivElement>(null);
  const out = useRef<HTMLDivElement>(null);
  const seen = useInView(el, { once: true, margin: "0px 0px -20% 0px" });
  const [run, setRun] = useState(0);
  const { shown, done, current } = useTypewriter(BOOT, { active: seen, instant: !fx.motion, speed: 14, pause: 420, key: run });
  const typed = shown.filter((l) => l !== null).join("").length;
  useEffect(() => {
    out.current?.scrollTo({ top: out.current.scrollHeight }); // the terminal's own scroll, never the page's
  }, [typed]);
  return (
    <section className="rl-section" id="terminal">
      <SectionTitle kicker="~/jobs/launch_site · pbnify.net">LIVE TERMINAL</SectionTitle>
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
          ↻ Launch again
        </RetroButton>
        <span className="rl-demo-tag">A REPLAY OF A LAUNCH — NOTHING RUNS</span>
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
