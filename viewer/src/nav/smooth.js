// Safe path smoothing (RULES.md R11): line-of-sight string pulling over the A* cell path. The straight segment
// between two cell centres is converted to the sequence of grid moves it implies (orthogonal steps, or one diagonal
// step where it passes exactly through a cell corner); a shortcut is accepted only if every one of those moves is a
// legal edge under R2, R4 (a diagonal needs both side cells safe) and R8. The A* path is left untouched; the
// smoothed polyline is a separate, validated representation.
import { edgeAllowed } from "./astar.js";

/** @typedef {import("./astar.js").NavGraph} NavGraph */

/**
 * Cells crossed by the segment between the centres of cells (c0, r0) and (c1, r1), in order, as a chain of
 * single grid moves: consecutive cells are orthogonal neighbours, except where the segment passes exactly through a
 * cell corner, which is one diagonal move (its two side cells are checked by edgeAllowed, R4).
 * @param {number} c0 @param {number} r0 @param {number} c1 @param {number} r1
 * @returns {[number, number][]}
 */
export function supercover(c0, r0, c1, r1) {
  /** @type {[number, number][]} */
  const out = [[c0, r0]];
  const dx = c1 - c0, dy = r1 - r0;
  const sx = Math.sign(dx), sy = Math.sign(dy);
  const ax = Math.abs(dx), ay = Math.abs(dy);
  const ddx = 2 * ax, ddy = 2 * ay;
  let x = c0, y = r0;
  if (ddx >= ddy) {
    let errPrev = ax, err = ax;
    for (let i = 0; i < ax; i++) {
      x += sx;
      err += ddy;
      if (err > ddx) {
        y += sy;
        err -= ddx;
        if (err + errPrev < ddx) out.push([x, y - sy]);
        else if (err + errPrev > ddx) out.push([x - sx, y]);
        // else: exact corner crossing -> one diagonal move
      }
      out.push([x, y]);
      errPrev = err;
    }
  } else {
    let errPrev = ay, err = ay;
    for (let i = 0; i < ay; i++) {
      y += sy;
      err += ddx;
      if (err > ddy) {
        x += sx;
        err -= ddy;
        if (err + errPrev < ddy) out.push([x - sx, y]);
        else if (err + errPrev > ddy) out.push([x, y - sy]);
        // else: exact corner crossing -> one diagonal move
      }
      out.push([x, y]);
      errPrev = err;
    }
  }
  return out;
}

/**
 * Can the agent walk straight from the centre of cell a to the centre of cell b?
 * @param {NavGraph} g @param {number} a @param {number} b
 */
export function lineOfSight(g, a, b) {
  const w = g.width;
  const cells = supercover(a % w, Math.floor(a / w), b % w, Math.floor(b / w));
  for (const [c, r] of cells) {
    if (c < 0 || r < 0 || c >= w || r >= g.height || g.safeMask[r * w + c] !== 1) return false;
  }
  for (let k = 1; k < cells.length; k++) {
    const p = cells[k - 1], q = cells[k];
    if (!edgeAllowed(g, p[1] * w + p[0], q[1] * w + q[0])) return false; // R2 + R4 + R8 for this move
  }
  return true;
}

/**
 * Greedy string pulling: from each kept cell, extend to the farthest following path cell still in line of sight
 * (stopping at the first failure, which keeps the result deterministic and close to the A* corridor).
 * @param {NavGraph} g @param {number[]} path A* cell indices
 * @returns {number[]} kept cell indices (first and last always kept)
 */
export function smoothPath(g, path) {
  if (path.length <= 2) return [...path];
  const out = [path[0]];
  let i = 0;
  while (i < path.length - 1) {
    let j = i + 1;
    while (j + 1 < path.length && lineOfSight(g, path[i], path[j + 1])) j++;
    out.push(path[j]);
    i = j;
  }
  return out;
}

/**
 * Validate a smoothed polyline against the graph (every segment in line of sight). Used by tests and as a guard.
 * @param {NavGraph} g @param {number[]} kept
 */
export const polylineSafe = (g, kept) => kept.every((c, k) => k === 0 || lineOfSight(g, kept[k - 1], c));
