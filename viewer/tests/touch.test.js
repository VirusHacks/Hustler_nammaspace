import { expect, test } from "vitest";
import { analogMove } from "../src/controls/input.js";
import { inJoystickZone, joystickVector } from "../src/controls/touch.js";
import { near } from "./helpers.js";

const o = { x: 100, y: 500 };
test("centre is idle", () => expect(joystickVector(o, o)).toEqual({ fwd: 0, strafe: 0 }));
test("full push up is full forward", () => {
  const v = joystickVector(o, { x: 100, y: 440 });
  expect(v.fwd).toBeCloseTo(1);
  expect(v.strafe).toBeCloseTo(0);
});
test("dead zone ignores jitter", () => expect(joystickVector(o, { x: 105, y: 500 })).toEqual({ fwd: 0, strafe: 0 }));
test("over-push clamps to the rim", () => {
  const v = joystickVector(o, { x: 300, y: 500 });
  expect(v.strafe).toBeCloseTo(1);
  expect(v.fwd).toBeCloseTo(0);
});
test("joystick lives bottom-left", () => {
  expect(inJoystickZone(10, 790, 390, 800)).toBe(true);
  expect(inJoystickZone(380, 790, 390, 800)).toBe(false);
  expect(inJoystickZone(10, 100, 390, 800)).toBe(false);
});
test("analog move scales with the push", () => near(analogMove(0.5, 0, 0), { x: 0, z: -0.5 }));
