/**
 * The landing's pixel cursors, drawn from the maps below (2 screen px a pixel) into SVG cursors the browser moves by
 * itself (no script per mouse move): an arrow, a hand over what can be clicked, a green "run" arrow over an .EXE.
 * landing.css uses them, for a fine pointer only; the trail and the click's burst are particles.tsx's.
 */
import type { CSSProperties } from "react";

// o: the outline, f: the fill, s: a spark; a space is clear
const ARROW = [
  "o",
  "oo",
  "ofo",
  "offo",
  "offfo",
  "offffo",
  "offfffo",
  "offffffo",
  "offfffffo",
  "offffoooo",
  "offoffo",
  "ofo offo",
  "oo  offo",
  "o    offo",
  "     offo",
  "      oo",
];
const HAND = [
  "    oo",
  "   offo",
  "   offo",
  "   offo",
  "   offooo",
  "   offoffooo",
  "oo offoffoffoo",
  "offoffffffoffo",
  "offfffffffffffo",
  " offfffffffffo",
  " offfffffffffo",
  "  offfffffffo",
  "  offfffffffo",
  "   offfffffo",
  "   offfffffo",
  "   ooooooooo",
];
const SPARK: Record<number, string> = { 11: " s", 12: "sss", 13: " s" }; // beside the arrow's tail
const RUN = ARROW.map((row, y) => (SPARK[y] ? row.padEnd(10) + SPARK[y] : row));

function cursor(map: string[], colors: Record<string, string>, [hx, hy]: [number, number], fallback: string): string {
  const width = Math.max(...map.map((r) => r.length)) * 2;
  const paths = Object.entries(colors).map(([key, color]) => {
    const d = map.flatMap((row, y) => [...row].flatMap((c, x) => (c === key ? [`M${x * 2} ${y * 2}h2v2h-2z`] : []))).join("");
    return `<path fill="${color}" d="${d}"/>`;
  });
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${map.length * 2}" shape-rendering="crispEdges">${paths.join("")}</svg>`;
  return `url("data:image/svg+xml,${encodeURIComponent(svg)}") ${hx} ${hy}, ${fallback}`;
}

const INK = { o: "#0b0e0d", f: "#dff7ea" };
export const CURSORS = {
  "--cur-arrow": cursor(ARROW, INK, [1, 1], "default"),
  "--cur-hand": cursor(HAND, INK, [9, 1], "pointer"),
  "--cur-run": cursor(RUN, { o: "#0b0e0d", f: "#7ff0b6", s: "#a6ffd3" }, [1, 1], "pointer"),
} as CSSProperties;
