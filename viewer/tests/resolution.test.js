import { expect, test } from "vitest";
import { createResolutionController } from "../src/rendering/resolution.js";

const run = (c, frameMs, seconds) => {
  let r;
  for (let t = 0; t < seconds * 1000; t += frameMs) r = c.update(frameMs);
  return r;
};
test("slow frames lower the resolution", () => expect(run(createResolutionController(), 33, 2)).toBeLessThan(1.5));
test("fast frames raise it back, never above max", () => {
  const r = run(createResolutionController({ start: 1.0 }), 16, 3);
  expect(r).toBeGreaterThan(1.0);
  expect(r).toBeLessThanOrEqual(1.5);
});
test("never drops below min", () => expect(run(createResolutionController(), 100, 20)).toBeGreaterThanOrEqual(0.6));
