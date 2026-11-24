// scenes/index.json (M5-A static distribution): contract checks, the production view and version resolution.
// Pure (no DOM, no fetch): used by the viewer, the Vite build plugin and the tests. Contract:
// shared/schemas/scene-index.schema.json; cases shared with pytest and Swift: shared/fixtures/contracts/scene-index.json.
// Legacy entries (no `versions`) keep their Round 1 meaning: scenes/<name>/scene.json. Versioned entries point at
// immutable package folders scenes/<name>/v<N>/ and an `active` pointer (rollback = moving the pointer).

export const SCENE_NAME = /^[a-z0-9]+([-_][a-z0-9]+)*$/;
export const VENUE_ID = /^[a-z0-9]+(-[a-z0-9]+)*$/; // capture venue slug: versioned scenes, deep links
export const VERSION_PARAM = /^[1-9][0-9]{0,5}$/;
const HASH = /^[0-9a-f]{64}$/;
export const LABELS = ["synthetic", "gate-failed", "gate-overridden", "gate-unknown", "partial", "coverage-unknown", "drift-gate-failed", "drift-gate-incomplete"];
const DEV_ONLY = ["synthetic", "gate-failed", "gate-overridden", "gate-unknown", "drift-gate-failed"];
const ACK = ["partial", "coverage-unknown", "drift-gate-incomplete"];
const EVENTS = ["publish", "rollback", "activate"];

/**
 * @typedef {object} IndexVersion
 * @property {number} version @property {string} path @property {string} contentHash @property {number} [totalBytes]
 * @property {"production" | "development"} channel @property {string[]} labels @property {string} [lineage]
 * @property {string} [publishedAt] @property {string} [partialAck] @property {Record<string, any>} [coverage]
 * @property {boolean} [ar]
 */
/**
 * @typedef {object} IndexScene
 * @property {string} name @property {string} [title] @property {boolean} [synthetic] @property {number} [active]
 * @property {IndexVersion[]} [versions] @property {any[]} [history]
 */
/** @typedef {{ default: string, scenes: IndexScene[], channel?: string }} SceneIndex */
/** @typedef {{ code: string, message: string }} IndexProblem */

/** @param {unknown} v */
const isObj = (v) => typeof v === "object" && v !== null && !Array.isArray(v);
/** @param {unknown} v */
const isInt = (v) => typeof v === "number" && Number.isInteger(v);

/**
 * Structural problems (code "schema"); mirrors the JSON Schema without a schema library.
 * @param {any} index @returns {IndexProblem[]}
 */
function schemaProblems(index) {
  /** @type {IndexProblem[]} */
  const out = [];
  const bad = (/** @type {string} */ path, /** @type {string} */ msg) => out.push({ code: "schema", message: `${path}: ${msg}` });
  if (!isObj(index)) return [{ code: "schema", message: "<root>: expected an object" }];
  if (typeof index.default !== "string") bad("default", "expected a string");
  if (!Array.isArray(index.scenes) || index.scenes.length === 0) {
    bad("scenes", "expected a non-empty list");
    return out;
  }
  index.scenes.forEach((/** @type {any} */ s, /** @type {number} */ i) => {
    const p = `scenes/${i}`;
    if (!isObj(s)) return bad(p, "expected an object");
    if (typeof s.name !== "string" || s.name.length > 64 || !SCENE_NAME.test(s.name)) bad(`${p}/name`, "expected a scene slug");
    if (s.title !== undefined && typeof s.title !== "string") bad(`${p}/title`, "expected a string");
    if (s.synthetic !== undefined && typeof s.synthetic !== "boolean") bad(`${p}/synthetic`, "expected a boolean");
    if ((s.active === undefined) !== (s.versions === undefined)) bad(p, "active and versions go together");
    if (s.active !== undefined && !(isInt(s.active) && s.active >= 1)) bad(`${p}/active`, "expected an integer >= 1");
    if (s.history !== undefined) {
      if (!Array.isArray(s.history)) bad(`${p}/history`, "expected a list");
      else s.history.forEach((/** @type {any} */ h, /** @type {number} */ j) => {
        if (!isObj(h) || !EVENTS.includes(h.action) || typeof h.at !== "string") bad(`${p}/history/${j}`, "expected {action, at}");
      });
    }
    if (s.versions === undefined) return;
    if (!Array.isArray(s.versions) || s.versions.length === 0) return bad(`${p}/versions`, "expected a non-empty list");
    s.versions.forEach((/** @type {any} */ v, /** @type {number} */ j) => {
      const q = `${p}/versions/${j}`;
      if (!isObj(v)) return bad(q, "expected an object");
      if (!(isInt(v.version) && v.version >= 1)) bad(`${q}/version`, "expected an integer >= 1");
      if (typeof v.path !== "string") bad(`${q}/path`, "expected a string");
      if (typeof v.contentHash !== "string" || !HASH.test(v.contentHash)) bad(`${q}/contentHash`, "expected 64 hex characters");
      if (v.totalBytes !== undefined && !(isInt(v.totalBytes) && v.totalBytes >= 0)) bad(`${q}/totalBytes`, "expected an integer >= 0");
      if (v.channel !== "production" && v.channel !== "development") bad(`${q}/channel`, "expected production or development");
      if (!Array.isArray(v.labels) || !v.labels.every((/** @type {any} */ l) => LABELS.includes(l)) || new Set(v.labels).size !== v.labels.length) {
        bad(`${q}/labels`, `expected unique labels from ${LABELS.join(", ")}`);
      }
      for (const k of ["lineage", "publishedAt"]) if (v[k] !== undefined && typeof v[k] !== "string") bad(`${q}/${k}`, "expected a string");
      if (v.partialAck !== undefined && !(typeof v.partialAck === "string" && v.partialAck.length > 0)) bad(`${q}/partialAck`, "expected a reason");
      if (v.coverage !== undefined && !isObj(v.coverage)) bad(`${q}/coverage`, "expected an object");
      if (v.ar !== undefined && typeof v.ar !== "boolean") bad(`${q}/ar`, "expected a boolean");
    });
  });
  return out;
}

/** Every problem with an index (empty = valid). Codes match the Python and Swift validators. @param {any} index */
export function indexProblems(index) {
  const out = schemaProblems(index);
  if (out.length) return out;
  /** @type {SceneIndex} */
  const idx = index;
  const names = idx.scenes.map((s) => s.name);
  for (const n of [...new Set(names.filter((n, i) => names.indexOf(n) !== i))].sort()) {
    out.push({ code: "duplicate-name", message: `scene "${n}" is listed more than once` });
  }
  if (!names.includes(idx.default)) out.push({ code: "default", message: `default "${idx.default}" is not a listed scene` });
  for (const s of idx.scenes) {
    if (!s.versions) continue;
    if (!VENUE_ID.test(s.name)) out.push({ code: "venue-id", message: `${s.name}: a versioned scene name must be a capture venue slug` });
    const nums = s.versions.map((v) => v.version);
    if (nums.some((n, i) => i > 0 && n <= nums[i - 1])) out.push({ code: "version-order", message: `${s.name}: versions must be strictly increasing` });
    if (!nums.includes(/** @type {number} */ (s.active))) out.push({ code: "active", message: `${s.name}: active version ${s.active} is not listed` });
    for (const v of s.versions) {
      if (v.path !== `${s.name}/v${v.version}/`) out.push({ code: "path", message: `${s.name} v${v.version}: path must be ${s.name}/v${v.version}/` });
      if (v.channel === "production") {
        const devOnly = v.labels.filter((l) => DEV_ONLY.includes(l));
        if (devOnly.length) out.push({ code: "production-label", message: `${s.name} v${v.version}: ${devOnly.join(", ")} cannot be production` });
        if (v.labels.some((l) => ACK.includes(l)) && !v.partialAck) out.push({ code: "partial-ack", message: `${s.name} v${v.version}: a partial capture in production needs partialAck` });
      }
    }
  }
  return out;
}

/** @param {any} obj @returns {SceneIndex} */
export function checkSceneIndex(obj) {
  const problems = indexProblems(obj);
  if (problems.length) throw new Error(`Invalid scenes/index.json: ${problems.map((p) => p.message).join("; ")}`);
  return obj;
}

/**
 * The index a production build deploys: development versions removed; a venue whose active version is development
 * removed; the default must survive.
 * @param {SceneIndex} index
 * @returns {{ view: SceneIndex | null, dropped: string[], error: string | null }}
 */
export function productionView(index) {
  /** @type {SceneIndex} */
  const out = JSON.parse(JSON.stringify(index));
  /** @type {string[]} */
  const dropped = [];
  out.scenes = out.scenes.filter((s) => {
    if (!s.versions) return true;
    const active = s.versions.find((v) => v.version === s.active);
    if (active?.channel !== "production") {
      dropped.push(s.name);
      return false;
    }
    for (const v of s.versions) if (v.channel !== "production") dropped.push(`${s.name}/v${v.version}`);
    s.versions = s.versions.filter((v) => v.channel === "production");
    return true;
  });
  if (!out.scenes.some((s) => s.name === out.default)) return { view: null, dropped, error: "default-not-production" };
  return { view: out, dropped, error: null };
}

export class ResolveError extends Error {
  /** @param {string} code @param {string} message */
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

/**
 * @typedef {object} ResolvedScene
 * @property {string} name @property {string} path folder relative to scenes/ ("demo/" or "campus/v2/")
 * @property {boolean} versioned @property {number} [version] @property {boolean} [active]
 * @property {string} [contentHash] @property {"production" | "development"} [channel]
 */

/**
 * Which folder a URL opens. `scene` and `v` are text exactly as they arrive (?scene=, ?v=, deep links).
 * @param {SceneIndex} index @param {{ scene?: string | null, v?: string | null }} query
 * @returns {ResolvedScene}
 */
export function resolveScene(index, { scene = null, v = null } = {}) {
  const name = scene ?? index.default;
  if (name.length > 64 || !SCENE_NAME.test(name)) throw new ResolveError("invalid-scene", `"${name}" is not a scene id`);
  const entry = index.scenes.find((s) => s.name === name);
  if (!entry) throw new ResolveError("unknown-scene", `Scene "${name}" is not in the scene list`);
  if (!entry.versions) {
    if (v !== null) throw new ResolveError("not-versioned", `Scene "${name}" has no versions`);
    return { name, path: `${name}/`, versioned: false };
  }
  if (v !== null && !VERSION_PARAM.test(v)) throw new ResolveError("invalid-version", `"${v}" is not a version number`);
  const n = v === null ? /** @type {number} */ (entry.active) : Number(v);
  const found = entry.versions.find((x) => x.version === n);
  if (!found) throw new ResolveError("unknown-version", `${name} v${n} is not published`);
  return { name, path: found.path, versioned: true, version: n, active: n === entry.active, contentHash: found.contentHash, channel: found.channel };
}

/** @param {SceneIndex} index @param {string} name */
export const sceneEntry = (index, name) => index.scenes.find((s) => s.name === name) ?? null;
