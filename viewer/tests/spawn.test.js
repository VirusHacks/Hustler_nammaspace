// Regression (M1.0): a scene's spawn must not drop the player into a tiny or disconnected walkable pocket.
// Uses the viewer's real code path: createPlayer() snaps the spawn with findNearestWalkable(), and the player then
// moves under circleWalkable() (0.25 m circle). We flood-fill the cell centres where that circle fits.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { circleWalkable } from "../src/nav/collision.js";
import { createGrid } from "../src/nav/grid.js";
import { createPlayer } from "../src/controls/player.js";
import { readGrayPng } from "./png.js";

const ROOT = new URL("../../", import.meta.url);
const sceneDirs = readdirSync(new URL("viewer/public/scenes/", ROOT), { withFileTypes: true })
  .filter((d) => d.isDirectory() && existsSync(new URL(`viewer/public/scenes/${d.name}/scene.json`, ROOT)))
  .map((d) => `viewer/public/scenes/${d.name}/`)
  .concat(["test/sample/scene/"]);

/** @param {string} dir */
function loadScene(dir) {
  const cfg = JSON.parse(readFileSync(new URL(`${dir}scene.json`, ROOT), "utf8"));
  const png = readGrayPng(new URL(`${dir}${cfg.grid.url}`, ROOT));
  const walkable = Uint8Array.from(png.data, (v) => (v > 127 ? 1 : 0));
  return { cfg, grid: createGrid(cfg.grid, walkable) };
}

/** Connected components (4-neighbour) of cell centres where the collision circle fits. */
function circleComponents(/** @type {ReturnType<typeof createGrid>} */ grid) {
  const { width: w, height: h } = grid.meta;
  const fits = new Uint8Array(w * h);
  for (let r = 0; r < h; r++) for (let c = 0; c < w; c++) {
    const { x, z } = grid.cellToWorld(c, r);
    fits[r * w + c] = circleWalkable(grid, x, z, 0.25) ? 1 : 0;
  }
  const label = new Int32Array(w * h).fill(-1);
  const sizes = [];
  for (let i = 0; i < w * h; i++) {
    if (!fits[i] || label[i] >= 0) continue;
    const id = sizes.length;
    let n = 0;
    const stack = [i];
    label[i] = id;
    while (stack.length) {
      const k = /** @type {number} */ (stack.pop());
      n++;
      const c = k % w, r = (k - c) / w;
      for (const [dc, dr] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
        const cc = c + dc, rr = r + dr;
        if (cc < 0 || rr < 0 || cc >= w || rr >= h) continue;
        const j = rr * w + cc;
        if (fits[j] && label[j] < 0) {
          label[j] = id;
          stack.push(j);
        }
      }
    }
    sizes.push(n);
  }
  return { label, sizes };
}

describe.each(sceneDirs)("spawn in %s", (dir) => {
  const { cfg, grid } = loadScene(dir);
  const player = createPlayer(cfg, grid);
  const { label, sizes } = circleComponents(grid);
  const cell = grid.worldToCell(player.x, player.z);
  const id = label[cell.row * grid.meta.width + cell.col];
  const area = (/** @type {number} */ n) => n * grid.meta.cellSize ** 2;

  test("the snapped spawn is a position where the 0.25 m player circle fits", () => {
    expect(circleWalkable(grid, player.x, player.z, 0.25)).toBe(true);
    expect(id).toBeGreaterThanOrEqual(0);
  });
  test("the spawn is in the largest connected walkable component", () => {
    expect(sizes[id]).toBe(Math.max(...sizes));
  });
  test("the spawn's component is usefully large (>= 2 m² of standable positions)", () => {
    expect(area(sizes[id])).toBeGreaterThanOrEqual(2);
  });
});

test("the detector flags a spawn trapped in a small pocket (the pre-M1 spawn bug)", () => {
  // Synthetic 4 m x 4 m room at 5 cm cells, with a sealed pocket around the origin only slightly wider than the
  // 0.25 m player circle: the situation a Round 1 scene's spawn fell into before M1.
  const meta = { cellSize: 0.05, originX: -2, originZ: -2, width: 80, height: 80 };
  const walkable = new Uint8Array(80 * 80).fill(1);
  for (let r = 0; r < 80; r++) for (let c = 0; c < 80; c++) {
    const x = -2 + (c + 0.5) * 0.05, z = -2 + (r + 0.5) * 0.05;
    const m = Math.max(Math.abs(x), Math.abs(z));
    if (m > 0.3 && m < 0.45) walkable[r * 80 + c] = 0; // the pocket's walls
  }
  const grid = createGrid(meta, walkable);
  const trapped = createPlayer({ grid: meta, spawn: { x: 0, z: 0, yaw: 0 } }, grid);
  const { label, sizes } = circleComponents(grid);
  const c = grid.worldToCell(trapped.x, trapped.z);
  const size = sizes[label[c.row * grid.meta.width + c.col]];
  expect(size).toBeGreaterThan(0);
  expect(size).toBeLessThan(10); // a handful of positions
  expect(size).toBeLessThan(Math.max(...sizes));
});
