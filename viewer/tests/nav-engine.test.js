// M1.1: the production navigation engine against the shared fixtures (shared/fixtures/navigation, RULES.md).
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { createClearanceField, squaredDistanceField } from "../src/nav/clearance.js";
import { cellAt, cellCentre, createNavGraph, edgeAllowed, findPath, nearestCell, reachableFrom } from "../src/nav/astar.js";
import { createHeightField, rectMask, stepAllowed } from "../src/nav/height.js";
import { readGrayPng } from "./png.js";

const FIX = new URL("../../shared/fixtures/", import.meta.url);
const load = (/** @type {string} */ rel) => JSON.parse(readFileSync(new URL(rel, FIX), "utf8"));
const index = load("navigation/index.json");
const fixtures = index.paths.map((/** @type {string} */ n) => load(`navigation/${n}.json`));

/** @param {any} fx */
function graphFor(fx) {
  const png = readGrayPng(new URL(`navigation/${fx.grid.url}`, FIX));
  const walkable = Uint8Array.from(png.data, (v) => (v > 127 ? 1 : 0));
  const heightValues = fx.height ? readGrayPng(new URL(`navigation/${fx.height.url}`, FIX)).data : null;
  const stairs = fx.edits?.stairs ? rectMask(fx.grid, fx.edits.stairs.map((/** @type {any} */ s) => s.rect)) : null;
  return createNavGraph({ meta: fx.grid, walkable, heightValues, heightMeta: fx.height ?? null, stairs, params: fx.params });
}

describe("shared expected-path fixtures: exact cell path and cost", () => {
  test("all 19 path fixtures are present", () => expect(fixtures).toHaveLength(19));
  test.each(fixtures.map((/** @type {any} */ f) => [f.name, f]))("%s", (_, fx) => {
    const g = graphFor(fx);
    const start = fx.start.row * fx.grid.width + fx.start.col;
    const goal = fx.goal.row * fx.grid.width + fx.goal.col;
    const res = findPath(g, start, goal);
    if (!fx.expected.reachable) {
      expect(res.status).not.toBe("ok");
      expect(res.path).toBeNull();
      return;
    }
    expect(res.status).toBe("ok");
    const cells = /** @type {number[]} */ (res.path).map((i) => [i % fx.grid.width, Math.floor(i / fx.grid.width)]);
    expect(cells).toEqual(fx.expected.path); // exact cell sequence, not just cost
    expect(res.cost).toBe(fx.expected.cost); // bit-identical binary64
  });
});

test("unsafe start and goal are explicit no-route results", () => {
  const fx = fixtures.find((/** @type {any} */ f) => f.name === "unsafe-goal");
  const g = graphFor(fx);
  const goal = fx.goal.row * fx.grid.width + fx.goal.col;
  expect(findPath(g, goal, 12 * fx.grid.width + 20).status).toBe("unsafe-start");
  expect(findPath(g, 12 * fx.grid.width + 20, goal).status).toBe("unsafe-goal");
});

test("clearance-values fixture: hand-computed clearance and safety", () => {
  const fx = load("navigation/clearance-values.json");
  const png = readGrayPng(new URL(`navigation/${fx.grid.url}`, FIX));
  const walkable = Uint8Array.from(png.data, (v) => (v > 127 ? 1 : 0));
  const g = createNavGraph({ meta: fx.grid, walkable, params: fx.params });
  for (const c of fx.cases) {
    const i = c.row * fx.grid.width + c.col;
    expect(g.field.clearance[i]).toBeCloseTo(c.clearance, 12);
    expect(g.safeMask[i] === 1).toBe(c.safe);
  }
});

test("distance transform equals brute force (random grids, outside ring blocked)", () => {
  let seed = 7;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  for (let t = 0; t < 25; t++) {
    const w = 3 + Math.floor(rnd() * 30), h = 3 + Math.floor(rnd() * 30);
    const walk = Uint8Array.from({ length: w * h }, () => (rnd() < 0.8 ? 1 : 0));
    const d2 = squaredDistanceField(w, h, walk);
    for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) {
      const i = r * w + c;
      if (!walk[i]) { expect(d2[i]).toBe(0); continue; }
      let best = Math.min(c + 1, w - c, r + 1, h - r) ** 2;
      for (let rr = 0; rr < h; rr++) for (let cc = 0; cc < w; cc++) if (!walk[rr * w + cc]) best = Math.min(best, (cc - c) ** 2 + (rr - r) ** 2);
      expect(d2[i]).toBe(best);
    }
  }
});

test("clearance field metres and blocked cells", () => {
  const meta = { cellSize: 0.05, originX: 0, originZ: 0, width: 3, height: 1 };
  const f = createClearanceField(meta, Uint8Array.from([1, 0, 1]));
  expect(Array.from(f.clearance)).toEqual([0.05, 0, 0.05]);
});

test("step-rule fixture edges (R8 with stair entry and exit)", () => {
  const rules = load("height/step-rule.json");
  const p = rules.params;
  for (const e of rules.edges) {
    const length = p.cellSize * (e.diagonal ? Math.SQRT2 : 1);
    expect(stepAllowed(Math.abs(e.dv), p.step, length, e.fromStairs && e.toStairs, p), e.case).toBe(e.allowed);
  }
});

test("height decoding fixtures through the nav height field", () => {
  for (const name of load("height/index.json").decode) {
    const fx = load(`height/${name}.json`);
    const png = readGrayPng(new URL(`height/${fx.height.url}`, FIX));
    const hf = createHeightField({ cellSize: 0.05, originX: 0, originZ: 0, width: fx.width, height: fx.rows }, png.data, fx.height);
    for (const s of fx.samples) expect(hf.height(s.row * fx.width + s.col)).toBeCloseTo(s.height, 12);
  }
});

test("forbidden steps block edges, never cells or clearance", () => {
  const fx = fixtures.find((/** @type {any} */ f) => f.name === "step-outside-stairs");
  const g = graphFor(fx);
  const flat = createNavGraph({ meta: fx.grid, walkable: g.field.walkable, params: fx.params });
  expect(Array.from(g.safeMask)).toEqual(Array.from(flat.safeMask));
  const a = 10 * fx.grid.width + 29, b = 10 * fx.grid.width + 30; // platform edge: 0.16 m step
  expect(g.safeMask[a] && g.safeMask[b]).toBe(1);
  expect(edgeAllowed(g, a, b)).toBe(false);
});

test("reachableFrom and nearestCell", () => {
  const fx = fixtures.find((/** @type {any} */ f) => f.name === "unreachable-sealed");
  const g = graphFor(fx);
  const reach = reachableFrom(g, fx.start.row * fx.grid.width + fx.start.col);
  expect(reach[fx.goal.row * fx.grid.width + fx.goal.col]).toBe(0);
  const p = cellCentre(g, 15 * fx.grid.width + 10);
  expect(cellAt(g, p.x, p.z)).toBe(15 * fx.grid.width + 10);
  const near = nearestCell(g, 0, 0, (i) => g.safeMask[i] === 1);
  expect(g.safeMask[near]).toBe(1);
  expect(nearestCell(g, 0, 0, () => false, 1)).toBe(-1);
});
