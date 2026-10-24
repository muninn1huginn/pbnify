/** What the desktop's windows show: the system (demo), the modules, about, a demo terminal, a download that never ends. */
import { useEffect, useRef, useState, type FormEvent } from "react";

import { useFx } from "../fx";
import { useInView, useRaf } from "../hooks";
import { useModuleDialog } from "../ModuleDialog";
import { MODULES } from "../modules";
import { Sprite } from "../sprites";
import { Progress } from "../win98";

export const VERSION = "1";

export function SystemWindow() {
  const fx = useFx();
  const el = useRef<HTMLDivElement>(null);
  const seen = useInView(el);
  const [bars, setBars] = useState({ cpu: 0.42, mem: 0.64, neon: 0.97, flux: 0.3 });
  const [up, setUp] = useState(0);
  const acc = useRef(0);
  useRaf((dt) => {
    acc.current += dt;
    if (acc.current < 0.4) return; // a few steps a second: a meter, not a strobe
    acc.current = 0;
    setBars((b) => ({
      cpu: Math.min(0.98, Math.max(0.05, b.cpu + (Math.random() - 0.5) * 0.2)),
      mem: Math.min(0.95, Math.max(0.4, b.mem + (Math.random() - 0.5) * 0.06)),
      neon: 0.9 + Math.random() * 0.1,
      flux: Math.min(1, Math.max(0, b.flux + (Math.random() - 0.5) * 0.3)),
    }));
    setUp((u) => u + 0.4);
  }, fx.loops && seen);
  const rows: [string, number][] = [
    ["CPU", bars.cpu],
    ["MEMORY", bars.mem],
    ["NEON", bars.neon],
    ["FLUX", bars.flux],
  ];
  return (
    <div ref={el} className="rl-sys">
      <p className="rl-demo-tag">DEMO VALUES</p>
      {rows.map(([name, v]) => (
        <div key={name} className="rl-sys-row">
          <span>{name}</span>
          <Progress value={v} label={`${name} (demo)`} />
          <span className="rl-sys-num">{Math.round(v * 100)}%</span>
        </div>
      ))}
      <ul className="rl-leds">
        {["MODULES", "QUEUE", "DEPLOY", "MONITOR"].map((n, i) => (
          <li key={n}>
            <span className="rl-led fx-loop" style={{ animationDelay: `${i * 0.35}s` }} aria-hidden />
            {n}: OK
          </li>
        ))}
      </ul>
      <p className="rl-sys-up">UPTIME (THIS PAGE): {Math.floor(up)}s</p>
    </div>
  );
}

export function ModulesWindow() {
  const open = useModuleDialog();
  return (
    <div className="rl-explorer">
      <div className="rl-explorer-bar">
        <span>Address</span>
        <span className="rl-explorer-path">C:\PBNIFY\MODULES</span>
      </div>
      <ul className="rl-explorer-grid">
        {MODULES.map((m) => (
          <li key={m.id}>
            <button type="button" onClick={() => open(m)} title={m.blurb}>
              <Sprite name={m.shape} size={32} />
              <span>{m.exe}</span>
            </button>
          </li>
        ))}
      </ul>
      <p className="rl-explorer-status">{MODULES.length} object(s)</p>
    </div>
  );
}

export function AboutWindow() {
  return (
    <div className="rl-about">
      <h3 className="rl-about-head">One console for a whole network of websites.</h3>
      <p className="rl-about-lead">
        From a bare domain name to a live, secured, indexed site — and everything after it — without a terminal, a spreadsheet or a
        dozen tabs.
      </p>
      <ul className="rl-about-list">
        <li>
          <b>Launch.</b> Buy the domain, set up DNS, pick a server and go live over HTTPS — one job, nine checked steps.
        </li>
        <li>
          <b>Build.</b> Write a brand-new site with AI, or bring an old one back from the Web Archive, page by page.
        </li>
        <li>
          <b>Grow.</b> Publish fresh articles on a schedule, place links, keep every redirect clean.
        </li>
        <li>
          <b>Watch.</b> Uptime, certificates, indexing and costs — with an alert before anyone else notices.
        </li>
      </ul>
      <p className="rl-about-foot">
        Every step is logged and safe to retry; deploys put the last good config back when something fails.
      </p>
    </div>
  );
}

const BANNER = [
  "  ____  ____  _   _ _  __",
  " |  _ \\| __ )| \\ | (_)/ _|_   _",
  " | |_) |  _ \\|  \\| | | |_| | | |",
  " |  __/| |_) | |\\  | |  _| |_| |",
  " |_|   |____/|_| \\_|_|_|  \\__, |",
  "                          |___/",
];

const HELP = ["help      this list", "status    the system", "modules   what PBNify runs", "about     who is this", "date      the time here", "clear     a clean screen", "matrix    try it"];

/** A make-believe shell: a few fixed answers, nothing is ever run. */
function answer(cmd: string): string[] | "clear" {
  const [name] = cmd.trim().toLowerCase().split(/\s+/);
  switch (name) {
    case "":
      return [];
    case "help":
      return HELP;
    case "status":
      return ["SYSTEM ......... ONLINE", "NEON ........... 97%", "COFFEE ......... LOW"];
    case "modules":
      return MODULES.map((m) => `${m.exe.padEnd(13)} ${m.name}`);
    case "about":
      return ["PBNify: one console for a network of websites."];
    case "date":
      return [new Date().toString()];
    case "clear":
    case "cls":
      return "clear";
    case "matrix":
      return Array.from({ length: 6 }, () => Array.from({ length: 34 }, () => (Math.random() > 0.5 ? "1" : "0")).join(""));
    case "sudo":
      return ["Permission denied. Nice try, OPERATOR."];
    case "exit":
      return ["There is no escape from the chaotic internet."];
    default:
      return [`'${name}' is not recognized as an internal or external command. Type help.`];
  }
}

export function TerminalWindow() {
  const [lines, setLines] = useState<string[]>([...BANNER, "", "PBNIFY.NET shell", "Type help and press Enter.", ""]);
  const [input, setInput] = useState("");
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight });
  }, [lines]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const out = answer(input);
    setLines((l) => (out === "clear" ? [...BANNER, ""] : [...BANNER, ...[...l.slice(BANNER.length), `C:\\PBNIFY> ${input}`, ...out].slice(-80)]));
    setInput("");
  };
  return (
    <div className="rl-term-win" onClick={() => box.current?.querySelector("input")?.focus()}>
      <div ref={box} className="rl-term-out">
        {lines.map((l, i) => (
          <div key={i}>{l || " "}</div>
        ))}
        <form onSubmit={submit} className="rl-term-line">
          <label htmlFor="rl-term-in">C:\PBNIFY&gt;</label>
          <input id="rl-term-in" value={input} onChange={(e) => setInput(e.target.value.slice(0, 60))} autoComplete="off" spellCheck={false} aria-label="Demo terminal command" />
        </form>
      </div>
    </div>
  );
}

// True things about PBNify, told as what it does for its users (not how it is built).
const FACTS = [
  "One console replaces a dozen tabs: domains, DNS, servers and sites live in one place.",
  "A site can go from a bare domain name to live HTTPS without leaving the console.",
  "Old sites can be brought back from the Web Archive instead of being rebuilt from scratch.",
  "AI can write a whole new site, and a person approves it before it goes live.",
  "If something fails halfway, it can simply be run again: nothing is paid for twice.",
  "The sites are watched around the clock, so a problem is seen before visitors see it.",
  "Every action is logged: who did what, and when.",
  "Signing in takes a second factor: a code from your phone, not just a password.",
];

export function DownloadWindow() {
  const fx = useFx();
  const el = useRef<HTMLDivElement>(null);
  const seen = useInView(el);
  const [p, setP] = useState(0.2);
  const [n, setN] = useState(0);
  const exact = useRef(p);
  const next = () => (setN((k) => (k + 1) % FACTS.length), setP(0), (exact.current = 0));
  useRaf((dt) => {
    exact.current += dt * 0.1; // about ten seconds a fact: time to read it
    if (exact.current >= 1) {
      exact.current = 0;
      setN((k) => (k + 1) % FACTS.length);
      setP(0);
    } else if (Math.round(exact.current * 100) !== Math.round(p * 100)) setP(exact.current); // a render per percent, not per frame
  }, fx.motion && seen);
  return (
    <div ref={el} className="rl-dl">
      <p className="rl-dl-kicker">Did you know?</p>
      <p className="rl-dl-fact" key={n} aria-live="polite">
        {FACTS[n]}
      </p>
      <Progress value={p} label="Until the next fact" />
      <div className="rl-dl-foot">
        <span>
          Fact {n + 1} of {FACTS.length}
        </span>
        <button type="button" className="rl-btn" onClick={next}>
          Next fact ▶
        </button>
      </div>
    </div>
  );
}
