// Editor document model (pure). Holds the two files the editor may write (Architecture 6.3):
//   pois.manual.json  manual POI and room/zone changes (D-POI merge precedence, D-ROOM polygons)
//   edits.json        blocker lines/rects, clear rects, stair areas (applied by the grid stage on rebuild)
// Every operation returns a new state; validate() runs the shared contract validators and the merge.
import { parseEdits, parsePoisManual, polygonProblem } from "../core/contracts.js";
import { mergePois, pointInPolygon } from "../nav/pois.js";

/** @typedef {import("../nav/pois.js").Poi} Poi */
/** @typedef {{ id: string, deleted?: boolean } & Partial<Poi>} ManualEntry */
/** @typedef {{ version: number, pois: ManualEntry[] }} ManualDoc */
/** @typedef {[number, number, number, number]} Rect */
/** @typedef {{ version: number, blockers?: any[], clears?: any[], stairs?: any[] }} EditsDoc */
/** @typedef {{ generated: any, manual: ManualDoc, edits: EditsDoc }} EditorDoc */
/** @typedef {"blockers" | "clears" | "stairs"} EditKind */

/** @param {any} generated @param {any} manual @param {any} edits @returns {EditorDoc} */
export function createDoc(generated, manual, edits) {
  return {
    generated: generated ?? { version: 1, pois: [] },
    manual: structuredClone(manual ?? { version: 1, pois: [] }),
    edits: structuredClone(edits ?? { version: 1 }),
  };
}

/** Lowercase slug for a label. @param {string} label */
export const slugify = (label) =>
  label.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 56) || "place";

/** Every id ever used by this scene (generated, manual, tombstones): new ids never reuse one. @param {EditorDoc} d */
export function usedIds(d) {
  return new Set([...(d.generated.pois ?? []).map((/** @type {Poi} */ p) => p.id), ...d.manual.pois.map((p) => p.id)]);
}

/** A stable new id from a label. @param {EditorDoc} d @param {string} label */
export function newId(d, label) {
  const used = usedIds(d);
  const base = slugify(label);
  if (!used.has(base)) return base;
  for (let n = 2; ; n++) if (!used.has(`${base}-${n}`)) return `${base}-${n}`;
}

/** Merged POIs as the viewer will show them. @param {EditorDoc} d */
export const merged = (d) => mergePois(d.generated, d.manual).pois;

/**
 * Upsert manual fields for an id (supplied top-level fields replace generated ones, POI-3).
 * @param {EditorDoc} d @param {string} id @param {Partial<Poi>} fields @returns {EditorDoc}
 */
export function setFields(d, id, fields) {
  const pois = d.manual.pois.slice();
  const i = pois.findIndex((p) => p.id === id);
  /** @type {ManualEntry} */
  const entry = i >= 0 ? { ...pois[i], ...fields, id } : { id, ...fields };
  // A cleared field is removed, so the in-memory merge equals what reloads from disk (JSON drops undefined).
  for (const k of /** @type {(keyof ManualEntry)[]} */ (Object.keys(entry))) if (entry[k] === undefined) delete entry[k];
  if (i >= 0) pois[i] = entry; else pois.push(entry);
  return { ...d, manual: { version: 1, pois } };
}

/**
 * Add a POI or room/zone (a manual addition with a new stable id).
 * @param {EditorDoc} d @param {{ label: string, position: number[] } & Partial<Poi>} poi
 * @returns {{ doc: EditorDoc, id: string }}
 */
export function addPoi(d, poi) {
  const id = newId(d, poi.label);
  return { doc: { ...d, manual: { version: 1, pois: [...d.manual.pois, { ...poi, id, source: poi.source ?? "manual" }] } }, id };
}

/** Delete with an approved tombstone (deleted: true), which also suppresses the id on later rebuilds. @param {EditorDoc} d @param {string} id */
export function deletePoi(d, id) {
  const pois = d.manual.pois.filter((p) => p.id !== id);
  pois.push({ id, deleted: true });
  return { ...d, manual: { version: 1, pois } };
}

/**
 * A label anchor inside a polygon: the vertex average when inside, else the midpoint of the widest horizontal
 * chord through the polygon's vertical middle.
 * @param {[number, number][]} poly @returns {[number, number]}
 */
export function polygonAnchor(poly) {
  const cx = poly.reduce((s, p) => s + p[0], 0) / poly.length, cz = poly.reduce((s, p) => s + p[1], 0) / poly.length;
  if (pointInPolygon(cx, cz, poly)) return [cx, cz];
  const zs = poly.map((p) => p[1]);
  const z = (Math.min(...zs) + Math.max(...zs)) / 2;
  /** @type {number[]} */
  const xs = [];
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, zi] = poly[i], [xj, zj] = poly[j];
    if ((zi > z) !== (zj > z)) xs.push(xi + ((z - zi) * (xj - xi)) / (zj - zi));
  }
  xs.sort((a, b) => a - b);
  let best = [cx, cz], width = -1;
  for (let k = 0; k + 1 < xs.length; k += 2) if (xs[k + 1] - xs[k] > width) { width = xs[k + 1] - xs[k]; best = [(xs[k] + xs[k + 1]) / 2, z]; }
  return /** @type {[number, number]} */ (best);
}

/**
 * Add a room or zone polygon (D-ROOM). Throws with a reason when the polygon is invalid.
 * @param {EditorDoc} d @param {string} label @param {"room" | "zone"} kind @param {[number, number][]} polygon @param {number} [labelHeight]
 */
export function addRoom(d, label, kind, polygon, labelHeight = 2.2) {
  const why = polygonProblem(polygon);
  if (why) throw new Error(why);
  const [x, z] = polygonAnchor(polygon);
  return addPoi(d, { label, category: kind, polygon: polygon.map(([a, b]) => [round(a), round(b)]), position: [round(x), labelHeight, round(z)] });
}

/** @param {number} v */
const round = (v) => Math.round(v * 1000) / 1000;

/** Normalise two corners to an ordered rect. @param {[number, number]} a @param {[number, number]} b @returns {Rect} */
export const rectFrom = (a, b) => [round(Math.min(a[0], b[0])), round(Math.min(a[1], b[1])), round(Math.max(a[0], b[0])), round(Math.max(a[1], b[1]))];

/**
 * Add a spatial edit. Rects smaller than one grid cell (5 cm) are rejected as accidental.
 * @param {EditorDoc} d @param {EditKind} kind @param {{ rect?: Rect, line?: [[number, number], [number, number]], width?: number }} shape
 */
export function addEdit(d, kind, shape) {
  if (shape.rect && (shape.rect[2] - shape.rect[0] < 0.05 || shape.rect[3] - shape.rect[1] < 0.05)) throw new Error("rectangle is smaller than one 5 cm cell");
  if (shape.line && Math.hypot(shape.line[1][0] - shape.line[0][0], shape.line[1][1] - shape.line[0][1]) < 0.05) throw new Error("line is shorter than one 5 cm cell");
  if (shape.line && kind !== "blockers") throw new Error("only blockers can be lines");
  const list = [...(d.edits[kind] ?? []), shape.line ? { line: shape.line.map((p) => p.map(round)), width: shape.width ?? 0.1 } : { rect: shape.rect }];
  return { ...d, edits: { ...d.edits, version: 1, [kind]: list } };
}

/** @param {EditorDoc} d @param {EditKind} kind @param {number} index */
export function removeEdit(d, kind, index) {
  const list = (d.edits[kind] ?? []).filter((/** @type {any} */ _, /** @type {number} */ i) => i !== index);
  const edits = { ...d.edits, [kind]: list };
  if (!list.length) delete edits[kind];
  return { ...d, edits };
}

/**
 * Validate both files with the shared contracts and the merge. Returns problems (empty = savable).
 * @param {EditorDoc} d @returns {string[]}
 */
export function validate(d) {
  /** @type {string[]} */
  const out = [];
  try { parsePoisManual(d.manual); } catch (e) { out.push(/** @type {Error} */ (e).message); }
  try { parseEdits(d.edits); } catch (e) { out.push(/** @type {Error} */ (e).message); }
  if (!out.length) {
    try { mergePois(d.generated, d.manual); } catch (e) { out.push(/** @type {Error} */ (e).message); }
  }
  return out;
}

/** Pretty JSON exactly as saved. @param {unknown} obj */
export const serialize = (obj) => `${JSON.stringify(obj, null, 1)}\n`;
