import { expect, test } from "vitest";
import { applyMouseLook, createKeyState, hasMovementKey, moveVector } from "../src/controls/input.js";
import { near } from "./helpers.js";

test("W at yaw 0 is -Z", () => near(moveVector(new Set(["KeyW"]), 0), { x: 0, z: -1 }));
test("W at yaw π/2 is -X", () => near(moveVector(new Set(["KeyW"]), Math.PI / 2), { x: -1, z: 0 }));
test("D at yaw 0 is +X", () => near(moveVector(new Set(["KeyD"]), 0), { x: 1, z: 0 }));
test("arrow keys work like WASD", () => near(moveVector(new Set(["ArrowUp"]), 0), { x: 0, z: -1 }));
test("diagonal is unit length", () => {
  const v = moveVector(new Set(["KeyW", "KeyD"]), 0);
  expect(Math.hypot(v.x, v.z)).toBeCloseTo(1);
});
test("opposites cancel", () => near(moveVector(new Set(["KeyW", "KeyS"]), 0), { x: 0, z: 0 }));
test("blur clears keys", () => {
  const t = new EventTarget();
  const ks = createKeyState(t);
  t.dispatchEvent(Object.assign(new Event("keydown"), { code: "KeyW" }));
  expect(ks.pressed.has("KeyW")).toBe(true);
  t.dispatchEvent(new Event("blur"));
  expect(ks.pressed.size).toBe(0);
});
test("keyup releases a key", () => {
  const t = new EventTarget();
  const ks = createKeyState(t);
  t.dispatchEvent(Object.assign(new Event("keydown"), { code: "KeyA" }));
  t.dispatchEvent(Object.assign(new Event("keyup"), { code: "KeyA" }));
  expect(ks.pressed.size).toBe(0);
});
test("pitch clamps", () => {
  const s = { yaw: 0, pitch: 0 };
  applyMouseLook(s, 0, -1e6);
  expect(s.pitch).toBeCloseTo(1.4835);
});
test("only movement keys count as movement", () => {
  expect(hasMovementKey(new Set(["KeyT", "KeyM"]))).toBe(false);
  expect(hasMovementKey(new Set(["KeyW"]))).toBe(true);
  expect(hasMovementKey(new Set(["ArrowLeft"]))).toBe(true);
});
