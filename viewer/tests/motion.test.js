import { expect, test } from "vitest";
import { floorPointFromRay, headBob, isClick, scrollTarget, smoothVelocity, targetVector } from "../src/controls/motion.js";
import { near } from "./helpers.js";

test("velocity eases to > 95% of target within 0.5 s", () => {
  let v = { x: 0, z: 0 };
  for (let i = 0; i < 50; i++) v = smoothVelocity(v, { x: 1.4, z: 0 }, 0.01);
  expect(v.x).toBeGreaterThan(0.95 * 1.4);
});
test("dt 0 leaves velocity unchanged", () => near(smoothVelocity({ x: 1, z: 2 }, { x: 0, z: 0 }, 0), { x: 1, z: 2 }));
test("infinite accel is instant, even with dt 0", () => near(smoothVelocity({ x: 0, z: 0 }, { x: 1, z: -1 }, 0, Infinity), { x: 1, z: -1 }));

test("head bob starts at 0 and stays within amplitude", () => {
  expect(headBob(0)).toBe(0);
  for (let d = 0; d < 5; d += 0.05) expect(Math.abs(headBob(d))).toBeLessThanOrEqual(0.02 + 1e-12);
});

test("ray hits the floor", () => {
  const s = Math.SQRT1_2;
  near(floorPointFromRay({ x: 0, y: 1.6, z: 0 }, { x: 0, y: -s, z: -s }), { x: 0, z: -1.6 });
});
test("ray pointing up misses", () => expect(floorPointFromRay({ x: 0, y: 1.6, z: 0 }, { x: 0, y: 0.5, z: -0.8 })).toBeNull());
test("ray hitting beyond max distance misses", () => {
  const d = { x: 0, y: -0.01, z: -1 };
  const n = Math.hypot(d.x, d.y, d.z);
  expect(floorPointFromRay({ x: 0, y: 1.6, z: 0 }, { x: d.x / n, y: d.y / n, z: d.z / n })).toBeNull();
});

test("target vector is a unit vector until arrival", () => {
  near(targetVector({ x: 0, z: 0 }, { x: 3, z: 4 }), { x: 0.6, z: 0.8 });
  near(targetVector({ x: 0, z: 0 }, { x: 0.1, z: 0 }), { x: 0, z: 0 });
});

test("scroll up walks the target forward, clamped", () => {
  near(scrollTarget({ x: 0, z: 0, yaw: 0 }, -100), { x: 0, z: -0.3 });
  near(scrollTarget({ x: 0, z: 0, yaw: 0 }, -10000), { x: 0, z: -1.5 });
  near(scrollTarget({ x: 0, z: 0, yaw: 0, target: { x: 0, z: -1 } }, -100), { x: 0, z: -1.3 }); // accumulates
});

test("click vs drag", () => {
  expect(isClick({ x: 0, y: 0, t: 0 }, { x: 0, y: 0, t: 100 })).toBe(true);
  expect(isClick({ x: 0, y: 0, t: 0 }, { x: 10, y: 0, t: 100 })).toBe(false);
  expect(isClick({ x: 0, y: 0, t: 0 }, { x: 0, y: 0, t: 500 })).toBe(false);
});
