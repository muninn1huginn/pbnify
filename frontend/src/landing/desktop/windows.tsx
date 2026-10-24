/** What the desktop's windows show: the system (demo), the modules, about, a demo terminal, a download that never ends. */
import { useEffect, useRef, useState, type FormEvent } from "react";

import { useFx } from "../fx";
import { useInView, useRaf } from "../hooks";
import { useModuleDialog } from "../ModuleDialog";
import { MODULES } from "../modules";
import { Sprite } from "../sprites";
import { Progress } from "../win98";

export const VERSION = "98.SE";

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
      <pre className="rl-ascii" aria-hidden>{`  ____  ____  _   _ _  __
 |  _ \\| __ )| \\ | (_)/ _|_   _
 | |_) |  _ \\|  \\| | | |_| | | |
 |  __/| |_) | |\\  | |  _| |_| |
 |_|   |____/|_| \\_|_|_|  \\__, |
                          |___/`}</pre>
      <p>
        <b>PBNify</b> runs a network of websites from one console: it buys the domains, builds or restores the sites, deploys them to
        servers, publishes on them, watches them and keeps their redirects and links in order.
      </p>
      <p className="rl-about-ver">VERSION {VERSION} · BUILT FOR OPERATORS</p>
    </div>
  );
}

const HELP = ["help      this list", "status    the system (demo)", "modules   what PBNify runs", "about     who is this", "date      the time here", "clear     a clean screen", "matrix    try it"];

/** A make-believe shell: a few fixed answers, nothing is ever run. */
function answer(cmd: string): string[] | "clear" {
  const [name] = cmd.trim().toLowerCase().split(/\s+/);
  switch (name) {
    case "":
      return [];
    case "help":
      return HELP;
    case "status":
      return ["SYSTEM ......... ONLINE", "NEON ........... 97%", "COFFEE ......... LOW", "(demo values)"];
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
      return ["Nice try, OPERATOR. This terminal is decorative."];
    case "exit":
      return ["There is no escape from the chaotic internet."];
    default:
      return [`'${name}' is not recognized as an internal or external command. Type help.`];
  }
}

export function TerminalWindow() {
  const [lines, setLines] = useState<string[]>(["PBNIFY DOS 98 [demo shell — nothing runs]", "Type help and press Enter.", ""]);
  const [input, setInput] = useState("");
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight });
  }, [lines]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const out = answer(input);
    setLines((l) => (out === "clear" ? [] : [...l, `C:\\PBNIFY> ${input}`, ...out].slice(-80)));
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

const FILES = ["NEON.DLL", "GLITCH.VXD", "MODULES.CAB", "PIXELS.DAT", "CHAOS.SYS", "Y2K.PATCH"];
const ETAS = ["2 minutes", "3 hours", "4 seconds", "1 week", "almost there", "∞"];

export function DownloadWindow() {
  const fx = useFx();
  const el = useRef<HTMLDivElement>(null);
  const seen = useInView(el);
  const [p, setP] = useState(0.37);
  const [n, setN] = useState(0);
  useRaf((dt) => {
    setP((v) => {
      const next = v + dt * (0.08 + Math.random() * 0.25);
      if (next >= 1) {
        setN((k) => k + 1);
        return 0;
      }
      return next;
    });
  }, fx.motion && seen);
  return (
    <div ref={el} className="rl-dl">
      <div className="rl-dl-anim" aria-hidden>
        <span>📁</span>
        <span className="rl-dl-paper fx-loop">📄</span>
        <span>🖥</span>
      </div>
      <p>
        Copying <b>{FILES[n % FILES.length]}</b> to C:\PBNIFY
      </p>
      <Progress value={p} label="Decorative download" />
      <p className="rl-dl-eta">Estimated time left: {ETAS[n % ETAS.length]}</p>
      <p className="rl-demo-tag">DECORATIVE — NOTHING IS DOWNLOADED</p>
    </div>
  );
}
