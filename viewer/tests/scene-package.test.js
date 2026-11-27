// M4: scene packages built by the ARKit pipeline, checked with the viewer's own code (not the pipeline's).
// Every committed package (scenes/<venue>/v<N>/) and every folder listed in NAMMA_PACKAGE_DIRS (":"-separated, for
// packages built outside the repository, e.g. by the synthetic end-to-end run) must: parse as a scene config, pass
// the shared contracts, decode grid.png at the declared size, and give every POI a reachable approach cell under the
// viewer's navigation engine (the same rule the pipeline applied at build time: an independent cross-check).
import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, test } from "vitest";
import { navParams, validateContract } from "../src/core/contracts.js";
import { parseSceneConfig } from "../src/core/scene-config.js";
import { createNavGraph, reachableFrom, nearestCell } from "../src/nav/astar.js";
import { mergePois, resolvePois } from "../src/nav/pois.js";
import { readGrayPng } from "./png.js";

const REPO = new URL("../../", import.meta.url).pathname;

function packageDirs() {
  const out = [];
  const root = path.join(REPO, "scenes");
  if (existsSync(root)) {
    for (const venue of readdirSync(root, { withFileTypes: true }).filter((d) => d.isDirectory())) {
      for (const v of readdirSync(path.join(root, venue.name), { withFileTypes: true })) {
        if (v.isDirectory() && /^v\d+$/.test(v.name)) out.push(path.join(root, venue.name, v.name));
      }
    }
  }
  for (const d of (process.env.NAMMA_PACKAGE_DIRS ?? "").split(":").filter(Boolean)) out.push(path.resolve(d));
  return out;
}

const dirs = packageDirs();
const read = (/** @type {string} */ dir, /** @type {string} */ rel) => JSON.parse(readFileSync(path.join(dir, rel), "utf8"));

describe("scene packages (viewer-side checks)", () => {
  test.skipIf(dirs.length > 0)("no scene package to check (none committed, NAMMA_PACKAGE_DIRS unset)", () => {
    expect(dirs).toEqual([]);
  });

  for (const dir of dirs) {
    describe(dir, () => {
      const raw = read(dir, "scene.json");

      test("scene.json parses (viewer scene contract)", () => {
        const cfg = parseSceneConfig(raw); // the viewer's scene contract (throws on any violation)
        expect(cfg.splat.matrix).toHaveLength(16);
        expect(raw.version).toBe(1);
      });

      test("grid.png matches the grid block; pois.json passes its contract", () => {
        const png = readGrayPng(path.join(dir, raw.grid.url));
        expect([png.width, png.height]).toEqual([raw.grid.width, raw.grid.height]);
        if (raw.pois) expect(validateContract("pois", read(dir, raw.pois.url))).toEqual([]);
        const gridJson = path.join(dir, "grid.json");
        if (existsSync(gridJson)) expect(validateContract("grid", JSON.parse(readFileSync(gridJson, "utf8")))).toEqual([]);
      });

      test.skipIf(!raw.pois)("every POI has a reachable approach under the viewer's engine", () => {
        const png = readGrayPng(path.join(dir, raw.grid.url));
        const walkable = Uint8Array.from(png.data, (v) => (v > 127 ? 1 : 0));
        const g = createNavGraph({ meta: raw.grid, walkable, params: navParams(raw) });
        const start = nearestCell(g, raw.spawn.x, raw.spawn.z, (i) => g.safeMask[i] === 1, 1.0);
        expect(start).toBeGreaterThanOrEqual(0);
        const reach = reachableFrom(g, start);
        const manual = existsSync(path.join(dir, "pois.manual.json")) ? read(dir, "pois.manual.json") : null;
        const merged = mergePois(read(dir, raw.pois.url), manual);
        const resolved = resolvePois(g, reach, merged.pois);
        const unreachable = resolved.filter((r) => r.approach === null).map((r) => r.poi.id);
        expect(unreachable).toEqual([]);
        for (const r of resolved) {
          const built = r.poi.approach; // filled by the pipeline at build time
          expect(built).toBeDefined();
          expect(r.approach?.x).toBeCloseTo(/** @type {{x: number}} */ (built).x, 6); // same cell in both engines
          expect(r.approach?.z).toBeCloseTo(/** @type {{z: number}} */ (built).z, 6);
        }
      });
    });
  }
});
