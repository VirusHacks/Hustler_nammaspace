// Deterministic 2.5D grid A* (RULES.md R0-R8, decisions D-NAV / D-HEIGHT). Pure: no DOM, no three.js.
// Every expression mirrors shared/fixtures/navigation/reference.py in IEEE-754 binary64 and in the same order, so
// the viewer reproduces the shared expected cell paths exactly (and AStar.swift must too, M8).
import { createClearanceField } from "./clearance.js";
import { NAV_EPS, createHeightField, stepAllowed } from "./height.js";
import { RING } from "./collision.js";

/** @typedef {import("./clearance.js").GridMeta} GridMeta */
/** @typedef {import("./clearance.js").ClearanceField} ClearanceField */
/**
 * @typedef {object} NavParams
 * @property {number} agentRadius 0.25 m
 * @property {number} clearance POI approach clearance, 0.30 m
 * @property {number} maxRise 0.18 m
 * @property {number} riseWindow 0.30 m
 * @property {number} clearanceWeight 0.5
 * @property {number} heightWeight 2
 */
/**
 * @typedef {object} NavGraph
 * @property {GridMeta} meta
 * @property {number} width
 * @property {number} height
 * @property {NavParams} params
 * @property {ClearanceField} field
 * @property {ReturnType<typeof createHeightField>} heights
 * @property {Uint8Array} stairs
 * @property {Uint8Array} safeMask 1 = safe cell (R2)
 * @property {Uint8Array} walkable 1 = walkable cell (grid.png)
 * @property {Uint8Array} footprint 1 = the agent footprint (centre + 8 RING points at agentRadius) at the cell centre
 *   lies in walkable cells: the collision model of manual movement and auto-walk (WEB-10, M7)
 * @property {number} orth edge length of an orthogonal step (m)
 * @property {number} diag edge length of a diagonal step (m)
 */
/**
 * @typedef {{ status: "ok", path: number[], cost: number, expanded: number }
 *   | { status: "unsafe-start" | "unsafe-goal" | "unreachable", path: null, cost: null, expanded: number }} PathResult
 */

/** @type {NavParams} */
export const NAV_DEFAULTS = Object.freeze({
  agentRadius: 0.25, clearance: 0.3, maxRise: 0.18, riseWindow: 0.3, clearanceWeight: 0.5, heightWeight: 2.0,
});

/** R4 neighbour order (dcol, drow): up-left, up, up-right, left, right, down-left, down, down-right. */
export const NEIGHBOURS = /** @type {const} */ ([[-1, -1], [0, -1], [1, -1], [-1, 0], [1, 0], [-1, 1], [0, 1], [1, 1]]);

/**
 * Build the navigation graph for one effective grid. Cache it; it changes only when the grid does.
 * @param {object} o
 * @param {GridMeta} o.meta
 * @param {Uint8Array} o.walkable 1 = walkable (grid.png > 127); unknown and blocked are 0
 * @param {ClearanceField} [o.field] precomputed clearance for this walkable array
 * @param {Uint8Array | null} [o.heightValues] raw height.png values, or null for a flat scene
 * @param {{ origin: number, step: number } | null} [o.heightMeta]
 * @param {Uint8Array | null} [o.stairs] stair-area mask (rectMask of edits.json stairs)
 * @param {Partial<NavParams>} [o.params]
 * @returns {NavGraph}
 */
export function createNavGraph({ meta, walkable, field, heightValues = null, heightMeta = null, stairs = null, params = {} }) {
  const p = { ...NAV_DEFAULTS, ...params };
  const f = field ?? createClearanceField(meta, walkable);
  const n = meta.width * meta.height;
  const safeMask = new Uint8Array(n);
  for (let i = 0; i < n; i++) safeMask[i] = walkable[i] === 1 && f.clearance[i] > p.agentRadius + NAV_EPS ? 1 : 0;
  const g = {
    meta, width: meta.width, height: meta.height, params: p, field: f,
    heights: createHeightField(meta, heightValues, heightMeta),
    stairs: stairs ?? new Uint8Array(n), safeMask, walkable, footprint: new Uint8Array(n),
    orth: meta.cellSize, diag: meta.cellSize * Math.SQRT2,
  };
  for (let i = 0; i < n; i++) {
    if (safeMask[i] !== 1) continue;
    const c = i % meta.width, r = (i - c) / meta.width;
    g.footprint[i] = footprintClear(g, meta.originX + (c + 0.5) * meta.cellSize, meta.originZ + (r + 0.5) * meta.cellSize) ? 1 : 0;
  }
  return g;
}

/**
 * WEB-10 (M7): the one footprint rule every consumer shares. The agent at (x, z) is valid when its centre and the 8
 * RING points at agentRadius lie in walkable grid cells: exactly the collision model of manual movement and auto-walk
 * (collision.js circleWalkable). A* edges, smoothing and route validation apply it at both cell centres and at the
 * half-cell substep in between, on top of R2 clearance, so the planner never routes the agent where it cannot walk.
 * @param {{ meta: GridMeta, walkable: Uint8Array, params: NavParams }} g @param {number} x @param {number} z
 */
export function footprintClear(g, x, z) {
  const { originX, originZ, cellSize: cs, width, height } = g.meta;
  const r = g.params.agentRadius;
  const inside = (/** @type {number} */ px, /** @type {number} */ pz) => {
    const c = Math.floor((px - originX) / cs), rr = Math.floor((pz - originZ) / cs);
    return c >= 0 && rr >= 0 && c < width && rr < height && g.walkable[rr * width + c] === 1;
  };
  if (!inside(x, z)) return false;
  for (const [cx, cz] of RING) if (!inside(x + cx * r, z + cz * r)) return false;
  return true;
}

/** @param {NavGraph} g @param {number} c @param {number} r */
export const isSafe = (g, c, r) => c >= 0 && r >= 0 && c < g.width && r < g.height && g.safeMask[r * g.width + c] === 1;

/**
 * Is the single move a -> b (8-neighbours) legal? R2 (both safe), R4 (no corner cutting), R8 (step rule).
 * @param {NavGraph} g @param {number} a @param {number} b
 */
export function edgeAllowed(g, a, b) {
  const w = g.width;
  const ac = a % w, ar = (a - ac) / w, bc = b % w, br = (b - bc) / w;
  const dc = bc - ac, dr = br - ar;
  if (Math.max(Math.abs(dc), Math.abs(dr)) !== 1) return false;
  if (!isSafe(g, bc, br) || !isSafe(g, ac, ar)) return false;
  const diagonal = dc !== 0 && dr !== 0;
  if (diagonal && !(isSafe(g, ac + dc, ar) && isSafe(g, ac, ar + dr))) return false;
  // WEB-10: the shared footprint at both centres and at the half-cell substep (the edge midpoint)
  if (g.footprint[a] !== 1 || g.footprint[b] !== 1) return false;
  const cs = g.meta.cellSize;
  if (!footprintClear(g, g.meta.originX + (ac + 0.5 + dc / 2) * cs, g.meta.originZ + (ar + 0.5 + dr / 2) * cs)) return false;
  return stepAllowed(g.heights.dv(a, b), g.heights.meta.step, diagonal ? g.diag : g.orth, g.stairs[a] === 1 && g.stairs[b] === 1, g.params);
}

/**
 * R5 edge cost: L * (1 + clearanceWeight / min(clearance(a), clearance(b))) + heightWeight * (abs(dv) * step).
 * @param {NavGraph} g @param {number} a @param {number} b
 */
export function edgeCost(g, a, b) {
  const w = g.width;
  const diagonal = a % w !== b % w && Math.floor(a / w) !== Math.floor(b / w);
  const length = diagonal ? g.diag : g.orth;
  const c = g.field.clearance;
  const ce = Math.min(c[a], c[b]);
  return length * (1.0 + g.params.clearanceWeight / ce) + g.params.heightWeight * (g.heights.dv(a, b) * g.heights.meta.step);
}

/**
 * R6 octile heuristic: (dmax - dmin) * L_orth + dmin * L_diag.
 * @param {NavGraph} g @param {number} a @param {number} goal
 */
export function heuristic(g, a, goal) {
  const w = g.width;
  const dx = Math.abs((a % w) - (goal % w));
  const dy = Math.abs(Math.floor(a / w) - Math.floor(goal / w));
  return (Math.max(dx, dy) - Math.min(dx, dy)) * g.orth + Math.min(dx, dy) * g.diag;
}

/** Binary min-heap of [f, h, index] ordered lexicographically (R7). */
class OpenSet {
  constructor() {
    /** @type {number[]} */ this.f = [];
    /** @type {number[]} */ this.h = [];
    /** @type {number[]} */ this.i = [];
  }
  get size() { return this.i.length; }
  /** @param {number} a @param {number} b */
  less(a, b) {
    if (this.f[a] !== this.f[b]) return this.f[a] < this.f[b];
    if (this.h[a] !== this.h[b]) return this.h[a] < this.h[b];
    return this.i[a] < this.i[b];
  }
  /** @param {number} a @param {number} b */
  swap(a, b) {
    [this.f[a], this.f[b]] = [this.f[b], this.f[a]];
    [this.h[a], this.h[b]] = [this.h[b], this.h[a]];
    [this.i[a], this.i[b]] = [this.i[b], this.i[a]];
  }
  /** @param {number} f @param {number} h @param {number} i */
  push(f, h, i) {
    this.f.push(f); this.h.push(h); this.i.push(i);
    let k = this.i.length - 1;
    while (k > 0) {
      const parent = (k - 1) >> 1;
      if (!this.less(k, parent)) break;
      this.swap(k, parent);
      k = parent;
    }
  }
  /** @returns {number} cell index of the smallest entry */
  pop() {
    const top = this.i[0];
    const last = this.i.length - 1;
    this.swap(0, last);
    this.f.pop(); this.h.pop(); this.i.pop();
    let k = 0;
    for (;;) {
      const l = 2 * k + 1, r = l + 1;
      let m = k;
      if (l < this.i.length && this.less(l, m)) m = l;
      if (r < this.i.length && this.less(r, m)) m = r;
      if (m === k) break;
      this.swap(k, m);
      k = m;
    }
    return top;
  }
}

/**
 * Deterministic A* from cell index `start` to `goal` (R7): open set ordered by (f, h, index); g and parent replaced
 * only by a strictly lower g; closed cells never reopened; unsafe start or goal -> no path.
 * @param {NavGraph} g @param {number} start @param {number} goal
 * @returns {PathResult}
 */
export function findPath(g, start, goal) {
  const w = g.width;
  if (g.safeMask[start] !== 1) return { status: "unsafe-start", path: null, cost: null, expanded: 0 };
  if (g.safeMask[goal] !== 1) return { status: "unsafe-goal", path: null, cost: null, expanded: 0 };
  const n = g.width * g.height;
  const gScore = new Float64Array(n).fill(Infinity);
  const parent = new Int32Array(n).fill(-1);
  const closed = new Uint8Array(n);
  const open = new OpenSet();
  gScore[start] = 0.0;
  const h0 = heuristic(g, start, goal);
  open.push(0.0 + h0, h0, start);
  let expanded = 0;
  while (open.size) {
    const cur = open.pop();
    if (closed[cur]) continue; // stale entry
    if (cur === goal) {
      const path = [];
      for (let k = cur; k !== -1; k = parent[k]) path.push(k);
      path.reverse();
      return { status: "ok", path, cost: gScore[cur], expanded };
    }
    closed[cur] = 1;
    expanded++;
    const c = cur % w, r = (cur - c) / w;
    for (const [dc, dr] of NEIGHBOURS) {
      const nc = c + dc, nr = r + dr;
      if (nc < 0 || nr < 0 || nc >= w || nr >= g.height) continue;
      const nb = nr * w + nc;
      if (!edgeAllowed(g, cur, nb) || closed[nb]) continue;
      const ng = gScore[cur] + edgeCost(g, cur, nb);
      if (ng < gScore[nb]) {
        gScore[nb] = ng;
        parent[nb] = cur;
        const hn = heuristic(g, nb, goal);
        open.push(ng + hn, hn, nb);
      }
    }
  }
  return { status: "unreachable", path: null, cost: null, expanded };
}

/**
 * Every cell reachable from `start` through legal edges (the walkable component the player can use).
 * @param {NavGraph} g @param {number} start
 * @returns {Uint8Array} 1 = reachable
 */
export function reachableFrom(g, start) {
  const n = g.width * g.height;
  const seen = new Uint8Array(n);
  if (g.safeMask[start] !== 1) return seen;
  const stack = [start];
  seen[start] = 1;
  const w = g.width;
  while (stack.length) {
    const cur = /** @type {number} */ (stack.pop());
    const c = cur % w, r = (cur - c) / w;
    for (const [dc, dr] of NEIGHBOURS) {
      const nc = c + dc, nr = r + dr;
      if (nc < 0 || nr < 0 || nc >= w || nr >= g.height) continue;
      const nb = nr * w + nc;
      if (!seen[nb] && edgeAllowed(g, cur, nb)) {
        seen[nb] = 1;
        stack.push(nb);
      }
    }
  }
  return seen;
}

/** @param {NavGraph} g @param {number} i @returns {{x: number, z: number}} cell centre in scene metres */
export function cellCentre(g, i) {
  const c = i % g.width, r = (i - c) / g.width;
  return { x: g.meta.originX + (c + 0.5) * g.meta.cellSize, z: g.meta.originZ + (r + 0.5) * g.meta.cellSize };
}

/** @param {NavGraph} g @param {number} x @param {number} z @returns {number} cell index, or -1 outside the grid */
export function cellAt(g, x, z) {
  const c = Math.floor((x - g.meta.originX) / g.meta.cellSize), r = Math.floor((z - g.meta.originZ) / g.meta.cellSize);
  return c >= 0 && r >= 0 && c < g.width && r < g.height ? r * g.width + c : -1;
}

/**
 * Nearest cell (by centre distance, then lowest index) to (x, z) that satisfies `accept`. Searches rings outward up
 * to maxDist metres. Returns -1 when none.
 * @param {NavGraph} g @param {number} x @param {number} z @param {(i: number) => boolean} accept @param {number} [maxDist]
 */
export function nearestCell(g, x, z, accept, maxDist = Infinity) {
  const cs = g.meta.cellSize;
  const c0 = Math.floor((x - g.meta.originX) / cs), r0 = Math.floor((z - g.meta.originZ) / cs);
  const maxRing = Math.min(Math.ceil(maxDist / cs) + 1, Math.max(g.width, g.height) + Math.abs(c0) + Math.abs(r0));
  let best = -1, bestD = Infinity;
  for (let ring = 0; ring <= maxRing; ring++) {
    if (best !== -1 && (ring - 1) * cs > bestD) break; // no farther ring can beat it
    for (let r = r0 - ring; r <= r0 + ring; r++) {
      if (r < 0 || r >= g.height) continue;
      const edge = r === r0 - ring || r === r0 + ring;
      for (let c = c0 - ring; c <= c0 + ring; c += edge ? 1 : 2 * ring || 1) {
        if (c < 0 || c >= g.width) continue;
        const i = r * g.width + c;
        if (!accept(i)) continue;
        const p = cellCentre(g, i);
        const d = Math.hypot(p.x - x, p.z - z);
        if (d > maxDist) continue;
        if (d < bestD || (d === bestD && i < best)) { best = i; bestD = d; }
      }
    }
  }
  return best;
}
