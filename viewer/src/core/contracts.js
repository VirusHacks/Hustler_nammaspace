// Shared file contracts the viewer reads (shared/schemas): pois.json, pois.manual.json, edits.json, grid.json, plus the
// height metadata helpers. Pure functions, no DOM. Each parser throws ContractError("<contract>", "<dotted path>"),
// the same paths the Python and Swift validators report (shared/fixtures/contracts/cases.json).

/** @typedef {{ path: string, message: string }} Problem */

export class ContractError extends Error {
  /** @param {string} contract @param {string} path @param {string} [message] */
  constructor(contract, path, message = "invalid") {
    super(`Invalid ${contract}: ${path}${message === "invalid" ? "" : ` (${message})`}`);
    this.contract = contract;
    this.path = path;
  }
}

/** Architecture v1.1 §5.5 / §5.7 defaults for scene.json "nav". */
export const NAV_DEFAULTS = Object.freeze({ agentRadius: 0.25, clearance: 0.3, maxRise: 0.18, riseWindow: 0.3 });
export const HEIGHT_STEP = 0.02;
export const SLUG = /^[a-z0-9]+(-[a-z0-9]+)*$/;

/** @param {unknown} v @returns {v is number} */
export const isNum = (v) => typeof v === "number" && Number.isFinite(v);
/** @param {unknown} v */
const isPos = (v) => isNum(v) && v > 0;
/** @param {unknown} v */
const isStr = (v) => typeof v === "string";
/** @param {unknown} v @returns {v is Record<string, any>} */
const isObj = (v) => typeof v === "object" && v !== null && !Array.isArray(v);
/** @param {unknown} a @param {number} n */
export const nums = (a, n) => Array.isArray(a) && a.length === n && a.every(isNum);
/** @param {unknown} v */
const isCount = (v) => Number.isInteger(v) && /** @type {number} */ (v) >= 0;

/** @param {string} contract @returns {(path: string, msg?: string) => never} */
const failer = (contract) => (path, msg) => {
  throw new ContractError(contract, path, msg);
};

const POI_SOURCES = ["capture", "manual", "suggested"];
/** Categories that may carry a polygon (docs/decisions/M0-CONTRACTS.md, D-ROOM). */
export const ROOM_CATEGORIES = ["room", "zone"];

/** @typedef {[number, number]} XZ */

/**
 * Orientation sign of r relative to segment p->q.
 * @param {XZ} p @param {XZ} q @param {XZ} r
 */
const orient = (p, q, r) => Math.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]));
/** @param {XZ} p @param {XZ} q @param {XZ} r */
const onSeg = (p, q, r) =>
  Math.min(p[0], r[0]) <= q[0] && q[0] <= Math.max(p[0], r[0]) && Math.min(p[1], r[1]) <= q[1] && q[1] <= Math.max(p[1], r[1]);
/** @param {XZ} a @param {XZ} b @param {XZ} c @param {XZ} d */
function segmentsCross(a, b, c, d) {
  const o1 = orient(a, b, c), o2 = orient(a, b, d), o3 = orient(c, d, a), o4 = orient(c, d, b);
  if (o1 !== o2 && o3 !== o4) return true;
  return (o1 === 0 && onSeg(a, c, b)) || (o2 === 0 && onSeg(a, d, b)) || (o3 === 0 && onSeg(c, a, d)) || (o4 === 0 && onSeg(c, b, d));
}

/**
 * D-ROOM ROOM-2: null when `poly` is a valid room/zone outline, else the reason.
 * @param {unknown} poly @returns {string | null}
 */
export function polygonProblem(poly) {
  if (!Array.isArray(poly) || !poly.every((p) => nums(p, 2))) return "expected [[x, z], ...]";
  const pts = /** @type {XZ[]} */ (poly);
  const n = pts.length;
  if (n < 3) return "polygon needs at least 3 vertices";
  if (new Set(pts.map((p) => `${p[0]},${p[1]}`)).size !== n) return "polygon vertices must be distinct";
  for (let i = 0; i < n; i++) {
    for (let j = i + 1; j < n; j++) {
      if (j === i + 1 || (i === 0 && j === n - 1)) continue;
      if (segmentsCross(pts[i], pts[(i + 1) % n], pts[j], pts[(j + 1) % n])) return "polygon must not self-intersect";
    }
  }
  return null;
}

/**
 * Optional POI fields shared by pois.json and pois.manual.json.
 * @param {Record<string, any>} p @param {string} at @param {(path: string, msg?: string) => never} fail
 * @param {boolean} requireRoom polygons only on room/zone records (pois.json; checked after merge for manual files)
 */
function checkPoiFields(p, at, fail, requireRoom) {
  if (p.label !== undefined && (!isStr(p.label) || p.label.length === 0)) fail(`${at}.label`);
  if (p.position !== undefined && !nums(p.position, 3)) fail(`${at}.position`);
  if (p.aliases !== undefined && !(Array.isArray(p.aliases) && p.aliases.every(isStr))) fail(`${at}.aliases`);
  for (const k of ["category", "room", "keyframeId", "zone"]) if (p[k] !== undefined && !isStr(p[k])) fail(`${at}.${k}`);
  if (p.approach !== undefined && !(isObj(p.approach) && isNum(p.approach.x) && isNum(p.approach.z))) fail(`${at}.approach`);
  if (p.view !== undefined && !(isObj(p.view) && nums(p.view.position, 3) && nums(p.view.quaternion, 4))) fail(`${at}.view`);
  if (p.source !== undefined && !POI_SOURCES.includes(p.source)) fail(`${at}.source`);
  if (p.polygon !== undefined) {
    const why = polygonProblem(p.polygon);
    if (why) fail(`${at}.polygon`, why);
    if (requireRoom && !ROOM_CATEGORIES.includes(p.category)) fail(`${at}.polygon`, "only room or zone records may have a polygon");
  }
}

/**
 * @param {Record<string, any>} obj @param {string} contract @param {boolean} manual
 */
function parsePoiList(obj, contract, manual) {
  const fail = failer(contract);
  if (!isObj(obj) || obj.version !== 1) fail("version", "expected 1");
  if (!Array.isArray(obj.pois)) fail("pois");
  const seen = new Set();
  obj.pois.forEach((/** @type {any} */ p, /** @type {number} */ i) => {
    const at = `pois[${i}]`;
    if (!isObj(p)) fail(at);
    if (!isStr(p.id) || p.id.length > 64 || !SLUG.test(p.id)) fail(`${at}.id`, "expected a lowercase slug");
    if (!manual) {
      if (p.label === undefined) fail(`${at}.label`);
      if (p.position === undefined) fail(`${at}.position`);
    }
    if (manual && p.deleted !== undefined && typeof p.deleted !== "boolean") fail(`${at}.deleted`);
    checkPoiFields(p, at, fail, !manual);
    if (seen.has(p.id)) fail(`${at}.id`, `duplicate POI id ${p.id}`);
    seen.add(p.id);
  });
  return obj;
}

/** pois.json (built scene package). @param {any} obj */
export const parsePois = (obj) => parsePoiList(obj, "pois", false);
/** pois.manual.json (editor overrides; fields win when merged, deleted: true removes). @param {any} obj */
export const parsePoisManual = (obj) => parsePoiList(obj, "pois-manual", true);

/** @param {any} r */
const isRect = (r) => nums(r, 4);

/** edits.json: blockers (rect | line), clears (rect), stairs (rect). Same shapes as capture.json blockers. @param {any} obj */
export function parseEdits(obj) {
  const fail = failer("edits");
  if (!isObj(obj) || obj.version !== 1) fail("version", "expected 1");
  /** @param {string} key @param {boolean} linesOk */
  const list = (key, linesOk) => {
    if (obj[key] === undefined) return;
    if (!Array.isArray(obj[key])) fail(key);
    obj[key].forEach((/** @type {any} */ it, /** @type {number} */ i) => {
      const at = `${key}[${i}]`;
      if (!isObj(it)) fail(at);
      if (it.id !== undefined && !isStr(it.id)) fail(`${at}.id`);
      if (it.note !== undefined && !isStr(it.note)) fail(`${at}.note`);
      if (isRect(it.rect)) {
        if (it.rect[0] > it.rect[2] || it.rect[1] > it.rect[3]) fail(`${at}.rect`, "expected x0 <= x1 and z0 <= z1");
        return;
      }
      if (linesOk && it.rect === undefined && Array.isArray(it.line)) {
        if (!(it.line.length === 2 && it.line.every((/** @type {any} */ p) => nums(p, 2)))) fail(`${at}.line`);
        if (it.width !== undefined && !isPos(it.width)) fail(`${at}.width`);
        return;
      }
      fail(linesOk && it.rect === undefined && it.line !== undefined ? `${at}.line` : `${at}.rect`);
    });
  };
  list("blockers", true);
  list("clears", false);
  list("stairs", false);
  return obj;
}

/** grid.json (rle-rowmajor occupancy grid derived from grid.png). @param {any} obj */
export function parseGridJson(obj) {
  const fail = failer("grid");
  if (!isObj(obj) || obj.version !== 1) fail("version", "expected 1");
  if (!isPos(obj.cellSize)) fail("cellSize");
  for (const k of ["originX", "originZ"]) if (!isNum(obj[k])) fail(k);
  for (const k of ["width", "height"]) if (!Number.isInteger(obj[k]) || obj[k] < 1) fail(k);
  if (obj.walkableCells !== undefined && !isCount(obj.walkableCells)) fail("walkableCells");
  if (obj.encoding !== "rle-rowmajor") fail("encoding");
  if (!Array.isArray(obj.runs) || !obj.runs.every(isCount)) fail("runs");
  if (obj.runs.reduce((/** @type {number} */ a, /** @type {number} */ b) => a + b, 0) !== obj.width * obj.height) {
    fail("runs", "sum of runs must equal width * height");
  }
  return obj;
}

/**
 * scene.json "height": { url, origin, step }. Requires "grid" (height.png shares its size and origin).
 * @param {any} h @param {boolean} hasGrid @param {(path: string, msg?: string) => never} fail
 */
export function checkHeightMeta(h, hasGrid, fail) {
  if (!isObj(h)) fail("height");
  if (!isStr(h.url) || h.url.length === 0) fail("height.url");
  if (!isNum(h.origin)) fail("height.origin");
  if (!isPos(h.step)) fail("height.step");
  if (!hasGrid) fail("grid", "height requires grid");
}

/**
 * Floor height (metres) of a height.png value: origin + value * step.
 * @param {number} value 8-bit pixel value @param {{origin: number, step: number}} meta
 */
export function decodeHeight(value, meta) {
  if (!Number.isInteger(value) || value < 0 || value > 255) throw new RangeError(`height.png value must be 0..255, got ${value}`);
  return meta.origin + value * meta.step;
}

/** The grid block fields that form the pinned bounding box (docs/decisions/M0-CONTRACTS.md, D-GRID). */
export const GRID_BOUNDS = /** @type {const} */ (["cellSize", "originX", "originZ", "width", "height"]);

/**
 * Bounding-box changes between two scene.json grid blocks of the same lineage (empty = compatible).
 * @param {Record<string, number|string>} previous @param {Record<string, number|string>} current @returns {Problem[]}
 */
export const gridBoundsProblems = (previous, current) =>
  GRID_BOUNDS.filter((k) => previous[k] !== current[k]).map((k) => ({
    path: `grid.${k}`,
    message: `bounding box changed: ${previous[k]} -> ${current[k]}`,
  }));

/** scene.json "nav" with the architecture defaults filled in. @param {{nav?: Partial<typeof NAV_DEFAULTS>}} scene */
export const navParams = (scene) => ({ ...NAV_DEFAULTS, ...(scene.nav ?? {}) });

const PARSERS = /** @type {Record<string, (obj: any) => any>} */ ({
  pois: parsePois,
  "pois-manual": parsePoisManual,
  edits: parseEdits,
  grid: parseGridJson,
});

/** Contracts this module validates (scene.json lives in scene-config.js). */
export const VIEWER_CONTRACTS = Object.keys(PARSERS);

/**
 * Problems with obj as an instance of contract (empty = valid).
 * @param {string} contract @param {any} obj @returns {Problem[]}
 */
export function validateContract(contract, obj) {
  const parse = PARSERS[contract];
  if (!parse) throw new Error(`unknown contract ${contract}`);
  try {
    parse(obj);
    return [];
  } catch (e) {
    if (e instanceof ContractError) return [{ path: e.path, message: e.message }];
    throw e;
  }
}
