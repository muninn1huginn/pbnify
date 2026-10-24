/**
 * Pixel art as rows of letters (one colour each, "." clear), drawn as SVG with crisp edges; a run of one colour is
 * one rect, so a sprite is a few dozen nodes, not hundreds.
 */
import { memo } from "react";

const PALETTE: Record<string, string> = {
  c: "#00FFFF", m: "#FF00CC", l: "#B6FF00", y: "#FFFF00", b: "#0000FF", p: "#9900FF",
  k: "#050505", g: "#C0C0C0", d: "#808080", w: "#FFFFFF",
}; // prettier-ignore

export const SPRITES = {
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
  star: [
    ".....y.....",
    ".....y.....",
    "....yyy....",
    "yyyyyyyyyyy",
    ".yyyyyyyyy.",
    "..yyyyyyy..",
    "..yyy.yyy..",
    ".yy.....yy.",
  ],
  cursor: [
    "k.........",
    "kk........",
    "kwk.......",
    "kwwk......",
    "kwwwk.....",
    "kwwwwk....",
    "kwwwwwk...",
    "kwwwwwwk..",
    "kwwwkkkk..",
    "kwkwk.....",
    "kk.kwk....",
    "k...kwk...",
    ".....kk...",
  ],
  mail: [
    "cccccccccccc",
    "cwwwwwwwwwwc",
    "ccwwwwwwwwcc",
    "cwcwwwwwwcwc",
    "cwwcwwwwcwwc",
    "cwwwcmmcwwwc",
    "cwwwwccwwwwc",
    "cwwwwwwwwwwc",
    "cccccccccccc",
  ],
  pc: [
    "gggggggggg..",
    "gbbbbbbbbg..",
    "gbccbbbbbg..",
    "gbbbblbbbg..",
    "gbbbbbbbbg..",
    "gggggggggg..",
    "...dddd.....",
    "gggggggggggg",
    "gdddgggglggg",
    "gggggggggggg",
    ".dddddddddd.",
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
