import { expect, test } from "vitest";
import { createGrid, gridFromImageData } from "../src/nav/grid.js";

const g = createGrid({ cellSize: 1, originX: 0, originZ: 0, width: 4, height: 3 }, new Uint8Array(12).fill(1));

test("inside is walkable", () => expect(g.isWalkable(0.5, 0.5)).toBe(true));
test("out of bounds is blocked", () => {
  expect(g.isWalkable(-0.1, 0.5)).toBe(false);
  expect(g.isWalkable(4.0, 0.5)).toBe(false);
});
test("worldToCell floors", () => expect(g.worldToCell(1.99, 0)).toEqual({ col: 1, row: 0 }));
test("cellToWorld gives cell centres", () => expect(g.cellToWorld(1, 2)).toEqual({ x: 1.5, z: 2.5 }));
test("image threshold", () => {
  // 4×1 RGBA: R = 255, 128, 127, 0
  const img = { width: 4, height: 1, data: new Uint8ClampedArray([255,0,0,255, 128,0,0,255, 127,0,0,255, 0,0,0,255]) };
  const gi = gridFromImageData({ cellSize: 1, originX: 0, originZ: 0, width: 4, height: 1 }, img);
  expect([0.5, 1.5, 2.5, 3.5].map((x) => gi.isWalkable(x, 0.5))).toEqual([true, true, false, false]);
});
