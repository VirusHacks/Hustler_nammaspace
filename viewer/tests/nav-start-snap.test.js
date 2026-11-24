// M3-A.1: WEB-9 route start safety. The start snap may pick a safe cell within START_SNAP (1 m) only when the
// player's collision footprint can be swept straight to it without touching a blocked, unknown or out-of-grid cell.
import { describe, expect, test } from "vitest";
import { cellAt, cellCentre, createNavGraph } from "../src/nav/astar.js";
import { createGrid } from "../src/nav/grid.js";
import { RING, circleWalkable } from "../src/nav/collision.js";
import { START_SNAP, connectorClear, planRoute, segmentCells, snapStart } from "../src/nav/route.js";

const CS = 0.05;
/** @param {number} w @param {number} h @param {(c: number, r: number) => boolean} blocked */
function world(w, h, blocked) {
  const meta = { cellSize: CS, originX: 0, originZ: 0, width: w, height: h };
  const walk = new Uint8Array(w * h);
  for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) walk[r * w + c] = blocked(c, r) ? 0 : 1;
  return { meta, walk, g: createNavGraph({ meta, walkable: walk }), grid: createGrid(meta, walk) };
}
/** Straight-line nearest safe cell: what the M1 start snap used (WEB-9 problem). */
function nearestSafe(/** @type {any} */ g, /** @type {{x: number, z: number}} */ p) {
  let best = -1, bd = Infinity;
  for (let i = 0; i < g.width * g.height; i++) {
    if (!g.safeMask[i]) continue;
    const q = cellCentre(g, i), d = Math.hypot(q.x - p.x, q.z - p.z);
    if (d < bd || (d === bd && i < best)) { bd = d; best = i; }
  }
  return { cell: best, d: bd };
}
/** Independent reference of the approved selection policy (distance, then index; first validated connector). */
function referenceSnap(/** @type {any} */ g, /** @type {{x: number, z: number}} */ p) {
  const cands = [];
  for (let i = 0; i < g.width * g.height; i++) {
    if (!g.safeMask[i]) continue;
    const q = cellCentre(g, i), d = Math.hypot(q.x - p.x, q.z - p.z);
    if (d <= START_SNAP) cands.push([d, i]);
  }
  if (!cands.length) return "no-start";
  cands.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const hit = cands.find(([, i]) => connectorClear(g, p, cellCentre(g, i)));
  return hit ? hit[1] : "invalid-start";
}
/** Seeded PRNG (mulberry32) so the property tests are deterministic. */
function rng(/** @type {number} */ seed) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
/** 4-connected flood fill over walkable cells (physical connectivity, independent of A* safety). */
function walkableComponent(/** @type {any} */ meta, /** @type {Uint8Array} */ walk, /** @type {number} */ start) {
  const seen = new Uint8Array(walk.length);
  if (!walk[start]) return seen;
  const stack = [start];
  seen[start] = 1;
  while (stack.length) {
    const i = /** @type {number} */ (stack.pop()), c = i % meta.width, r = (i - c) / meta.width;
    for (const [dc, dr] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
      const nc = c + dc, nr = r + dr, j = nr * meta.width + nc;
      if (nc >= 0 && nr >= 0 && nc < meta.width && nr < meta.height && walk[j] && !seen[j]) { seen[j] = 1; stack.push(j); }
    }
  }
  return seen;
}

describe("segmentCells (exact, conservative traversal)", () => {
  const meta = { cellSize: CS, originX: 0, originZ: 0, width: 100, height: 100 };
  const cells = (/** @type {number[]} */ s) => {
    /** @type {string[]} */ const out = [];
    segmentCells(meta, s[0], s[1], s[2], s[3], (c, r) => { out.push(`${c},${r}`); return true; });
    return out;
  };
  test("inside one row; along a shared edge both rows are touched; through a corner all four cells", () => {
    expect(cells([0.11, 0.12, 0.24, 0.12])).toEqual(["2,2", "3,2", "4,2"]);
    expect(new Set(cells([0.11, 0.10, 0.14, 0.10]))).toEqual(new Set(["2,1", "2,2"]));
    expect(new Set(cells([0.04, 0.04, 0.06, 0.06]))).toEqual(new Set(["0,0", "0,1", "1,0", "1,1"]));
  });
  test("every cell a dense sampling of the segment visits is in the traversal", () => {
    const r = rng(7);
    for (let k = 0; k < 120; k++) {
      const s = [0.5 + r() * 2, 0.5 + r() * 2, 0.5 + r() * 2, 0.5 + r() * 2];
      const set = new Set(cells(s));
      let missing = 0;
      for (let t = 0; t <= 1; t += 1 / 4000) {
        const x = s[0] + t * (s[2] - s[0]), z = s[1] + t * (s[3] - s[1]);
        if (!set.has(`${Math.floor(x / CS)},${Math.floor(z / CS)}`)) missing += 1;
      }
      expect(missing).toBe(0);
    }
  });
});

describe("WEB-9 start snap", () => {
  test("a nearby safe cell on the opposite side of a wall is never used (M1 would have snapped there)", () => {
    // A 1-cell wall (col 30) and a fence of posts (col 20, every other row): the player stands between them. The
    // 8-point collision ring fits (one ring point lies beyond the thin wall), but no safe cell exists on this side.
    const { g, grid } = world(60, 60, (c, r) => c === 30 || (c === 20 && r % 2 === 0));
    const p = { x: 1.305, z: 1.2 };
    expect(circleWalkable(grid, p.x, p.z, 0.25)).toBe(true);
    expect(g.safeMask[cellAt(g, p.x, p.z)]).toBe(0);
    const old = nearestSafe(g, p);
    expect(old.d).toBeLessThan(START_SNAP);
    expect(old.cell % 60).toBeGreaterThan(30); // east of the wall
    expect(connectorClear(g, p, cellCentre(g, old.cell))).toBe(false);
    expect(snapStart(g, p).status).toBe("invalid-start");
    expect(planRoute(g, p, { x: 2.5, z: 2.5 }, { label: "Goal" }).status).toBe("invalid-start");
  });

  test("a disconnected safe region (sealed closet) is never chosen", () => {
    // The player is shut in a closet with 1-cell walls; open floor with safe cells lies within 1 m outside.
    const inBox = (/** @type {number} */ c, /** @type {number} */ r) => c >= 20 && c <= 30 && r >= 20 && r <= 30;
    const wall = (/** @type {number} */ c, /** @type {number} */ r) => inBox(c, r) && (c === 20 || c === 30 || r === 20 || r === 30);
    const { g } = world(60, 60, wall);
    const p = { x: 1.275, z: 1.275 };
    const old = nearestSafe(g, p);
    expect(old.d).toBeLessThan(START_SNAP);
    expect(inBox(old.cell % 60, Math.floor(old.cell / 60))).toBe(false); // M1 would have relocated outside
    const s = snapStart(g, p);
    expect(s.status).toBe("invalid-start");
  });

  test("an unsafe starting position (footprint overlapping an obstacle) returns invalid-start", () => {
    const { g, grid } = world(60, 60, (c, r) => c >= 28 && c <= 31 && r >= 28 && r <= 31); // a 20 cm block
    const p = { x: 1.42, z: 1.5 }; // centre 8 cm from the block: the ring overlaps it
    expect(circleWalkable(grid, p.x, p.z, 0.25)).toBe(false);
    expect(nearestSafe(g, p).d).toBeLessThan(START_SNAP);
    expect(snapStart(g, p).status).toBe("invalid-start");
    const inside = { x: 1.5, z: 1.5 };
    expect(snapStart(g, inside).status).toBe("invalid-start");
  });

  test("a valid nearby approach starts at the nearest safe cell with the connector as the first leg", () => {
    const { g, grid } = world(60, 60, (c, r) => c === 40 && r >= 20 && r <= 40); // a wall well away
    const p = { x: 1.511, z: 1.497 };
    const s = snapStart(g, p);
    expect(s.status).toBe("ok");
    if (s.status !== "ok") return;
    expect(s.connector.cell).toBe(cellAt(g, p.x, p.z));
    expect(s.connector.from).toEqual(p);
    expect(s.tried).toBe(1);
    const goal = { x: 2.6, z: 0.4 };
    const route = planRoute(g, p, goal, { label: "Goal" });
    expect(route.status).toBe("ok");
    if (route.status !== "ok") return;
    expect(route.start).toEqual(p); // the player is never moved
    expect(route.points[0]).toEqual(p);
    expect(route.points[1]).toEqual(s.connector.to);
    expect(route.connector).toEqual(s.connector);
    expect(circleWalkable(grid, p.x, p.z, 0.25)).toBe(true);
  });

  test("a candidate beyond the maximum snap distance is never used", () => {
    // Everything within 1.05 m of the player is blocked except a ring of walkable but unsafe floor.
    const { g } = world(80, 80, (c, r) => Math.hypot((c + 0.5) * CS - 2, (r + 0.5) * CS - 2) < 1.05);
    const p = { x: 2, z: 2 };
    const old = nearestSafe(g, p);
    expect(old.d).toBeGreaterThan(START_SNAP);
    expect(snapStart(g, p)).toEqual({ status: "no-start", tried: 0 });
    expect(planRoute(g, p, { x: 0.2, z: 0.2 }, { label: "Goal" }).status).toBe("no-start");
  });

  test("unknown space and the grid edge are never crossed by any footprint point", () => {
    // grid.png value 0 = blocked or unknown (NAV-2); a one-cell unknown band splits the floor.
    const { g } = world(60, 40, (c) => c === 30);
    const west = { x: 1.2, z: 1.0 }, eastCell = cellAt(g, 1.9, 1.0);
    expect(connectorClear(g, west, cellCentre(g, eastCell))).toBe(false);
    const open = world(60, 40, () => false).g;
    expect(connectorClear(open, west, cellCentre(open, eastCell))).toBe(true);
    // A ring point would leave the grid (x < 0) even though the centre path stays inside.
    expect(connectorClear(open, { x: 0.26, z: 1.0 }, { x: 0.24, z: 1.0 })).toBe(false);
    expect(connectorClear(open, { x: 0.26, z: 1.0 }, { x: 0.30, z: 1.0 })).toBe(true);
  });

  test("selection is deterministic: distance, then lowest cell index", () => {
    const { g } = world(60, 60, () => false);
    const corner = { x: 1.0, z: 1.0 }; // equidistant from four cell centres
    const a = snapStart(g, corner), b = snapStart(g, corner);
    expect(a).toEqual(b);
    expect(a.status === "ok" && a.connector.cell).toBe(19 * 60 + 19);
  });

  test("property: chosen start = reference policy, connector walkable by the player, never a disconnected region", () => {
    const r = rng(2026);
    let ok = 0, invalid = 0, rejectedNearest = 0;
    for (let scene = 0; scene < 12; scene++) {
      // Cluttered rooms: random thin walls and posts (seeded).
      const blocked = new Set();
      for (let k = 0; k < 10; k++) {
        const c = Math.floor(r() * 60), row = Math.floor(r() * 60), len = 3 + Math.floor(r() * 25), vertical = r() < 0.5;
        for (let t = 0; t < len; t++) blocked.add(vertical ? `${c},${row + t}` : `${c + t},${row}`);
      }
      for (let k = 0; k < 25; k++) blocked.add(`${Math.floor(r() * 60)},${Math.floor(r() * 60)}`);
      const { g, grid, meta, walk } = world(60, 60, (c, row) => blocked.has(`${c},${row}`));
      for (let k = 0; k < 120; k++) {
        const p = { x: 0.1 + r() * 2.8, z: 0.1 + r() * 2.8 };
        const s = snapStart(g, p);
        const ref = referenceSnap(g, p);
        if (s.status !== "ok") { expect(s.status).toBe(ref); invalid += 1; continue; }
        expect(s.connector.cell).toBe(ref);
        ok += 1;
        if (s.tried > 1) rejectedNearest += 1;
        // The existing collision test (circleWalkable) holds at every point of the straight connector.
        const to = s.connector.to;
        let violations = 0;
        for (let t = 0; t <= 1; t += 1 / 400) {
          if (!circleWalkable(grid, p.x + t * (to.x - p.x), p.z + t * (to.z - p.z), 0.25)) violations += 1;
        }
        // Every footprint point stays on walkable cells, so the start is in the player's own walkable region.
        const comp = walkableComponent(meta, walk, cellAt(g, p.x, p.z));
        expect(comp[s.connector.cell]).toBe(1);
        for (const [cx, cz] of [[0, 0], ...RING]) {
          const ox = cx * 0.25, oz = cz * 0.25;
          for (let t = 0; t <= 1; t += 1 / 200) {
            if (!grid.isWalkable(p.x + ox + t * (to.x - p.x), p.z + oz + t * (to.z - p.z))) violations += 1;
          }
        }
        expect(violations).toBe(0);
      }
    }
    expect(ok).toBeGreaterThan(100);
    expect(invalid).toBeGreaterThan(0);
    expect(rejectedNearest).toBeGreaterThan(0); // nearer candidates were really rejected and a farther one used
  }, 30000);
});
