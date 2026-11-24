import { expect, test } from "vitest";
import { createPlayer, resetPlayer, toggleFly, updatePlayer } from "../src/controls/player.js";
import { cfgAt, wallGrid } from "./helpers.js";

const G = wallGrid();

test("dt is clamped", () => {
  const p = createPlayer(cfgAt(0.5, 1), G);
  updatePlayer(p, new Set(["KeyD"]), 1.0, G, { accel: Infinity });
  expect(p.x).toBeCloseTo(0.5 + 1.4 * 0.05);
});
test("sprint doubles", () => {
  const p = createPlayer(cfgAt(0.3, 1), G);
  updatePlayer(p, new Set(["KeyD", "ShiftLeft"]), 0.05, G, { accel: Infinity });
  expect(p.x).toBeCloseTo(0.3 + 2.8 * 0.05);
});
test("walking holds eye height", () => {
  const p = createPlayer(cfgAt(0.5, 1), G);
  updatePlayer(p, new Set(["KeyW", "Space"]), 0.05, G);
  expect(p.y).toBe(1.6);
});
test("fly ignores walls and rises", () => {
  const p = createPlayer(cfgAt(0.5, 1), G);
  p.fly = true;
  for (let i = 0; i < 40; i++) updatePlayer(p, new Set(["KeyD", "Space"]), 0.05, G, { accel: Infinity });
  expect(p.x).toBeGreaterThan(1.2);
  expect(p.y).toBeGreaterThan(1.6);
});
test("no grid means no collision", () => {
  const p = createPlayer(cfgAt(0.5, 1), null);
  for (let i = 0; i < 40; i++) updatePlayer(p, new Set(["KeyD"]), 0.05, null, { accel: Infinity });
  expect(p.x).toBeGreaterThan(1.2);
});
test("blocked spawn moves to nearest walkable", () => {
  const p = createPlayer(cfgAt(1.05, 1), G);
  expect(G.isWalkable(p.x, p.z)).toBe(true);
});
test("leaving fly mode lands on walkable floor at eye height", () => {
  const p = createPlayer(cfgAt(0.5, 1), G);
  toggleFly(p, G);
  p.x = 1.05; // hovering above the wall
  p.y = 3;
  toggleFly(p, G);
  expect(p.fly).toBe(false);
  expect(p.y).toBe(1.6);
  expect(G.isWalkable(p.x, p.z)).toBe(true);
});
test("reset returns to spawn", () => {
  const p = createPlayer(cfgAt(0.5, 1), G);
  updatePlayer(p, new Set(["KeyS"]), 0.05, G);
  resetPlayer(p);
  expect([p.x, p.z, p.yaw]).toEqual([0.5, 1, 0]);
});

const none = new Set();
test("inertia: starts slow, reaches walking speed", () => {
  const p = createPlayer(cfgAt(0.3, 0.3), G);
  updatePlayer(p, new Set(["KeyS"]), 0.05, G);
  expect(p.z - 0.3).toBeLessThan(1.4 * 0.05);
  for (let i = 0; i < 20; i++) updatePlayer(p, new Set(["KeyS"]), 0.05, G);
  const z0 = p.z;
  updatePlayer(p, new Set(["KeyS"]), 0.05, G);
  expect(p.z - z0).toBeCloseTo(1.4 * 0.05, 2);
});
test("walks to a clicked target and clears it on arrival", () => {
  const p = createPlayer(cfgAt(0.3, 1), G);
  p.target = { x: 0.7, z: 1.5 };
  for (let i = 0; i < 100; i++) updatePlayer(p, none, 0.05, G);
  expect(Math.hypot(p.x - 0.7, p.z - 1.5)).toBeLessThanOrEqual(0.2);
  expect(p.target).toBeNull();
});
test("a target behind a wall stops at the wall and gives up", () => {
  const p = createPlayer(cfgAt(0.5, 1), G);
  p.target = { x: 1.6, z: 1 };
  for (let i = 0; i < 60; i++) updatePlayer(p, none, 0.05, G);
  expect(p.x).toBeLessThanOrEqual(0.75 + 1e-6);
  expect(p.target).toBeNull();
});
test("a movement key cancels the target", () => {
  const p = createPlayer(cfgAt(0.5, 1), G);
  p.target = { x: 0.5, z: 1.8 };
  updatePlayer(p, new Set(["KeyW"]), 0.05, G);
  expect(p.target).toBeNull();
});
test("touch joystick walks at a speed scaled by the push", () => {
  const p = createPlayer(cfgAt(0.5, 1.7), G);
  p.analog = { fwd: 1, strafe: 0 };
  for (let i = 0; i < 20; i++) updatePlayer(p, none, 0.05, G, { accel: Infinity });
  expect(p.z).toBeCloseTo(1.7 - 1.4, 5);
});
