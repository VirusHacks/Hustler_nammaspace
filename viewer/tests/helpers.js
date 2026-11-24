import { expect } from "vitest";
import { createGrid } from "../src/nav/grid.js";

// 20×20 cells of 0.1 m at origin (0,0); column 10 (x∈[1.0,1.1]) blocked
export const wallGrid = () => {
  const w = new Uint8Array(400).fill(1);
  for (let r = 0; r < 20; r++) w[r * 20 + 10] = 0;
  return createGrid({ cellSize: 0.1, originX: 0, originZ: 0, width: 20, height: 20 }, w);
};
export const blockedGrid = () =>
  createGrid({ cellSize: 0.1, originX: 0, originZ: 0, width: 20, height: 20 }, new Uint8Array(400));
export const cfgAt = (x, z) => ({ eyeHeight: 1.6, spawn: { x, z, yaw: 0 } });
export const near = (a, b) => {
  expect(a.x).toBeCloseTo(b.x, 5);
  expect(a.z).toBeCloseTo(b.z, 5);
};
