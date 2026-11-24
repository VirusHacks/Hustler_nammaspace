import { expect, test } from "vitest";
import { parseSceneConfig } from "../src/core/scene-config.js";

const ok = {
  version: 1, name: "d", units: "meters", eyeHeight: 1.6,
  splat: { url: "splat.ply", matrix: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] },
  spawn: { x: 1, z: 1, yaw: 0 },
};

test("accepts a scene without grid", () => expect(parseSceneConfig(ok).grid).toBeUndefined());
test("rejects a bad matrix", () =>
  expect(() => parseSceneConfig({ ...ok, splat: { url: "a", matrix: [1, 2] } })).toThrow("Invalid scene.json: splat.matrix"));
test("rejects an unknown version", () => expect(() => parseSceneConfig({ ...ok, version: 2 })).toThrow("version"));
test("rejects a grid missing cellSize", () => {
  const grid = { url: "grid.png", originX: 0, originZ: 0, width: 2, height: 2 };
  expect(() => parseSceneConfig({ ...ok, grid })).toThrow("Invalid scene.json: grid.cellSize");
});
test("rejects a tour without url", () => expect(() => parseSceneConfig({ ...ok, tour: {} })).toThrow("tour.url"));
test("rejects a layout without url", () => expect(() => parseSceneConfig({ ...ok, layout: {} })).toThrow("layout.url"));
test("mobileUrl must be a string when present", () =>
  expect(() => parseSceneConfig({ ...ok, splat: { ...ok.splat, mobileUrl: 5 } })).toThrow("splat.mobileUrl"));
test("views need a pose, FOV and aspect", () => {
  const view = { image: "views/view_01.jpg", position: [0, 1.5, 0], quaternion: [0, 0, 0, 1], fovY: 46, aspect: 1.5 };
  expect(parseSceneConfig({ ...ok, views: [view] }).views).toHaveLength(1);
  expect(() => parseSceneConfig({ ...ok, views: [{ ...view, quaternion: [0, 0, 1] }] })).toThrow("views[0]");
});
