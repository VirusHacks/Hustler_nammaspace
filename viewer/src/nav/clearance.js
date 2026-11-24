// Clearance field (RULES.md R1): for every walkable cell, cellSize * sqrt(d2), where d2 is the exact squared cell
// distance from the cell centre to the nearest non-walkable cell centre. The ring of cells just outside the grid
// counts as non-walkable (unknown = blocked). Computed once per effective grid with an exact separable Euclidean
// distance transform (Felzenszwalb & Huttenlocher), O(cells), not all-cells-against-all-obstacles.

/** @typedef {{ cellSize: number, originX: number, originZ: number, width: number, height: number }} GridMeta */
/**
 * @typedef {object} ClearanceField
 * @property {GridMeta} meta
 * @property {Uint8Array} walkable 1 = walkable, row-major (index = row * width + col)
 * @property {Float64Array} d2 squared distance in cells to the nearest blocked centre (0 for blocked cells)
 * @property {Float64Array} clearance metres (0 for blocked cells)
 */

const BIG = 1e15; // stands in for +infinity; real d2 values stay far below it

/**
 * Exact 1-D squared distance transform of f (lower envelope of parabolas), written into out.
 * @param {Float64Array} f @param {number} n @param {Float64Array} out
 * @param {Int32Array} v scratch @param {Float64Array} z scratch
 */
function dt1d(f, n, out, v, z) {
  let k = 0;
  v[0] = 0;
  z[0] = -Infinity;
  z[1] = Infinity;
  for (let q = 1; q < n; q++) {
    let s = (f[q] + q * q - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k]);
    while (s <= z[k]) {
      k--;
      s = (f[q] + q * q - (f[v[k]] + v[k] * v[k])) / (2 * q - 2 * v[k]);
    }
    k++;
    v[k] = q;
    z[k] = s;
    z[k + 1] = Infinity;
  }
  k = 0;
  for (let q = 0; q < n; q++) {
    while (z[k + 1] < q) k++;
    const d = q - v[k];
    out[q] = d * d + f[v[k]];
  }
}

/**
 * Squared distance (in cells) from each cell to the nearest non-walkable cell centre, with a blocked outside ring.
 * @param {number} width @param {number} height @param {ArrayLike<number>} walkable
 * @returns {Float64Array}
 */
export function squaredDistanceField(width, height, walkable) {
  const W = width + 2, H = height + 2; // padded with the blocked outside ring
  const g = new Float64Array(W * H);
  for (let r = 0; r < H; r++) {
    for (let c = 0; c < W; c++) {
      const inside = r > 0 && c > 0 && r <= height && c <= width;
      g[r * W + c] = inside && walkable[(r - 1) * width + (c - 1)] === 1 ? BIG : 0;
    }
  }
  const n = Math.max(W, H);
  const f = new Float64Array(n), out = new Float64Array(n), z = new Float64Array(n + 1);
  const v = new Int32Array(n);
  for (let c = 0; c < W; c++) { // columns
    for (let r = 0; r < H; r++) f[r] = g[r * W + c];
    dt1d(f, H, out, v, z);
    for (let r = 0; r < H; r++) g[r * W + c] = out[r];
  }
  for (let r = 0; r < H; r++) { // rows
    for (let c = 0; c < W; c++) f[c] = g[r * W + c];
    dt1d(f, W, out, v, z);
    for (let c = 0; c < W; c++) g[r * W + c] = out[c];
  }
  const d2 = new Float64Array(width * height);
  for (let r = 0; r < height; r++) for (let c = 0; c < width; c++) d2[r * width + c] = g[(r + 1) * W + (c + 1)];
  return d2;
}

/**
 * Clearance field for a walkability grid. Cache it per effective grid; it never changes while the grid doesn't.
 * @param {GridMeta} meta @param {Uint8Array} walkable
 * @returns {ClearanceField}
 */
export function createClearanceField(meta, walkable) {
  if (walkable.length !== meta.width * meta.height) throw new Error("walkable size does not match grid metadata");
  const d2 = squaredDistanceField(meta.width, meta.height, walkable);
  const clearance = new Float64Array(d2.length);
  for (let i = 0; i < d2.length; i++) clearance[i] = walkable[i] === 1 ? meta.cellSize * Math.sqrt(d2[i]) : 0;
  return { meta, walkable, d2, clearance };
}
