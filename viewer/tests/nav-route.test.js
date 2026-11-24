// M1.1: safe smoothing (R11) and the route model (distance, ETA, turns, room crossings, progress).
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { cellCentre, createNavGraph, edgeAllowed, findPath } from "../src/nav/astar.js";
import { rectMask } from "../src/nav/height.js";
import { lineOfSight, polylineSafe, smoothPath, supercover } from "../src/nav/smooth.js";
import { WALK_SPEED, buildInstructions, formatDistance, formatEta, planRoute, progress, turnAngle, turnText } from "../src/nav/route.js";
import { readGrayPng } from "./png.js";

const FIX = new URL("../../shared/fixtures/", import.meta.url);
const load = (/** @type {string} */ rel) => JSON.parse(readFileSync(new URL(rel, FIX), "utf8"));
const fixtures = load("navigation/index.json").paths.map((/** @type {string} */ n) => load(`navigation/${n}.json`));
/** @param {any} fx */
function graphFor(fx) {
  const walkable = Uint8Array.from(readGrayPng(new URL(`navigation/${fx.grid.url}`, FIX)).data, (v) => (v > 127 ? 1 : 0));
  const heightValues = fx.height ? readGrayPng(new URL(`navigation/${fx.height.url}`, FIX)).data : null;
  const stairs = fx.edits?.stairs ? rectMask(fx.grid, fx.edits.stairs.map((/** @type {any} */ s) => s.rect)) : null;
  return createNavGraph({ meta: fx.grid, walkable, heightValues, heightMeta: fx.height ?? null, stairs, params: fx.params });
}

describe("supercover", () => {
  test("straight and diagonal lines", () => {
    expect(supercover(0, 0, 3, 0)).toEqual([[0, 0], [1, 0], [2, 0], [3, 0]]);
    expect(supercover(0, 0, 0, -2)).toEqual([[0, 0], [0, -1], [0, -2]]);
  });
  test("exact corner crossing is one diagonal move (side cells are checked by edgeAllowed)", () => {
    expect(supercover(0, 0, 1, 1)).toEqual([[0, 0], [1, 1]]);
    expect(supercover(0, 0, 2, 2)).toEqual([[0, 0], [1, 1], [2, 2]]);
  });
  test("every consecutive pair is a single grid move", () => {
    for (const [c1, r1] of [[5, 2], [3, 7], [-4, 1], [6, -6], [0, 0]]) {
      const cells = supercover(0, 0, c1, r1);
      for (let k = 1; k < cells.length; k++) {
        expect(Math.max(Math.abs(cells[k][0] - cells[k - 1][0]), Math.abs(cells[k][1] - cells[k - 1][1]))).toBe(1);
      }
    }
  });
  test("an A* diagonal step is always in line of sight", () => {
    const fx = fixtures.find((/** @type {any} */ f) => f.name === "step-outside-stairs");
    const g = graphFor(fx);
    const res = findPath(g, fx.start.row * fx.grid.width + fx.start.col, fx.goal.row * fx.grid.width + fx.goal.col);
    const path = /** @type {number[]} */ (res.path);
    for (let k = 1; k < path.length; k++) expect(lineOfSight(g, path[k - 1], path[k])).toBe(true);
  });
  test("shallow line visits each touched cell once, in order", () => {
    const cells = supercover(0, 0, 4, 1);
    expect(cells[0]).toEqual([0, 0]);
    expect(cells.at(-1)).toEqual([4, 1]);
    for (let k = 1; k < cells.length; k++) {
      expect(Math.abs(cells[k][0] - cells[k - 1][0]) + Math.abs(cells[k][1] - cells[k - 1][1])).toBeGreaterThan(0);
    }
  });
});

describe.each(fixtures.filter((/** @type {any} */ f) => f.expected.reachable).map((/** @type {any} */ f) => [f.name, f]))(
  "smoothing on fixture %s", (_, fx) => {
    const g = graphFor(fx);
    const res = findPath(g, fx.start.row * fx.grid.width + fx.start.col, fx.goal.row * fx.grid.width + fx.goal.col);
    const path = /** @type {number[]} */ (res.path);
    const kept = smoothPath(g, path);
    test("keeps both ends, is a subsequence of the A* path and leaves the A* path untouched", () => {
      expect(kept[0]).toBe(path[0]);
      expect(kept.at(-1)).toBe(path.at(-1));
      let k = 0;
      for (const c of path) if (c === kept[k]) k++;
      expect(k).toBe(kept.length);
      expect(path.map((i) => [i % fx.grid.width, Math.floor(i / fx.grid.width)])).toEqual(fx.expected.path);
    });
    test("every smoothed segment passes R2, R4 and R8 on every crossed cell", () => {
      expect(polylineSafe(g, kept)).toBe(true);
    });
    test("the smoothed polyline is no longer than the cell path", () => {
      const len = (/** @type {number[]} */ ids) => ids.reduce((s, c, i) => (i ? s + Math.hypot(cellCentre(g, c).x - cellCentre(g, ids[i - 1]).x, cellCentre(g, c).z - cellCentre(g, ids[i - 1]).z) : 0), 0);
      expect(len(kept)).toBeLessThanOrEqual(len(path) + 1e-9);
    });
  });

test("no shortcut through an obstacle or around a blocked corner", () => {
  const fx = fixtures.find((/** @type {any} */ f) => f.name === "pillar-detour");
  const g = graphFor(fx);
  const w = fx.grid.width;
  expect(lineOfSight(g, 15 * w + 8, 15 * w + 39)).toBe(false); // straight through the pillar
  const corner = fixtures.find((/** @type {any} */ f) => f.name === "diagonal-one-side-blocked");
  const gc = graphFor(corner);
  expect(lineOfSight(gc, 0, 1 * 3 + 1)).toBe(false); // (0,0) -> (1,1) cuts the blocked (1,0)
});

test("smoothing respects the step rule (no shortcut over a forbidden step)", () => {
  const fx = fixtures.find((/** @type {any} */ f) => f.name === "step-outside-stairs");
  const g = graphFor(fx);
  const w = fx.grid.width;
  expect(edgeAllowed(g, 10 * w + 29, 10 * w + 30)).toBe(false);
  expect(lineOfSight(g, 10 * w + 10, 10 * w + 45)).toBe(false);
});

describe("route model", () => {
  const fx = fixtures.find((/** @type {any} */ f) => f.name === "pillar-detour");
  const g = graphFor(fx);
  const from = cellCentre(g, fx.start.row * fx.grid.width + fx.start.col);
  const to = cellCentre(g, fx.goal.row * fx.grid.width + fx.goal.col);
  const route = /** @type {import("../src/nav/route.js").Route} */ (planRoute(g, from, to, { id: "goal", label: "Goal" }));
  test("plans from A* + smoothing with distance and ETA at 1.2 m/s", () => {
    expect(route.status).toBe("ok");
    expect(route.cells.map((i) => [i % fx.grid.width, Math.floor(i / fx.grid.width)])).toEqual(fx.expected.path);
    const sum = route.points.reduce((s, p, i) => (i ? s + Math.hypot(p.x - route.points[i - 1].x, p.z - route.points[i - 1].z) : 0), 0);
    expect(route.distance).toBeCloseTo(sum, 12);
    expect(route.eta).toBeCloseTo(route.distance / WALK_SPEED, 12);
    expect(WALK_SPEED).toBe(1.2);
    expect(route.instructions[0].kind).toBe("start");
    expect(route.instructions.at(-1)).toMatchObject({ kind: "arrive", text: "Arrive at Goal" });
  });
  test("progress: remaining distance shrinks along the route and off-route distance is measured", () => {
    const p0 = progress(route, route.points[0]);
    expect(p0.remaining).toBeCloseTo(route.distance, 9);
    const mid = route.points[Math.floor(route.points.length / 2)];
    const p1 = progress(route, mid);
    expect(p1.remaining).toBeLessThan(p0.remaining);
    expect(p1.offRoute).toBeCloseTo(0, 9);
    const off = progress(route, { x: mid.x, z: mid.z + 1.5 });
    expect(off.offRoute).toBeGreaterThan(1);
    expect(progress(route, route.end).remaining).toBeCloseTo(0, 9);
  });
  test("unreachable destinations return an explicit no-route result", () => {
    const sealed = fixtures.find((/** @type {any} */ f) => f.name === "unreachable-sealed");
    const gs = graphFor(sealed);
    const r = planRoute(gs, cellCentre(gs, sealed.start.row * sealed.grid.width + sealed.start.col),
      cellCentre(gs, sealed.goal.row * sealed.grid.width + sealed.goal.col), { id: "x", label: "X" });
    expect(r.status).toBe("unreachable");
    expect("points" in r).toBe(false);
  });
  test("a player standing just off a safe cell is snapped to start; far away is no-start", () => {
    const near = planRoute(g, { x: from.x + 0.02, z: from.z }, to, { label: "Goal" });
    expect(near.status).toBe("ok");
    const outside = planRoute(g, { x: -50, z: -50 }, to, { label: "Goal" });
    expect(outside.status).toBe("no-start");
  });
});

describe("turn-by-turn instructions", () => {
  test("turns over 30 degrees with side and severity", () => {
    expect(turnAngle({ x: 0, z: 0 }, { x: 0, z: -1 }, { x: 1, z: -1 })).toBeCloseTo(90, 9); // heading -Z then +X = right
    expect(turnAngle({ x: 0, z: 0 }, { x: 0, z: -1 }, { x: -1, z: -1 })).toBeCloseTo(-90, 9);
    expect(turnText(90)).toBe("Turn right");
    expect(turnText(-45)).toBe("Bear left");
    expect(turnText(150)).toBe("Turn sharply right");
    const pts = [{ x: 0, z: 0 }, { x: 0, z: -2 }, { x: 0.5, z: -4 }, { x: 3, z: -4 }];
    const cum = [0, 2, 2 + Math.hypot(0.5, 2), 2 + Math.hypot(0.5, 2) + 2.5];
    const ins = buildInstructions(pts, cum, "Desk");
    expect(ins.map((i) => i.kind)).toEqual(["start", "turn", "arrive"]); // the ~14 degree bend is not announced
    expect(ins[1].text).toBe("Turn right");
  });
  test("room crossings come from room polygons", () => {
    const rooms = [{ id: "kitchen", label: "Kitchen", polygon: /** @type {[number, number][]} */ ([[-1, -5], [1, -5], [1, -3], [-1, -3]]) }];
    const pts = [{ x: 0, z: 0 }, { x: 0, z: -4 }];
    const ins = buildInstructions(pts, [0, 4], "Fridge", rooms);
    const enter = ins.find((i) => i.kind === "enter");
    expect(enter?.text).toBe("Enter Kitchen");
    expect(enter?.at).toBeCloseTo(3, 1);
  });
  test("formatting", () => {
    expect(formatDistance(3.456)).toBe("3.5 m");
    expect(formatDistance(12.6)).toBe("13 m");
    expect(formatEta(4.2)).toBe("4 s");
    expect(formatEta(130)).toBe("2 min");
  });
});
