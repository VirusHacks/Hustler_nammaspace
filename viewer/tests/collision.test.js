import { expect, test } from "vitest";
import { circleWalkable, findNearestWalkable, resolveMove } from "../src/nav/collision.js";
import { blockedGrid, near, wallGrid } from "./helpers.js";

const G = wallGrid();

test("free move", () => near(resolveMove(G, { x: 0.3, z: 1 }, { x: 0.1, z: 0 }), { x: 0.4, z: 1 }));
test("wall stops", () => {
  const p = resolveMove(G, { x: 0.5, z: 1 }, { x: 1, z: 0 });
  expect(p.x).toBeLessThanOrEqual(0.75 + 1e-6);
  expect(p.x).toBeGreaterThan(0.65);
});
test("slides along wall", () => {
  const p = resolveMove(G, { x: 0.5, z: 1 }, { x: 1, z: 0.3 });
  expect(p.x).toBeLessThanOrEqual(0.75 + 1e-6);
  expect(p.z).toBeCloseTo(1.3);
});
test("no tunneling on huge delta", () =>
  expect(resolveMove(G, { x: 0.5, z: 1 }, { x: 5, z: 0 }).x).toBeLessThanOrEqual(0.75 + 1e-6));
test("nearest walkable from inside wall", () => {
  const p = findNearestWalkable(G, 1.05, 1.0);
  expect(circleWalkable(G, p.x, p.z, 0.25)).toBe(true);
  expect(Math.hypot(p.x - 1.05, p.z - 1)).toBeLessThan(0.5);
});
test("nearest walkable gives up", () => expect(findNearestWalkable(blockedGrid(), 1, 1)).toBeNull());
