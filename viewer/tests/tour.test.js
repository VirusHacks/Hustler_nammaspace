import { expect, test } from "vitest";
import { createTour } from "../src/ui/tour.js";

const p = (x, z, yaw = 0) => ({ x, y: 1.6, z, yaw, pitch: 0 });
const line = createTour([p(0, 0), p(2, 0, 1)], 0.8);

test("duration is length / speed", () => expect(line.duration).toBeCloseTo(2.5));
test("starts at the first point", () => expect(line.sample(0)).toEqual(p(0, 0)));
test("ends at the last point and clamps past the end", () => expect(line.sample(99)).toEqual(p(2, 0, 1)));
test("interpolates position and angles", () => {
  const m = line.sample(1.25);
  expect(m.x).toBeCloseTo(1);
  expect(m.yaw).toBeCloseTo(0.5);
});
test("nearestTime resumes from where you stand", () => {
  const t = createTour([p(0, 0), p(1, 0), p(2, 0), p(3, 0)], 1);
  expect(t.nearestTime(2.1, 0.4)).toBeCloseTo(2);
});
