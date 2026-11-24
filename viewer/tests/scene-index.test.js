import { existsSync, readFileSync } from "node:fs";
import { expect, test } from "vitest";
import { parseSceneIndex, sceneLinks } from "../src/core/scene-config.js";

const SCENES = new URL("../public/scenes/", import.meta.url);
const PACKAGES = new URL("../../scenes/", import.meta.url);
const index = JSON.parse(readFileSync(new URL("index.json", SCENES), "utf8"));

test("published index is valid and its default is listed", () => {
  expect(parseSceneIndex(index).default).toBe(index.default);
});
test("every published scene has a scene.json on disk", () => {
  for (const scene of index.scenes) {
    const paths = scene.versions?.map((/** @type {{path: string}} */ version) => new URL(`${version.path}scene.json`, PACKAGES))
      ?? [new URL(`${scene.name}/scene.json`, SCENES)];
    for (const path of paths) expect(existsSync(path), path.pathname).toBe(true);
  }
});
test("rejects a default that is not in the list", () =>
  expect(() => parseSceneIndex({ default: "home", scenes: [{ name: "demo" }] })).toThrow("default"));
test("rejects a missing scene list", () => expect(() => parseSceneIndex({ default: "demo" })).toThrow("scenes"));
test("links point at ?scene= and prefer the title", () =>
  expect(sceneLinks({ scenes: [{ name: "a b", title: "A" }, { name: "c" }] })).toEqual([
    { label: "A", href: "?scene=a%20b" },
    { label: "c", href: "?scene=c" },
  ]));
