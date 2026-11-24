// The viewer consumes the shared navigation and height fixtures (shared/fixtures). M0 checks that the fixtures load
// through the viewer's existing grid semantics and decode identically; A* conformance arrives with nav/astar.js (M1).
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { decodeHeight, parseEdits } from "../src/core/contracts.js";
import { gridFromImageData } from "../src/nav/grid.js";
import { readGrayPng, toImageData } from "./png.js";

const FIX = new URL("../../shared/fixtures/", import.meta.url);
const load = (/** @type {string} */ rel) => JSON.parse(readFileSync(new URL(rel, FIX), "utf8"));
const navIndex = load("navigation/index.json");
const fixtures = navIndex.paths.map((/** @type {string} */ n) => load(`navigation/${n}.json`));

describe.each(fixtures.map((/** @type {any} */ f) => [f.name, f]))("navigation fixture %s", (_, fx) => {
  const png = readGrayPng(new URL(`navigation/${fx.grid.url}`, FIX));
  const grid = gridFromImageData(fx.grid, toImageData(png));

  test("grid.png decodes to the text rows through the viewer's grid semantics", () => {
    expect([png.width, png.height]).toEqual([fx.grid.width, fx.grid.height]);
    fx.rows.forEach((/** @type {string} */ row, /** @type {number} */ r) => {
      for (let c = 0; c < row.length; c++) {
        const { x, z } = grid.cellToWorld(c, r);
        expect(grid.isWalkable(x, z), `${c},${r} '${row[c]}'`).toBe(row[c] === "."); // unknown '?' is blocked
      }
    });
  });

  test("expected result is well formed", () => {
    const { start, goal, expected } = fx;
    if (!expected.reachable) {
      expect(expected.path).toBeUndefined();
      return;
    }
    const path = expected.path;
    expect(path[0]).toEqual([start.col, start.row]);
    expect(path.at(-1)).toEqual([goal.col, goal.row]);
    for (let i = 1; i < path.length; i++) {
      const [dc, dr] = [path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]];
      expect(Math.max(Math.abs(dc), Math.abs(dr))).toBe(1); // 8-connected steps
    }
    for (const [c, r] of path) expect(fx.rows[r][c]).toBe(".");
    expect(expected.cost).toBeGreaterThanOrEqual(expected.length); // the clearance term only adds (0 in hand cases)
  });

  if (fx.height) {
    test("height.png matches the listed values and decodes with origin + value * step", () => {
      const h = readGrayPng(new URL(`navigation/${fx.height.url}`, FIX));
      const values = fx.heightValues.flatMap((/** @type {string} */ row) => row.split(" ").map(Number));
      expect(Array.from(h.data)).toEqual(values);
      expect(decodeHeight(h.data[0], fx.height)).toBe(fx.height.origin + h.data[0] * fx.height.step);
    });
  }
  if (fx.edits) test("edits are a valid edits.json", () => expect(() => parseEdits(fx.edits)).not.toThrow());
});

describe("height fixtures", () => {
  const index = load("height/index.json");
  test.each(index.decode)("%s decodes to the expected heights", (name) => {
    const fx = load(`height/${name}.json`);
    const png = readGrayPng(new URL(`height/${fx.height.url}`, FIX));
    expect([png.width, png.height]).toEqual([fx.width, fx.rows]);
    for (const s of fx.samples) {
      const v = png.data[s.row * png.width + s.col];
      expect(v).toBe(s.value);
      expect(decodeHeight(v, fx.height)).toBeCloseTo(s.height, 12);
    }
  });
  test("step-rule fixture (approved R8/R9) is present for M7, with stair entry and exit cases", () => {
    const rules = load(`height/${index.stepRule}.json`);
    expect(rules.rules).toEqual(["R8", "R9"]);
    expect(rules.edges.length).toBeGreaterThanOrEqual(18);
    expect(rules.edges.some((/** @type {any} */ e) => !e.fromStairs && e.toStairs)).toBe(true);
    expect(rules.edges.some((/** @type {any} */ e) => e.fromStairs && !e.toStairs)).toBe(true);
  });
});
