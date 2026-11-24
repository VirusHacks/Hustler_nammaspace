import { readdirSync, readFileSync, rmSync } from "node:fs";
import { join, resolve } from "node:path";
import { defineConfig } from "vite";
import { nammaEditorPlugin } from "./src/editor/save-server.js";
import { scenePackagesPlugin } from "./build/scene-packages.js";

const LEGACY_ROOT = resolve(import.meta.dirname, "public/scenes");
// M5-A: the one scene list (NAMMA_SCENE_INDEX replaces it for explicit development workflows and hosting tests),
// the immutable package root and the build channel (production unless NAMMA_SCENE_CHANNEL=development).
const SCENE_INDEX = resolve(process.env.NAMMA_SCENE_INDEX ?? join(LEGACY_ROOT, "index.json"));
const SCENES_ROOT = resolve(process.env.NAMMA_SCENES_ROOT ?? resolve(import.meta.dirname, "../scenes"));
const CHANNEL = process.env.NAMMA_SCENE_CHANNEL ?? "production";

// Ship only the scenes listed in the scene index. Local-only scenes (git-ignored, e.g. third-party
// test data) still work with `npm run dev`, but never reach dist/ or a deployment.
function publishedScenesOnly() {
  let scenesDir;
  return {
    name: "published-scenes-only",
    apply: "build",
    configResolved(config) {
      scenesDir = resolve(config.root, config.build.outDir, "scenes");
    },
    closeBundle() {
      const index = JSON.parse(readFileSync(SCENE_INDEX, "utf8"));
      const keep = new Set(index.scenes.map((s) => s.name));
      for (const entry of readdirSync(scenesDir, { withFileTypes: true })) {
        if (entry.isDirectory() && !keep.has(entry.name)) {
          rmSync(join(scenesDir, entry.name), { recursive: true });
          console.log(`published-scenes-only: left out scenes/${entry.name} (not in scenes/index.json)`);
        }
      }
    },
  };
}

export default defineConfig({
  base: "./", // works on any static host and sub-path
  build: { chunkSizeWarningLimit: 4000 }, // Spark bundles its WASM sorter (~1 MB gzipped)
  // nammaEditorPlugin: dev server in mode "edit" only (npm run edit); never part of a build or preview.
  // scenePackagesPlugin runs after publishedScenesOnly: it adds the versioned packages and writes the deployed index.
  plugins: [publishedScenesOnly(), scenePackagesPlugin({ indexPath: SCENE_INDEX, scenesRoot: SCENES_ROOT, legacyRoot: LEGACY_ROOT, channel: CHANNEL }),
    nammaEditorPlugin({ scenesRoot: LEGACY_ROOT })],
  test: { environment: "node" },
});
