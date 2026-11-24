// M7 2.5D in the viewer: height field + stair areas on the grid, the step rule in manual movement and auto-walk
// (collision.js), floor-following with the 1.2-1.7 m eye clamp (player.js), the floor-following ribbon, and WEB-10:
// every A* route is walkable by the same collision model the player uses (one shared footprint rule).
import { describe, expect, test } from "vitest";
import { attachHeights, createGrid } from "../src/nav/grid.js";
import { rectMask } from "../src/nav/height.js";
import { resolveMove } from "../src/nav/collision.js";
import { createNavGraph, findPath, cellCentre, footprintClear } from "../src/nav/astar.js";
import { smoothPath } from "../src/nav/smooth.js";
import { createPlayer, updatePlayer, EYE_MAX, EYE_MIN } from "../src/controls/player.js";
import { floorFollowPoints, ribbonVertices } from "../src/rendering/route-view.js";

const META = { cellSize: 0.05, originX: 0, originZ: 0, width: 120, height: 40 };

/** A 6 m x 2 m corridor; floor height (in 0.02 m steps) from a function of the column. */
function corridor(stepOf, stairsRect = null) {
  const walk = new Uint8Array(META.width * META.height).fill(1);
  const values = new Uint8Array(walk.length);
  for (let r = 0; r < META.height; r++) for (let c = 0; c < META.width; c++) values[r * META.width + c] = stepOf(c);
  const g = createGrid(META, walk);
  const stairs = stairsRect ? rectMask(META, [stairsRect]) : null;
  return attachHeights(g, values, { origin: 0, step: 0.02 }, stairs);
}

/** Walk from x0 to x1 along the corridor's centre line with resolveMove (manual movement and auto-walk). */
function walkTo(g, x0, x1, z = 1.0) {
  let pos = { x: x0, z };
  for (let i = 0; i < 400; i++) pos = resolveMove(g, pos, { x: Math.sign(x1 - x0) * 0.04, z: 0 });
  return pos.x;
}

const riser = (c) => (c >= 60 ? 9 : 0); // one 0.18 m riser at x = 3 m
const ramp = (c) => Math.floor(c / 3);  // 0.02 m every 0.15 m: well within 0.03 m per 0.05 m

describe("height field on the grid", () => {
  test("floorAt decodes H-1 and stepOk applies H-3 / H-4", () => {
    const g = corridor(riser);
    expect(g.floorAt(1, 1)).toBe(0);
    expect(g.floorAt(4, 1)).toBeCloseTo(0.18, 12);
    expect(g.stepOk(2.97, 1, 3.02, 1)).toBe(false);             // 0.18 m in a 0.05 m edge: ordinary limit 0.03 m
    expect(corridor(riser, [2.5, 0, 3.5, 2]).stepOk(2.97, 1, 3.02, 1)).toBe(true); // inside a stair area: <= 0.18
    expect(corridor((c) => (c >= 60 ? 10 : 0), [2.5, 0, 3.5, 2]).stepOk(2.97, 1, 3.02, 1)).toBe(false); // 0.20 m
    expect(corridor(ramp).stepOk(2.97, 1, 3.02, 1)).toBe(true);
  });
  test("a flat grid has floor 0 and allows every step (legacy scenes unchanged)", () => {
    const g = createGrid(META, new Uint8Array(META.width * META.height).fill(1));
    expect(g.floorAt(3, 1)).toBe(0);
    expect(g.stepOk(0, 0, 5, 1)).toBe(true);
  });
});

describe("manual movement and auto-walk obey the step rule", () => {
  test("a riser stops the walker unless it is a stair area; ramps are walkable; descents behave the same", () => {
    expect(walkTo(corridor(riser), 1, 5)).toBeLessThan(3.0);
    expect(walkTo(corridor(riser, [2.5, 0, 3.5, 2]), 1, 5)).toBeGreaterThan(4.9);
    expect(walkTo(corridor(riser, [2.5, 0, 3.5, 2]), 5, 1)).toBeLessThan(1.1);   // down the stairs
    expect(walkTo(corridor(riser), 5, 1)).toBeGreaterThan(3.0);                  // a drop is a step too
    expect(walkTo(corridor(ramp), 1, 5)).toBeGreaterThan(4.9);
  });
});

describe("floor-following player", () => {
  test("y = floor + eye height, eased, and the eye height is clamped to 1.2-1.7 m", () => {
    const g = corridor(riser, [2.5, 0, 3.5, 2]);
    const p = createPlayer({ spawn: { x: 1, z: 1, yaw: -Math.PI / 2 }, eyeHeight: 1.5 }, g);
    expect(p.y).toBeCloseTo(1.5, 9);
    p.target = { x: 4.5, z: 1 };
    for (let i = 0; i < 400; i++) updatePlayer(p, new Set(), 0.02, g);
    expect(p.x).toBeGreaterThan(4.4);
    expect(p.y).toBeCloseTo(0.18 + 1.5, 3);
    expect(createPlayer({ spawn: { x: 1, z: 1, yaw: 0 }, eyeHeight: 2.4 }, g).eyeHeight).toBe(EYE_MAX);
    expect(createPlayer({ spawn: { x: 1, z: 1, yaw: 0 }, eyeHeight: 0.5 }, g).eyeHeight).toBe(EYE_MIN);
  });
});

describe("route ribbon follows the floor", () => {
  test("resampled points carry their floor height; ribbon vertices sit just above it", () => {
    const g = corridor(ramp);
    const pts = floorFollowPoints([{ x: 0.5, z: 1 }, { x: 5.5, z: 1 }], g.floorAt);
    expect(pts.length).toBeGreaterThan(40);
    for (const p of pts) expect(p.y).toBeCloseTo(g.floorAt(p.x, p.z), 12);
    const v = ribbonVertices(pts, 0.22);
    expect(v[pts.length * 6 - 5]).toBeCloseTo(pts[pts.length - 1].y + 0.025, 5);
  });
});

describe("WEB-10: one footprint rule for A*, smoothing and movement", () => {
  /** Deterministic pseudo-random obstacle field. @param {number} seed */
  function field(seed) {
    let s = seed >>> 0 || 1;
    const rnd = () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
    const meta = { cellSize: 0.05, originX: 0, originZ: 0, width: 80, height: 60 };
    const walk = new Uint8Array(meta.width * meta.height).fill(1);
    for (let k = 0; k < 14; k++) {
      const cx = Math.floor(rnd() * meta.width), cz = Math.floor(rnd() * meta.height), w = 1 + Math.floor(rnd() * 9), h = 1 + Math.floor(rnd() * 9);
      for (let r = cz; r < Math.min(meta.height, cz + h); r++) for (let c = cx; c < Math.min(meta.width, cx + w); c++) walk[r * meta.width + c] = 0;
    }
    return { meta, walk };
  }
  test("every A* route (smoothed) is walkable end to end by resolveMove, over 40 seeded obstacle fields", () => {
    let routes = 0;
    for (let seed = 1; seed <= 40; seed++) {
      const { meta, walk } = field(seed);
      const g = createNavGraph({ meta, walkable: walk });
      const grid = createGrid(meta, walk);
      const start = g.safeMask.findIndex((v, i) => v === 1 && g.footprint[i] === 1);
      let goal = -1;
      for (let i = g.safeMask.length - 1; i >= 0; i--) if (g.footprint[i] === 1) { goal = i; break; }
      const res = findPath(g, start, goal);
      if (res.status !== "ok") continue;
      routes++;
      const pts = smoothPath(g, res.path).map((i) => cellCentre(g, i));
      let pos = { ...pts[0] };
      for (let k = 1; k < pts.length; k++) {
        for (let n = 0; n < 2000 && Math.hypot(pts[k].x - pos.x, pts[k].z - pos.z) > 1e-6; n++) {
          const dx = pts[k].x - pos.x, dz = pts[k].z - pos.z, d = Math.hypot(dx, dz), s = Math.min(d, 0.04);
          const next = resolveMove(grid, pos, { x: (dx / d) * s, z: (dz / d) * s });
          expect(Math.hypot(next.x - pos.x, next.z - pos.z), `seed ${seed} leg ${k} stuck at ${pos.x},${pos.z}`).toBeGreaterThan(0);
          pos = next;
        }
      }
      expect(Math.hypot(pos.x - pts[pts.length - 1].x, pos.z - pts[pts.length - 1].z)).toBeLessThan(1e-6);
      for (const i of res.path) {
        const c = cellCentre(g, i);
        expect(footprintClear(g, c.x, c.z)).toBe(true);
      }
    }
    expect(routes).toBeGreaterThan(20);
  });
});
