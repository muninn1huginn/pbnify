import { useEffect, useId, useRef, useState } from "react";

export const brandAsset = (name: string) => `${import.meta.env.BASE_URL}brand/${name}`;

/** The logo: a P whose bowl is a globe with a ring. Drawn in SVG so it can move: meridians turn, a satellite
 * orbits. The stem runs the full height on the left and the globe sits on its top as the bowl, so the letter
 * reads even at favicon size. */
export function BrandMark({ size = 120, animated = true }: { size?: number; animated?: boolean }) {
  const id = useId().replace(/:/g, "");
  const meridians = [0, -2, -4, -6];
  const [cx, cy, r] = [110, 80, 58]; // the bowl
  const ring = "M 28.2,110.6 A 86,22 -18 0,0 191.8,57.4"; // front half of the orbit
  return (
    <svg className="pb-mark" width={size} height={size} viewBox="0 0 200 200" role="img" aria-label="PBNify">
      <defs>
        <radialGradient id={`sphere${id}`} cx="38%" cy="30%" r="78%">
          <stop offset="0%" stopColor="#7ff0b6" />
          <stop offset="45%" stopColor="#2f9b68" />
          <stop offset="100%" stopColor="#0d3424" />
        </radialGradient>
        <linearGradient id={`ring${id}`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#8af5bf" />
          <stop offset="100%" stopColor="#25885a" />
        </linearGradient>
        <linearGradient id={`stem${id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="#a6ffd3" />
          <stop offset="55%" stopColor="#4fcf90" />
          <stop offset="100%" stopColor="#1f7a52" />
        </linearGradient>
        <clipPath id={`clip${id}`}>
          <circle cx={cx} cy={cy} r={r} />
        </clipPath>
        <filter id={`glow${id}`} x="-50%" y="-50%" width="200%" height="200%">
          <feGaussianBlur stdDeviation="4" result="b" />
          <feMerge>
            <feMergeNode in="b" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
        <path id={`orbit${id}`} d="M 28.2,110.6 A 86,22 -18 1,1 191.8,57.4 A 86,22 -18 1,1 28.2,110.6" />
      </defs>
      <g className={animated ? "pb-float" : undefined}>
        {/* the stem of the P: full height on the left; the globe overlaps its top like the bowl of the letter */}
        <rect x="36" y="22" width="42" height="166" rx="11" fill={`url(#stem${id})`} />
        <rect x="44" y="34" width="7" height="140" rx="3.5" fill="#e6fff1" opacity="0.3" />
        {/* back half of the ring, behind the globe */}
        <ellipse cx={cx} cy={cy + 4} rx="86" ry="22" transform={`rotate(-18 ${cx} ${cy + 4})`} fill="none" stroke={`url(#ring${id})`} strokeWidth="8" opacity="0.4" />
        {/* the bowl of the P: the globe */}
        <circle cx={cx} cy={cy} r={r} fill={`url(#sphere${id})`} />
        <g clipPath={`url(#clip${id})`} stroke="#c9ffe3" strokeOpacity="0.4" strokeWidth="2.5" fill="none">
          {[-34, -12, 12, 34].map((dy) => (
            <ellipse key={dy} cx={cx} cy={cy + dy} rx={Math.sqrt(r * r - dy * dy)} ry={Math.abs(dy) / 6 + 2} />
          ))}
          {meridians.map((delay, i) => (
            <ellipse
              key={i}
              className={animated ? "pb-meridian" : undefined}
              style={{ animationDelay: `${delay}s` }}
              cx={cx}
              cy={cy}
              rx={[56, 38, 19, 4][i]}
              ry={r}
            />
          ))}
        </g>
        {/* the dark crescent on the right of the globe */}
        <path d={`M 126,24.3 A ${r},${r} 0 0,1 126,135.7 A 70,${r} 0 0,0 126,24.3 Z`} fill="#0b2a1d" opacity="0.35" />
        <circle className={animated ? "pb-glint" : undefined} cx="92" cy="58" r="6" fill="#c9ffe3" opacity="0.75" filter={`url(#glow${id})`} />
        {/* front half of the ring, over the globe */}
        <path d={ring} fill="none" stroke={`url(#ring${id})`} strokeWidth="8" strokeLinecap="round" />
        <path className={animated ? "pb-ring-glow" : undefined} d={ring} fill="none" stroke="#b6ffd8" strokeWidth="2" strokeLinecap="round" opacity="0.5" />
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
      <span className="pb-word-a">PBN</span>
      <span className="pb-word-b">ify</span>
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
