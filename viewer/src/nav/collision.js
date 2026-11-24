// Player = circle on the walkability grid. Moves slide along walls and never skip a cell.

/** The 8 footprint points of the player circle (unit offsets), also used to validate route start connectors (WEB-9). */
export const RING = Array.from({ length: 8 }, (_, k) => [Math.cos((k * Math.PI) / 4), Math.sin((k * Math.PI) / 4)]);

/** @typedef {{ isWalkable: (x: number, z: number) => boolean, meta: { cellSize: number, width: number, height: number }, worldToCell: (x: number, z: number) => { col: number, row: number }, cellToWorld: (c: number, r: number) => { x: number, z: number }, stepOk?: (x0: number, z0: number, x1: number, z1: number) => boolean, floorAt?: (x: number, z: number) => number }} CollisionGrid */

/** @param {CollisionGrid} grid @param {number} x @param {number} z @param {number} r */
export function circleWalkable(grid, x, z, r) {
  if (!grid.isWalkable(x, z)) return false;
  return RING.every(([cx, cz]) => grid.isWalkable(x + cx * r, z + cz * r));
}

/** @param {CollisionGrid} grid @param {{ x: number, z: number }} pos @param {{ x: number, z: number }} delta @param {number} [radius] */
export function resolveMove(grid, pos, delta, radius = 0.25) {
  const maxStep = grid.meta.cellSize / 2;
  const n = Math.max(1, Math.ceil(Math.hypot(delta.x, delta.z) / maxStep));
  let { x, z } = pos;
  for (let i = 0; i < n; i++) {
    const nx = x + delta.x / n;
    if (circleWalkable(grid, nx, z, radius) && (!grid.stepOk || grid.stepOk(x, z, nx, z))) x = nx;
    const nz = z + delta.z / n;
    if (circleWalkable(grid, x, nz, radius) && (!grid.stepOk || grid.stepOk(x, z, x, nz))) z = nz;
  }
  return { x, z };
}

/** @param {CollisionGrid} grid @param {number} x @param {number} z @param {number} [radius] @param {number} [maxDist] */
export function findNearestWalkable(grid, x, z, radius = 0.25, maxDist = 3) {
  if (circleWalkable(grid, x, z, radius)) return { x, z };
  const { cellSize, width, height } = grid.meta;
  const c = grid.worldToCell(x, z);
  const reach = Math.ceil(maxDist / cellSize);
  /** @type {[number, { x: number, z: number }][]} */
  const candidates = [];
  for (let row = Math.max(0, c.row - reach); row <= Math.min(height - 1, c.row + reach); row++) {
    for (let col = Math.max(0, c.col - reach); col <= Math.min(width - 1, c.col + reach); col++) {
      const p = grid.cellToWorld(col, row);
      const d = Math.hypot(p.x - x, p.z - z);
      if (d <= maxDist) candidates.push([d, p]);
    }
  }
  candidates.sort((a, b) => a[0] - b[0]);
  const hit = candidates.find(([, p]) => circleWalkable(grid, p.x, p.z, radius));
  return hit ? hit[1] : null;
}
