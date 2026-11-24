// Height utilities for 2.5D navigation (RULES.md R8-R10, decisions D-HEIGHT). Pure functions.
// M1 scope: decoding, stair-area rasterisation and the edge step rule used by the shared fixtures. Scenes without
// height metadata are flat (every value 0). Production floor-following and height-map generation are M7.
import { decodeHeight } from "../core/contracts.js";

/** @typedef {import("./clearance.js").GridMeta} GridMeta */
/** @typedef {{ origin: number, step: number }} HeightMeta */
/** @typedef {[number, number, number, number]} Rect [x0, z0, x1, z1] in scene metres */

export const NAV_EPS = 1e-9; // NAV-14: only for the safe, approach and step comparisons

/**
 * Height field over the grid. `values` are raw 8-bit height.png samples (row-major), or null for a flat scene.
 * @param {GridMeta} meta @param {Uint8Array | null} values @param {HeightMeta | null} heightMeta
 */
export function createHeightField(meta, values, heightMeta) {
  if (values && values.length !== meta.width * meta.height) throw new Error("height.png size does not match the grid");
  const hm = heightMeta ?? { origin: 0, step: 0.02 };
  return {
    meta: hm,
    flat: !values,
    /** @param {number} i */
    value: (i) => (values ? values[i] : 0),
    /** Floor height (m) of cell i; only meaningful where the grid is walkable (R10). @param {number} i */
    height: (i) => decodeHeight(values ? values[i] : 0, hm),
    /** abs(dv) between two cells, in height.png steps. @param {number} a @param {number} b */
    dv: (a, b) => (values ? Math.abs(values[b] - values[a]) : 0),
  };
}

/**
 * Stair-area mask (R9, the existing rasterize_blockers rule): a cell is inside a rect when its centre lies within
 * half a cell of the rect.
 * @param {GridMeta} meta @param {Rect[]} rects
 * @returns {Uint8Array}
 */
export function rectMask(meta, rects) {
  const { width, height, cellSize: cs, originX, originZ } = meta;
  const out = new Uint8Array(width * height);
  const half = cs / 2;
  for (const [x0, z0, x1, z1] of rects) {
    for (let r = 0; r < height; r++) {
      const z = originZ + (r + 0.5) * cs;
      if (z < z0 - half || z > z1 + half) continue;
      for (let c = 0; c < width; c++) {
        const x = originX + (c + 0.5) * cs;
        if (x >= x0 - half && x <= x1 + half) out[r * width + c] = 1;
      }
    }
  }
  return out;
}

/**
 * Step rule R8 for one edge: ordinary edges allow maxRise * length / riseWindow; only when both endpoints are
 * stair-area cells is the per-step limit maxRise. dh = abs(dv) * step. Forbidden = blocked edge, never a blocked cell.
 * @param {number} dvAbs @param {number} step @param {number} length @param {boolean} bothStairs
 * @param {{ maxRise: number, riseWindow: number }} p
 */
export function stepAllowed(dvAbs, step, length, bothStairs, p) {
  const dh = dvAbs * step;
  if (bothStairs) return dh <= p.maxRise + NAV_EPS;
  return dh <= (p.maxRise * length) / p.riseWindow + NAV_EPS;
}
