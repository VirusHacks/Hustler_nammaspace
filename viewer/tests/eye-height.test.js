import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import { createPlayer, resetPlayer, toggleFly, updatePlayer } from "../src/controls/player.js";
import { DEFAULT_EYE_HEIGHT, parseSceneConfig } from "../src/core/scene-config.js";

const base = {
  version: 1, splat: { url: "s.ply", matrix: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] },
  spawn: { x: 0, z: 0, yaw: 0 },
};

test("older scenes without eyeHeight fall back to the old default", () =>
  expect(parseSceneConfig(base).eyeHeight).toBe(DEFAULT_EYE_HEIGHT));
test("a non-numeric eyeHeight is rejected", () =>
  expect(() => parseSceneConfig({ ...base, eyeHeight: "1.4" })).toThrow("eyeHeight"));

test("the pipeline's eye height reaches the camera: spawn, walking, reset and leaving fly mode", () => {
  const cfg = parseSceneConfig({ ...base, eyeHeight: 1.35 });
  const p = createPlayer(cfg, null);
  expect(p.y).toBe(1.35);
  updatePlayer(p, new Set(["KeyW"]), 0.05, null);
  expect(p.y).toBe(1.35);
  toggleFly(p, null);
  updatePlayer(p, new Set(["Space"]), 0.05, null);
  expect(p.y).toBeGreaterThan(1.35);
  toggleFly(p, null);
  expect(p.y).toBe(1.35);
  p.y = 3;
  resetPlayer(p);
  expect(p.y).toBe(1.35);
});

test("the published demo scene carries the demo filmer's camera height", () => {
  const scene = JSON.parse(readFileSync(new URL("../public/scenes/demo/scene.json", import.meta.url), "utf8"));
  expect(createPlayer(parseSceneConfig(scene), null).y).toBe(1.4);
});
