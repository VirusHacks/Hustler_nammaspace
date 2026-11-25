import { expect, test } from "vitest";
import { worldToMinimap } from "../src/ui/minimap.js";

const meta = { cellSize: 0.05, originX: -1, originZ: -2, width: 200, height: 100 };

test("maps corners", () => {
  expect(worldToMinimap(meta, -1, -2, 200)).toEqual({ px: 0, py: 0 });
  expect(worldToMinimap(meta, 9, 3, 200)).toEqual({ px: 200, py: 100 });
});
test("taller grids fit by height", () => {
  const tall = { ...meta, width: 50, height: 100 }; // 2.5 m × 5 m
  expect(worldToMinimap(tall, -1 + 2.5, -2 + 5, 200)).toEqual({ px: 100, py: 200 });
});
