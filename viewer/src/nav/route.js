// Route model (Architecture 5.7): A* cell path + validated smoothed polyline, distance, ETA at 1.2 m/s, and
// turn-by-turn instructions (turns over 30 degrees, room/zone crossings from D-ROOM polygons; no door crossings,
// because scenes carry no reliable door data). Pure: no DOM, no three.js.
import { cellCentre, findPath, cellAt } from "./astar.js";
import { RING } from "./collision.js";
import { pointInPolygon } from "./pois.js";
import { smoothPath, polylineSafe } from "./smooth.js";

/** @typedef {import("./astar.js").NavGraph} NavGraph */
/** @typedef {{ x: number, z: number }} XZ */
/** @typedef {{ id: string, label: string, polygon: [number, number][] }} RoomArea */
/**
 * @typedef {object} Instruction
 * @property {"start" | "turn" | "enter" | "arrive"} kind
 * @property {number} at distance from the route start (m)
 * @property {number} waypoint index into route.points (turn/arrive), or the segment start index (enter)
 * @property {string} text
 * @property {number} [angle] signed heading change in degrees (positive = right)
 */
/**
 * @typedef {object} Route
 * @property {"ok"} status
 * @property {XZ} start the player's position when the route was planned
 * @property {XZ} end the destination approach position
 * @property {{ id: string | null, label: string }} destination
 * @property {number[]} cells original A* cell path (indices)
 * @property {number[]} kept smoothed cell indices (validated, R11)
 * @property {XZ[]} points route waypoints in scene metres (start, smoothed corners, end)
 * @property {number[]} cumulative distance from the start to each point
 * @property {number} distance total length (m)
 * @property {number} eta seconds at WALK_SPEED
 * @property {Instruction[]} instructions
 * @property {number} cost A* cost
 * @property {StartConnector} connector the validated leg from the player's position to the start cell centre (WEB-9)
 */
/**
 * @typedef {object} StartConnector
 * @property {XZ} from the player's actual position (never moved)
 * @property {XZ} to the start cell centre
 * @property {number} cell start cell index
 * @property {number} length metres (0 when the player stands on the start cell centre)
 */
/** @typedef {{ status: "unsafe-start" | "unsafe-goal" | "unreachable" | "no-start" | "invalid-start" | "no-goal", destination: { id: string | null, label: string } }} NoRoute */

export const WALK_SPEED = 1.2; // m/s (Architecture 5.7)
export const TURN_THRESHOLD = 30; // degrees
export const START_SNAP = 1.0; // m: how far the player may stand from the nearest safe cell to start a route

/** @param {XZ} a @param {XZ} b */
const dist = (a, b) => Math.hypot(b.x - a.x, b.z - a.z);

/** Heading change a->b->c in degrees, positive = turn right (looking down -Z at yaw 0, +X is right). */
export function turnAngle(/** @type {XZ} */ a, /** @type {XZ} */ b, /** @type {XZ} */ c) {
  const ux = b.x - a.x, uz = b.z - a.z, vx = c.x - b.x, vz = c.z - b.z;
  const cross = ux * vz - uz * vx, dot = ux * vx + uz * vz;
  return (Math.atan2(cross, dot) * 180) / Math.PI;
}

/** @param {number} angle */
export function turnText(angle) {
  const side = angle > 0 ? "right" : "left";
  const a = Math.abs(angle);
  if (a > 135) return `Turn sharply ${side}`;
  if (a > 60) return `Turn ${side}`;
  return `Bear ${side}`;
}

/** @param {number} m */
export const formatDistance = (m) => (m < 10 ? `${(Math.round(m * 10) / 10).toFixed(1)} m` : `${Math.round(m)} m`);
/** @param {number} s */
export const formatEta = (s) => (s < 60 ? `${Math.max(1, Math.round(s))} s` : `${Math.round(s / 60)} min`);

/**
 * Turn and room-crossing instructions along a polyline.
 * @param {XZ[]} points @param {number[]} cumulative @param {string} destLabel @param {RoomArea[]} rooms
 * @returns {Instruction[]}
 */
export function buildInstructions(points, cumulative, destLabel, rooms = []) {
  /** @type {Instruction[]} */
  const out = [{ kind: "start", at: 0, waypoint: 0, text: `Head towards ${destLabel}` }];
  /** @type {Instruction[]} */
  const middle = [];
  for (let k = 1; k < points.length - 1; k++) {
    const angle = turnAngle(points[k - 1], points[k], points[k + 1]);
    if (Math.abs(angle) > TURN_THRESHOLD) middle.push({ kind: "turn", at: cumulative[k], waypoint: k, angle, text: turnText(angle) });
  }
  if (rooms.length) {
    /** @param {XZ} p */
    const roomOf = (p) => rooms.find((r) => pointInPolygon(p.x, p.z, r.polygon))?.id ?? null;
    const STEP = 0.1;
    let current = roomOf(points[0]);
    for (let k = 1; k < points.length; k++) {
      const a = points[k - 1], b = points[k], len = dist(a, b);
      for (let s = STEP; s <= len + 1e-9; s += STEP) {
        const t = Math.min(1, s / len);
        const here = roomOf({ x: a.x + (b.x - a.x) * t, z: a.z + (b.z - a.z) * t });
        if (here !== current) {
          if (here) {
            const room = /** @type {RoomArea} */ (rooms.find((r) => r.id === here));
            middle.push({ kind: "enter", at: cumulative[k - 1] + t * len, waypoint: k - 1, text: `Enter ${room.label}` });
          }
          current = here;
        }
      }
    }
  }
  middle.sort((p, q) => p.at - q.at);
  out.push(...middle);
  out.push({ kind: "arrive", at: cumulative[points.length - 1], waypoint: points.length - 1, text: `Arrive at ${destLabel}` });
  return out;
}

/**
 * Plan a route from the player's position to a destination approach position.
 * @param {NavGraph} g @param {XZ} from @param {XZ} to
 * @param {{ id?: string | null, label: string, rooms?: RoomArea[], reachable?: Uint8Array }} dest
 * @returns {Route | NoRoute}
 */
export function planRoute(g, from, to, dest) {
  const destination = { id: dest.id ?? null, label: dest.label };
  const snap = snapStart(g, from);
  if (snap.status !== "ok") return { status: snap.status, destination };
  const start = snap.connector.cell;
  const goal = cellAt(g, to.x, to.z);
  if (goal < 0) return { status: "no-goal", destination };
  const res = findPath(g, start, goal);
  if (res.status !== "ok") return { status: res.status, destination };
  const kept = smoothPath(g, res.path);
  if (!polylineSafe(g, kept)) throw new Error("smoothing produced an unsafe segment"); // guard: never expected
  const centres = kept.map((i) => cellCentre(g, i));
  // The validated polyline runs between safe cell centres. The first leg (player -> start cell centre, at most
  // START_SNAP) is walked under the normal collision rules; the route ends at the approach cell centre.
  const points = dist(from, centres[0]) < 0.01 ? centres : [{ x: from.x, z: from.z }, ...centres];
  // points[0] -> points[1] is exactly snap.connector (validated by snapStart); the player is never moved.
  const cumulative = [0];
  for (let k = 1; k < points.length; k++) cumulative.push(cumulative[k - 1] + dist(points[k - 1], points[k]));
  const distance = cumulative[cumulative.length - 1];
  return {
    status: "ok", start: { x: from.x, z: from.z }, end: points[points.length - 1], destination,
    cells: res.path, kept, points, cumulative, distance, eta: distance / WALK_SPEED,
    instructions: buildInstructions(points, cumulative, dest.label, dest.rooms ?? []),
    cost: res.cost, connector: snap.connector,
  };
}

/**
 * Cells whose closed square touches the segment (x0, z0) -> (x1, z1): an exact, conservative traversal (a point
 * on a shared edge or corner touches every cell sharing it). Calls visit(col, row) and stops when it returns false.
 * @param {import("./clearance.js").GridMeta} meta @param {number} x0 @param {number} z0 @param {number} x1 @param {number} z1
 * @param {(col: number, row: number) => boolean} visit
 * @returns {boolean} false if visit stopped the traversal
 */
export function segmentCells(meta, x0, z0, x1, z1, visit) {
  const cs = meta.cellSize;
  const u0 = (x0 - meta.originX) / cs, v0 = (z0 - meta.originZ) / cs, u1 = (x1 - meta.originX) / cs, v1 = (z1 - meta.originZ) / cs;
  const umin = Math.min(u0, u1), umax = Math.max(u0, u1);
  for (let c = Math.ceil(umin) - 1; c <= Math.floor(umax); c++) {
    // Part of the segment inside column c's closed x-range [c, c + 1].
    const a = Math.max(c, umin), b = Math.min(c + 1, umax);
    if (a > b) continue;
    let va, vb;
    if (u1 === u0) { va = v0; vb = v1; } else {
      va = v0 + ((a - u0) / (u1 - u0)) * (v1 - v0);
      vb = v0 + ((b - u0) / (u1 - u0)) * (v1 - v0);
    }
    const vmin = Math.min(va, vb), vmax = Math.max(va, vb);
    for (let r = Math.ceil(vmin) - 1; r <= Math.floor(vmax); r++) if (!visit(c, r)) return false;
  }
  return true;
}

/**
 * Can the player walk straight from `from` to `to` under the existing collision model (WEB-9)? The footprint is the
 * player circle as collision.js tests it: the centre plus the 8 RING points at the agent radius. Each of the 9
 * points is swept continuously along its path; every cell it touches must be walkable (grid value 1) and inside the
 * grid, so blocked, unknown and out-of-grid cells are never crossed. Nothing is sampled. (The full disk between
 * ring points is not modelled: that is the WEB-10 clearance/collision parity item, deferred to M7/M8.)
 * @param {NavGraph} g @param {XZ} from @param {XZ} to
 */
export function connectorClear(g, from, to) {
  const { width, height } = g.meta;
  const walkable = g.field.walkable;
  const r = g.params.agentRadius;
  const ok = (/** @type {number} */ c, /** @type {number} */ row) => c >= 0 && row >= 0 && c < width && row < height && walkable[row * width + c] === 1;
  for (const [ox, oz] of [[0, 0], ...RING.map(([cx, cz]) => [cx * r, cz * r])]) {
    if (!segmentCells(g.meta, from.x + ox, from.z + oz, to.x + ox, to.z + oz, ok)) return false;
  }
  return true;
}

/**
 * Route start (WEB-9, conditionally approved start snap with the mandatory safety requirement). Candidates are the
 * safe cells (R2) whose centres lie within START_SNAP of the player, in a fixed order: distance, then cell index.
 * The first candidate with a validated connector (connectorClear) is the start. The player's position is preserved
 * and the connector becomes the first route leg, so the player is never teleported, never routed across a wall or
 * through unknown space, and never relocated into a region they cannot walk to.
 * @param {NavGraph} g @param {XZ} from
 * @returns {{ status: "ok", connector: StartConnector, tried: number } | { status: "no-start" | "invalid-start", tried: number }}
 *   no-start: no safe cell within START_SNAP; invalid-start: safe cells exist but none has a safe connection
 */
export function snapStart(g, from) {
  const cs = g.meta.cellSize;
  const reach = Math.ceil(START_SNAP / cs) + 1;
  const c0 = Math.floor((from.x - g.meta.originX) / cs), r0 = Math.floor((from.z - g.meta.originZ) / cs);
  /** @type {[number, number][]} [distance, index] */
  const candidates = [];
  for (let r = Math.max(0, r0 - reach); r <= Math.min(g.height - 1, r0 + reach); r++) {
    for (let c = Math.max(0, c0 - reach); c <= Math.min(g.width - 1, c0 + reach); c++) {
      const i = r * g.width + c;
      if (g.safeMask[i] !== 1) continue;
      const p = cellCentre(g, i);
      const d = dist(from, p);
      if (d <= START_SNAP) candidates.push([d, i]);
    }
  }
  if (!candidates.length) return { status: "no-start", tried: 0 };
  candidates.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  let tried = 0;
  for (const [d, i] of candidates) {
    tried += 1;
    const to = cellCentre(g, i);
    if (connectorClear(g, from, to)) return { status: "ok", tried, connector: { from: { x: from.x, z: from.z }, to, cell: i, length: d } };
  }
  return { status: "invalid-start", tried };
}

/**
 * Where the player is along a route: closest point on the polyline, how far off the route, distance left and the
 * next instruction. Remaining distance = distance to that closest point + the polyline length after it.
 * @param {Route} route @param {XZ} pos
 */
export function progress(route, pos) {
  let best = { offRoute: Infinity, along: 0, seg: 0 };
  const P = route.points;
  for (let k = 1; k < P.length; k++) {
    const a = P[k - 1], b = P[k];
    const vx = b.x - a.x, vz = b.z - a.z, len2 = vx * vx + vz * vz;
    const t = len2 ? Math.max(0, Math.min(1, ((pos.x - a.x) * vx + (pos.z - a.z) * vz) / len2)) : 0;
    const qx = a.x + vx * t, qz = a.z + vz * t;
    const d = Math.hypot(pos.x - qx, pos.z - qz);
    if (d < best.offRoute) best = { offRoute: d, along: route.cumulative[k - 1] + t * Math.sqrt(len2), seg: k - 1 };
  }
  const remaining = Math.max(0, route.distance - best.along) + best.offRoute;
  const next = route.instructions.find((i) => i.kind !== "start" && i.at > best.along + 0.05) ?? route.instructions[route.instructions.length - 1];
  return { ...best, remaining, eta: remaining / WALK_SPEED, next, toNext: Math.max(0, next.at - best.along) };
}
