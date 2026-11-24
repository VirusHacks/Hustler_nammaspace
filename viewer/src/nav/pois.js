// POI data (decisions D-POI, D-ROOM): merge precedence, rooms/zones as POI records with polygons, and approach
// positions (NAV-5: nearest reachable cell with clearance >= 0.30 m). Pure: no DOM, no three.js.
import { parsePois, parsePoisManual, ROOM_CATEGORIES } from "../core/contracts.js";
import { cellCentre, nearestCell } from "./astar.js";
import { NAV_EPS } from "./height.js";

/** @typedef {import("./astar.js").NavGraph} NavGraph */
/**
 * @typedef {object} Poi
 * @property {string} id
 * @property {string} label
 * @property {number[]} position scene-world [x, y, z]
 * @property {string[]} [aliases]
 * @property {string} [category]
 * @property {string} [room]
 * @property {{ x: number, z: number }} [approach]
 * @property {{ position: number[], quaternion: number[] }} [view]
 * @property {string} [source]
 * @property {string} [keyframeId]
 * @property {string} [zone]
 * @property {[number, number][]} [polygon]
 */
/** @typedef {{ version: 1, pois: Poi[] }} PoiList */
/**
 * @typedef {object} ResolvedPoi
 * @property {Poi} poi
 * @property {boolean} isRoom
 * @property {{ x: number, z: number } | null} approach navigation target (null = unreachable)
 * @property {number} approachDistance metres from the POI position to its approach point (Infinity if none)
 * @property {Poi | null} roomRecord the room/zone this POI belongs to, if its `room` names one
 */

export class PoiMergeError extends Error {
  /** @param {string} path @param {string} message */
  constructor(path, message) {
    super(`Invalid POI data: ${path} (${message})`);
    this.path = path;
  }
}

/**
 * Merge generated pois.json with pois.manual.json (POI-3): manual entries apply in file order; deleted: true
 * removes the id (also on later rebuilds); a known id gets supplied top-level fields replaced (id never changes,
 * nested objects replaced whole); an unknown id is an addition and needs label and position. Output: surviving
 * generated POIs in generated order, then additions in manual order. The result is validated as pois.json.
 * @param {unknown} generated @param {unknown} manual
 * @returns {PoiList}
 */
export function mergePois(generated, manual) {
  const wrap = (/** @type {string} */ prefix, /** @type {() => any} */ fn) => {
    try {
      return fn();
    } catch (e) {
      const err = /** @type {any} */ (e);
      throw new PoiMergeError(`${prefix}:${err.path ?? "?"}`, err.message);
    }
  };
  /** @type {PoiList} */
  const gen = generated == null ? { version: 1, pois: [] } : wrap("generated", () => parsePois(generated));
  /** @type {PoiList} */
  const man = manual == null ? { version: 1, pois: [] } : wrap("manual", () => parsePoisManual(manual));
  /** @type {Map<string, Poi>} */
  const out = new Map(gen.pois.map((p) => [p.id, { ...p }]));
  const order = gen.pois.map((p) => p.id);
  man.pois.forEach((m, i) => {
    const entry = /** @type {Poi & { deleted?: boolean }} */ (m);
    if (entry.deleted) {
      out.delete(entry.id);
      return;
    }
    const { id, deleted: _d, ...fields } = entry;
    const known = out.get(id);
    if (known) {
      out.set(id, { ...known, ...fields, id });
      return;
    }
    for (const need of /** @type {const} */ (["label", "position"])) {
      if (fields[need] === undefined) throw new PoiMergeError(`manual:pois[${i}].${need}`, "an added POI needs label and position");
    }
    out.set(id, /** @type {Poi} */ ({ id, ...fields }));
    order.push(id);
  });
  /** @type {PoiList} */
  const merged = { version: 1, pois: order.filter((id) => out.has(id)).map((id) => /** @type {Poi} */ (out.get(id))) };
  wrap("merged", () => parsePois(merged)); // e.g. a manual polygon on a non-room record
  return merged;
}

/**
 * Ray-casting point-in-polygon test (boundary points may fall either way).
 * @param {number} x @param {number} z @param {[number, number][]} poly
 */
export function pointInPolygon(x, z, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, zi] = poly[i], [xj, zj] = poly[j];
    if (zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) inside = !inside;
  }
  return inside;
}

/** @param {Poi} p */
export const isRoom = (p) => ROOM_CATEGORIES.includes(p.category ?? "");

/**
 * Resolve every POI's navigation approach point: the nearest cell (centre distance, then lowest index) that is
 * reachable from the player's walkable component and has clearance >= params.clearance. The semantic position
 * (label anchor) is never moved. POIs with no such cell are reported unreachable.
 * @param {NavGraph} g @param {Uint8Array} reachable from reachableFrom() at the spawn @param {Poi[]} pois
 * @returns {ResolvedPoi[]}
 */
export function resolvePois(g, reachable, pois) {
  const need = g.params.clearance - NAV_EPS;
  const rooms = pois.filter(isRoom);
  return pois.map((poi) => {
    const [x, , z] = poi.position;
    const target = poi.approach ?? { x, z };
    const cell = nearestCell(g, target.x, target.z, (i) => reachable[i] === 1 && g.field.clearance[i] >= need);
    const approach = cell >= 0 ? cellCentre(g, cell) : null;
    const roomRecord = poi.room ? rooms.find((r) => r.id === poi.room || r.label === poi.room) ?? null : null;
    return {
      poi, isRoom: isRoom(poi), approach,
      approachDistance: approach ? Math.hypot(approach.x - x, approach.z - z) : Infinity,
      roomRecord,
    };
  });
}

/**
 * Room/zone areas for route instructions and room clicks.
 * @param {Poi[]} pois @returns {{ id: string, label: string, polygon: [number, number][] }[]}
 */
export const roomAreas = (pois) =>
  pois.filter((p) => isRoom(p) && p.polygon).map((p) => ({ id: p.id, label: p.label, polygon: /** @type {[number, number][]} */ (p.polygon) }));

/**
 * Smallest room/zone polygon containing (x, z) (zones inside rooms win), or null.
 * @param {Poi[]} pois @param {number} x @param {number} z
 */
export function roomAt(pois, x, z) {
  let best = null, bestArea = Infinity;
  for (const p of pois) {
    if (!isRoom(p) || !p.polygon || !pointInPolygon(x, z, p.polygon)) continue;
    const a = Math.abs(polygonArea(p.polygon));
    if (a < bestArea) { best = p; bestArea = a; }
  }
  return best;
}

/** Signed shoelace area. @param {[number, number][]} poly */
export function polygonArea(poly) {
  let a = 0;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) a += (poly[j][0] + poly[i][0]) * (poly[j][1] - poly[i][1]);
  return a / 2;
}
