/** Small parts the sections share: the magnetic Windows button, the scroll reveal, the section title. */
import { useRef, type ButtonHTMLAttributes, type CSSProperties, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { useFx } from "./fx";
import { useInView } from "./hooks";

/** A Windows 98 button that leans towards the pointer (FULL, a mouse). `to`: a link of the app. */
export function RetroButton({ to, big, className = "", children, ...rest }: { to?: string; big?: boolean } & ButtonHTMLAttributes<HTMLButtonElement>) {
  const fx = useFx();
  const el = useRef<HTMLElement>(null);
  const pull = (e: React.PointerEvent) => {
    if (!fx.loops || fx.lite || e.pointerType !== "mouse" || !el.current) return;
    const r = el.current.getBoundingClientRect();
    el.current.style.setProperty("--mx", `${(e.clientX - r.left - r.width / 2) * 0.25}px`);
    el.current.style.setProperty("--my", `${(e.clientY - r.top - r.height / 2) * 0.35}px`);
  };
  const release = () => {
    el.current?.style.setProperty("--mx", "0px");
    el.current?.style.setProperty("--my", "0px");
  };
  const cls = `rl-btn rl-magnet${big ? " rl-btn-big" : ""} ${className}`;
  if (to)
    return (
      <Link ref={el as React.Ref<HTMLAnchorElement>} to={to} className={cls} onPointerMove={pull} onPointerLeave={release}>
        {children}
      </Link>
    );
  return (
    <button ref={el as React.Ref<HTMLButtonElement>} type="button" className={cls} onPointerMove={pull} onPointerLeave={release} {...rest}>
      {children}
    </button>
  );
}

/** Its children slide in once they are scrolled to; with FX off they are simply there. */
export function Reveal({ children, className = "", as: Tag = "div", style }: { children: ReactNode; className?: string; as?: "div" | "section"; style?: CSSProperties }) {
  const fx = useFx();
  const el = useRef<HTMLDivElement>(null);
  const seen = useInView(el, { once: true, margin: "0px 0px -10% 0px" });
  return (
    <Tag ref={el} className={`rl-reveal${seen || !fx.motion ? " is-in" : ""} ${className}`} style={style}>
      {children}
    </Tag>
  );
}

/** A section's title: its letters revealed one after another, glitching once in. */
export function SectionTitle({ kicker, children }: { kicker: string; children: string }) {
  return (
    <Reveal className="rl-section-head">
      <p className="rl-kicker">{kicker}</p>
      <h2 className="rl-section-title" aria-label={children}>
        {[...children].map((ch, i) => (
          <span key={i} aria-hidden style={{ "--i": i } as CSSProperties}>
            {ch === " " ? "\u00a0" : ch}
          </span>
        ))}
      </h2>
    </Reveal>
  );
}
