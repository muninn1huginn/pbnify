import { useEffect, useId, useRef, useState } from "react";

export const brandAsset = (name: string) => `${import.meta.env.BASE_URL}brand/${name}`;

/** The logo's globe with its ring, drawn in SVG so it can move: meridians turn, a satellite orbits. */
export function BrandMark({ size = 120, animated = true }: { size?: number; animated?: boolean }) {
  const id = useId().replace(/:/g, "");
  const meridians = [0, -2, -4, -6];
  return (
    <svg className="pb-mark" width={size} height={size} viewBox="0 0 200 200" role="img" aria-label="Pbonica">
      <defs>
        <radialGradient id={`sphere${id}`} cx="38%" cy="32%" r="75%">
          <stop offset="0%" stopColor="#6fe7aa" />
          <stop offset="45%" stopColor="#2f9b68" />
          <stop offset="100%" stopColor="#0d3424" />
        </radialGradient>
        <linearGradient id={`ring${id}`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#8af5bf" />
          <stop offset="100%" stopColor="#25885a" />
        </linearGradient>
        <clipPath id={`clip${id}`}>
          <circle cx="104" cy="88" r="58" />
        </clipPath>
        <filter id={`glow${id}`} x="-50%" y="-50%" width="200%" height="200%">
          <feGaussianBlur stdDeviation="4" result="b" />
          <feMerge>
            <feMergeNode in="b" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
        <path id={`orbit${id}`} d="M 12,122 A 94,26 -18 1,1 196,62 A 94,26 -18 1,1 12,122" />
      </defs>
      <g className={animated ? "pb-float" : undefined}>
        {/* back half of the ring, behind the globe */}
        <ellipse cx="104" cy="92" rx="94" ry="26" transform="rotate(-18 104 92)" fill="none" stroke={`url(#ring${id})`} strokeWidth="9" opacity="0.45" />
        {/* the P's stem */}
        <rect x="78" y="128" width="30" height="44" rx="8" fill={`url(#ring${id})`} />
        <circle cx="104" cy="88" r="58" fill={`url(#sphere${id})`} />
        <g clipPath={`url(#clip${id})`} stroke="#c9ffe3" strokeOpacity="0.55" strokeWidth="3" fill="none">
          {[-36, -12, 12, 36].map((dy) => (
            <ellipse key={dy} cx="104" cy={88 + dy} rx={Math.sqrt(58 * 58 - dy * dy)} ry={Math.abs(dy) / 6 + 2} />
          ))}
          {meridians.map((delay, i) => (
            <ellipse
              key={i}
              className={animated ? "pb-meridian" : undefined}
              style={{ animationDelay: `${delay}s` }}
              cx="104"
              cy="88"
              rx={[58, 40, 20, 4][i]}
              ry="58"
            />
          ))}
        </g>
        {/* the dark crescent on the right of the logo's globe */}
        <path d="M 120,32 A 58,58 0 0,1 120,144 A 70,58 0 0,0 120,32 Z" fill="#0b2a1d" opacity="0.35" />
        <circle className={animated ? "pb-glint" : undefined} cx="78" cy="70" r="7" fill="#c9ffe3" opacity="0.8" filter={`url(#glow${id})`} />
        {/* front half of the ring, over the globe */}
        <path d="M 12,122 A 94,26 -18 0,0 196,62" transform="translate(0 0)" fill="none" stroke={`url(#ring${id})`} strokeWidth="9" strokeLinecap="round" />
        <path className={animated ? "pb-ring-glow" : undefined} d="M 12,122 A 94,26 -18 0,0 196,62" fill="none" stroke="#b6ffd8" strokeWidth="2" strokeLinecap="round" opacity="0.5" />
        {animated && (
          <circle r="5" fill="#e6fff1" filter={`url(#glow${id})`}>
            <animateMotion dur="7s" repeatCount="indefinite" rotate="auto">
              <mpath href={`#orbit${id}`} />
            </animateMotion>
          </circle>
        )}
      </g>
    </svg>
  );
}

export function Wordmark({ size = 22 }: { size?: number }) {
  return (
    <span className="pb-word" style={{ fontSize: size }}>
      <span className="pb-word-a">pbo</span>
      <span className="pb-word-b">nica</span>
    </span>
  );
}

/** Stars at fixed pseudo-random spots (stable across renders), twinkling out of phase. */
export function Stars({ count = 60 }: { count?: number }) {
  const stars = Array.from({ length: count }, (_, i) => {
    const r = (n: number) => ((Math.sin(i * 12.9898 + n * 78.233) * 43758.5453) % 1 + 1) % 1;
    return { left: `${r(1) * 100}%`, top: `${r(2) * 100}%`, delay: `${-r(3) * 4}s`, scale: 0.6 + r(4) * 1.2 };
  });
  return (
    <>
      {stars.map((s, i) => (
        <span key={i} className="pb-star" style={{ left: s.left, top: s.top, animationDelay: s.delay, transform: `scale(${s.scale})` }} />
      ))}
    </>
  );
}

export function Orbits() {
  return (
    <>
      <div className="pb-orbit pb-orbit-spin" style={{ width: "140vmax", height: "46vmax" }}>
        <i />
      </div>
      <div className="pb-orbit pb-orbit-spin pb-rev" style={{ width: "95vmax", height: "30vmax" }}>
        <i />
      </div>
      <div className="pb-orbit" style={{ width: "60vmax", height: "19vmax", borderStyle: "dashed", opacity: 0.6 }} />
    </>
  );
}

/** Counts up to the number at the start of the value ("98.5%", "142 ms", 7) once it is on screen. */
export function CountUp({ value, duration = 900 }: { value: string | number; duration?: number }) {
  const text = String(value);
  const m = text.match(/^(-?\d+(?:\.\d+)?)(.*)$/);
  const target = m ? parseFloat(m[1]) : NaN;
  const decimals = m && m[1].includes(".") ? m[1].split(".")[1].length : 0;
  const [shown, setShown] = useState(Number.isNaN(target) ? text : `${(0).toFixed(decimals)}${m?.[2] ?? ""}`);
  const raf = useRef(0);
  useEffect(() => {
    if (Number.isNaN(target) || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      setShown(text);
      return;
    }
    const start = performance.now();
    const tick = (now: number) => {
      const t = Math.min((now - start) / duration, 1);
      const eased = 1 - (1 - t) ** 3;
      setShown(`${(target * eased).toFixed(decimals)}${m?.[2] ?? ""}`);
      if (t < 1) raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return <>{shown}</>;
}
