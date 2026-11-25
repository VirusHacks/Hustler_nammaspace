import { expect, test } from "vitest";
import { describeObject, layoutToBoxes, objectCorners } from "../src/rendering/layout-view.js";

const layout = {
  version: 1, ceilingHeight: 2.6,
  walls: [{ id: "w1", rect: [0, 0, 2, 0.1], height: 2.4 }],
  objects: [{ id: "o1", center: [3, 4], size: [2, 1], yaw: 0.5, height: 0.8, label: null }],
};

test("a wall rect becomes a floor-standing box", () => {
  const [w] = layoutToBoxes(layout);
  expect(w).toEqual({ id: "w1", kind: "wall", center: [1, 1.2, 0.05], size: [2, 2.4, 0.1], yaw: 0 });
});
test("an object keeps its yaw and stands on the floor", () => {
  const o = layoutToBoxes(layout)[1];
  expect(o.kind).toBe("object");
  expect(o.yaw).toBe(0.5);
  expect(o.center).toEqual([3, 0.4, 4]);
  expect(o.size).toEqual([2, 0.8, 1]);
});
test("object description", () =>
  expect(describeObject({ id: "o3", size: [1.94, 0.88], height: 0.81 })).toBe("Object o3 · 1.9 × 0.9 m · 0.8 m tall"));
test("a label replaces the generic name", () =>
  expect(describeObject({ id: "o3", size: [2, 1], height: 0.8, label: "Sofa" })).toBe("Sofa · 2.0 × 1.0 m · 0.8 m tall"));
test("footprint corners follow the three.js yaw convention", () => {
  const span = (pts, i) => Math.max(...pts.map((p) => p[i])) - Math.min(...pts.map((p) => p[i]));
  const flat = objectCorners({ center: [0, 0], size: [2, 1], yaw: 0 });
  expect(span(flat, 0)).toBeCloseTo(2);
  expect(span(flat, 1)).toBeCloseTo(1);
  const turned = objectCorners({ center: [0, 0], size: [2, 1], yaw: Math.PI / 2 }); // long axis now along z
  expect(span(turned, 0)).toBeCloseTo(1);
  expect(span(turned, 1)).toBeCloseTo(2);
});
