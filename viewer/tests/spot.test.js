import { expect, test } from "vitest";
import { decodeSpot, encodeSpot } from "../src/ui/spot.js";

test("roundtrip keeps 2 decimals for position, 3 for angles", () =>
  expect(decodeSpot(encodeSpot({ x: 1.234, z: -5.678, yaw: 0.12345, pitch: -0.2 }))).toEqual({ x: 1.23, z: -5.68, yaw: 0.123, pitch: -0.2 }));
test("yaw is wrapped to keep links short", () => expect(decodeSpot(encodeSpot({ x: 0, z: 0, yaw: 7, pitch: 0 })).yaw).toBeCloseTo(7 - 2 * Math.PI, 3));
test("malformed hashes are ignored", () => {
  for (const h of ["#@1,2", "#foo", "", undefined, "#@a,b,c,d"]) expect(decodeSpot(h)).toBeNull();
});
