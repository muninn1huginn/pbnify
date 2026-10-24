/**
 * Pixel art as rows of letters (one colour each, "." clear), drawn as SVG with crisp edges; a run of one colour is
 * one rect, so a sprite is a few dozen nodes, not hundreds.
 */
import { memo } from "react";

const PALETTE: Record<string, string> = {
  c: "#7ff0b6", m: "#3fbf82", l: "#a6ffd3", y: "#dff7ea", b: "#1f7a52", p: "#2f9b68",
  k: "#101413", g: "#c9d6cf", d: "#6b7a73", w: "#FFFFFF", r: "#ff4d5e", o: "#ffb3c1",
}; // prettier-ignore

export const SPRITES = {
  // the laser cat: its eyes (r) at (3.5–4.5, 6–8) and (11.5–12.5, 6–8), where CAT_EYES says
  cat: [
    "k..............k",
    "kk............kk",
    "kok..........kok",
    "kook........kook",
    "kgggkkkkkkkkgggk",
    "kggggggggggggggk",
    "kggrrkggggkrrggk",
    "kggrrkggggkrrggk",
    "kggggggggggggggk",
    "kggggggooggggggk",
    "kgggggkggkgggggk",
    "kggggggkkggggggk",
    ".kggggggggggggk.",
    "..kkkkkkkkkkkk..",
  ],
  floppy: [
    "bbbbbbbbbbb.",
    "bbggggggbbbb",
    "bbggggkgbbbb",
    "bbggggkgbbbb",
    "bbggggggbbbb",
    "bbbbbbbbbbbb",
    "bwwwwwwwwwwb",
    "bwkkkkkkkkwb",
    "bwwwwwwwwwwb",
    "bwkkkkkkkkwb",
    "bwwwwwwwwwwb",
    "bbbbbbbbbbbb",
  ],
  crt: [
    "gggggggggggg",
    "gkkkkkkkkkkg",
    "gkcckkkkkkkg",
    "gkcckllkkkkg",
    "gkkkkkkkkkkg",
    "gkkllllkkkkg",
    "gkkkkkkkkkkg",
    "gggggggggggg",
    "gggggggggmgg",
    "....dddd....",
    "..dddddddd..",
  ],
  cd: [
    "....gggg....",
    "..gwwcmmgg..",
    ".gwwcccmmyg.",
    ".gwccccmmyg.",
    "gwcccddmmyyg",
    "gwccdkkdmyyg",
    "gcccdkkdmyyg",
    "gcccddddlyyg",
    ".gccclllyyg.",
    ".gcclllllyg.",
    "..ggllllgg..",
    "....gggg....",
  ],
  folder: [
    ".yyyy.......",
    "yddddyyyyyy.",
    "ykkkkkkkkkky",
    "yyyyyyyyyyyy",
    "yyyyyyyyyyyy",
    "yywwwwwwwyyy",
    "yyyyyyyyyyyy",
    "yywwwwwyyyyy",
    "yyyyyyyyyyyy",
    "dddddddddddd",
  ],
  window: [
    "bbbbbbbbbbbb",
    "bwwbbbbbgkgk",
    "gggggggggggg",
    "gwwwwwwwwwwg",
    "gwmmmmwwwwwg",
    "gwwwwwwwwwwg",
    "gwcccccccwwg",
    "gwwwwwwwwwwg",
    "gwllllwwwwwg",
    "gwwwwwwwwwwg",
    "gggggggggggg",
  ],
  chip: [
    ".g.g.g.g.g..",
    "gpppppppppg.",
    ".pkkkkkkkp..",
    "gpkcckkkkpg.",
    ".pkcckkkkp..",
    "gpkkkkkkkpg.",
    ".pkkkkkllp..",
    "gpkkkkkllpg.",
    ".ppppppppp..",
    ".g.g.g.g.g..",
  ],
  tower: [
    ".dddddddd.",
    ".dggggggd.",
    ".dgkkkkgd.",
    ".dggggggd.",
    ".dglgggmd.",
    ".dggggggd.",
    ".dgkkkkgd.",
    ".dgkkkkgd.",
    ".dggggggd.",
    ".dgcgggcd.",
    ".dddddddd.",
  ],
  rocket: [
    ".....w.....",
    "....wcw....",
    "....wcw....",
    "...wwwww...",
    "...wbbbw...",
    "...wwwww...",
    "..mwwwwwm..",
    ".mmwwwwwmm.",
    ".m.wwwww.m.",
    "....yyy....",
    "....ymy....",
    ".....y.....",
  ],
  radar: [
    "....llll....",
    "..ll....ll..",
    ".l...ll...l.",
    ".l..l..l..l.",
    "l..l....l..l",
    "l..l.ly.l..l",
    "l...l..l...l",
    ".l...ll...l.",
    ".l........l.",
    "..ll....ll..",
    "....llll....",
  ],
  robot: [
    ".....m......",
    ".....g......",
    "..gggggggg..",
    "..gkkggkkg..",
    "..gckggckg..",
    "..gggggggg..",
    "..gkmmmmkg..",
    "..gggggggg..",
    ".dggggggggd.",
    ".d.g....g.d.",
    "...g....g...",
    "..dd....dd..",
  ],
} satisfies Record<string, string[]>;

export type SpriteName = keyof typeof SPRITES;

export const Sprite = memo(function Sprite({ name, size = 64, className, title }: { name: SpriteName; size?: number; className?: string; title?: string }) {
  const rows = SPRITES[name];
  const w = Math.max(...rows.map((r) => r.length));
  const rects: JSX.Element[] = [];
  rows.forEach((row, y) => {
    let x = 0;
    while (x < row.length) {
      const ch = row[x];
      let run = 1;
      while (row[x + run] === ch) run++;
      if (ch !== ".") rects.push(<rect key={`${x}-${y}`} x={x} y={y} width={run} height={1} fill={PALETTE[ch]} />);
      x += run;
    }
  });
  return (
    <svg className={className} viewBox={`0 0 ${w} ${rows.length}`} width={size} height={(size * rows.length) / w} shapeRendering="crispEdges" role={title ? "img" : undefined} aria-label={title} aria-hidden={title ? undefined : true}>
      {rects}
    </svg>
  );
});
