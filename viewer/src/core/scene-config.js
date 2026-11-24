// scene.json contract (version 1): shared/schemas/scene.schema.json. New keys are optional; old scenes keep loading.
// M5-A: scenes/index.json can also list versioned venues (immutable scenes/<venue>/v<N>/ packages): openScene resolves
// ?scene=&v= through the index, checks the package's build.json against the index, and reports actionable errors.
import { digestHex } from "./sha256.js";
import { checkHeightMeta, nums } from "./contracts.js";
import { ResolveError, checkSceneIndex, resolveScene, sceneEntry } from "./scene-index.js";

/** @param {string} field @returns {never} */
const fail = (field) => {
  throw new Error(`Invalid scene.json: ${field}`);
};
/** @param {unknown} v @returns {v is number} */
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
/** @param {unknown} v */
const isObj = (v) => typeof v === "object" && v !== null && !Array.isArray(v);

/**
 * Optional keys added by Architecture v1.1 (height, pois, edits, nav, ar, quality). Absent = old behaviour.
 * @param {Record<string, any>} obj
 */
function checkV11Keys(obj) {
  if (obj.height !== undefined) checkHeightMeta(obj.height, obj.grid !== undefined, fail);
  for (const optional of ["pois", "edits"]) {
    if (obj[optional] !== undefined && typeof obj[optional]?.url !== "string") fail(`${optional}.url`);
  }
  if (obj.nav !== undefined) {
    if (!isObj(obj.nav)) fail("nav");
    for (const k of ["agentRadius", "clearance", "maxRise", "riseWindow"]) {
      if (obj.nav[k] !== undefined && !(isNum(obj.nav[k]) && obj.nav[k] > 0)) fail(`nav.${k}`);
    }
  }
  if (obj.ar !== undefined) {
    if (!isObj(obj.ar)) fail("ar");
    if (obj.ar.zones !== undefined) {
      if (!Array.isArray(obj.ar.zones)) fail("ar.zones");
      obj.ar.zones.forEach((/** @type {any} */ z, /** @type {number} */ i) => {
        if (typeof z?.worldMap !== "string") fail(`ar.zones[${i}].worldMap`);
        if (!nums(z.worldFromArkit, 16)) fail(`ar.zones[${i}].worldFromArkit`);
      });
    }
    if (obj.ar.markers !== undefined && typeof obj.ar.markers !== "string") fail("ar.markers");
  }
  if (obj.quality !== undefined) {
    if (!isObj(obj.quality)) fail("quality");
    for (const k of ["psnr", "ssim", "lpips", "tapeErrPct", "seamResidualM"]) {
      if (obj.quality[k] !== undefined && !isNum(obj.quality[k])) fail(`quality.${k}`);
    }
  }
}

// Scenes from before the pipeline wrote eyeHeight (the capture height) get the old fixed value.
export const DEFAULT_EYE_HEIGHT = 1.6;

/** @param {any} obj @returns {any} */
export function parseSceneConfig(obj) {
  if (!obj || obj.version !== 1) fail("version (expected 1)");
  if (obj.eyeHeight !== undefined && !isNum(obj.eyeHeight)) fail("eyeHeight");
  if (typeof obj.splat?.url !== "string") fail("splat.url");
  if (obj.splat.mobileUrl !== undefined && typeof obj.splat.mobileUrl !== "string") fail("splat.mobileUrl");
  const m = obj.splat.matrix;
  if (!Array.isArray(m) || m.length !== 16 || !m.every(isNum)) fail("splat.matrix");
  const s = obj.spawn;
  if (!s || !isNum(s.x) || !isNum(s.z) || !isNum(s.yaw)) fail("spawn");
  if (obj.grid !== undefined) {
    if (typeof obj.grid.url !== "string") fail("grid.url");
    for (const k of ["cellSize", "originX", "originZ", "width", "height"]) {
      if (!isNum(obj.grid[k])) fail(`grid.${k}`);
    }
    if (!(obj.grid.cellSize > 0)) fail("grid.cellSize");
    for (const k of ["width", "height"]) if (!Number.isInteger(obj.grid[k]) || obj.grid[k] < 1) fail(`grid.${k}`);
  }
  if (obj.views !== undefined) {
    if (!Array.isArray(obj.views)) fail("views");
    obj.views.forEach((/** @type {any} */ v, /** @type {number} */ i) => {
      const nums = (/** @type {any} */ a, /** @type {number} */ n) => Array.isArray(a) && a.length === n && a.every(isNum);
      if (typeof v?.image !== "string" || !nums(v.position, 3) || !nums(v.quaternion, 4) || !isNum(v.fovY) || !isNum(v.aspect)) {
        fail(`views[${i}]`);
      }
    });
  }
  for (const optional of ["tour", "layout", "plan"]) {
    if (obj[optional] !== undefined && typeof obj[optional]?.url !== "string") fail(`${optional}.url`);
  }
  checkV11Keys(obj);
  return { ...obj, eyeHeight: obj.eyeHeight ?? DEFAULT_EYE_HEIGHT };
}

/** @param {string} name @param {string} [base] @param {(u: string) => Promise<Response>} [fetchFn] */
export async function loadSceneConfig(name, base = "./scenes", fetchFn = (u) => fetch(u)) {
  const baseUrl = `${base}/${encodeURIComponent(name)}/`;
  const res = await fetchFn(`${baseUrl}scene.json`);
  if (!res.ok) {
    const err = /** @type {Error & {sceneNotFound?: boolean}} */ (new Error(`Scene "${name}" not found (${res.status} for ${baseUrl}scene.json)`));
    err.sceneNotFound = true;
    throw err;
  }
  return { ...parseSceneConfig(await res.json()), baseUrl };
}

// scenes/index.json: the published scenes and the one a bare URL opens. Local-only scenes still load by ?scene=.
/** @param {any} obj */
export const parseSceneIndex = (obj) => checkSceneIndex(obj);

/** @param {string} [base] @param {(u: string, init?: any) => Promise<Response>} [fetchFn] */
export async function loadSceneIndex(base = "./scenes", fetchFn = (u, init) => fetch(u, init)) {
  // no-cache: the index is the one mutable file (rollback = a new index); everything it points at is immutable
  const res = await fetchFn(`${base}/index.json`, { cache: "no-cache" });
  if (!res.ok) throw new Error(`Scene list not found (${res.status} for ${base}/index.json)`);
  return parseSceneIndex(await res.json());
}

/** @param {{scenes: {name: string, title?: string}[]}} index */
export const sceneLinks = (index) => index.scenes.map((s) => ({ label: s.title ?? s.name, href: `?scene=${encodeURIComponent(s.name)}` }));

/** Desktop gets the full splat, touch devices the lighter mobile splat when the scene has one. @param {any} cfg @param {boolean} touch */
export const chooseSplatUrl = (cfg, touch) => cfg.baseUrl + (touch && cfg.splat.mobileUrl ? cfg.splat.mobileUrl : cfg.splat.url);

export class SceneLoadError extends Error {
  /**
   * @param {string} code machine-readable reason (resolve codes, "index-unavailable", "hash-mismatch", ...)
   * @param {string} message what happened, in words
   * @param {{ links?: { label: string, href: string }[], retry?: boolean, hint?: string }} [actions]
   */
  constructor(code, message, actions = {}) {
    super(message);
    this.code = code;
    this.links = actions.links ?? [];
    this.retry = !!actions.retry;
    this.hint = actions.hint ?? "";
    this.sceneNotFound = code === "unknown-scene";
  }
}

/** @param {string} name @param {number} v */
const versionHref = (name, v) => `?scene=${encodeURIComponent(name)}&v=${v}`;


/**
 * Open a scene from the URL query. Legacy entries and local-only scenes load as before; versioned entries load
 * scenes/<venue>/v<N>/ and must match the index (build.json identity and content hash) and scene.json must match its
 * build.json sha256. scene.json is always verified: with WebCrypto where the page has it, otherwise with the
 * pure-JavaScript SHA-256 (plain-http origins such as the hotspot preview, M6-A). Every failure is a SceneLoadError
 * with links or a retry the page can offer.
 * @param {{ scene?: string | null, v?: string | null }} query
 * @param {{ base?: string, fetchFn?: (u: string, init?: any) => Promise<Response>, subtle?: SubtleCrypto | null }} [opts]
 *   subtle: the WebCrypto implementation to use (default: the page's; null forces the JavaScript digest, for tests)
 */
export async function openScene({ scene = null, v = null }, { base = "./scenes", fetchFn = (u, init) => fetch(u, init), subtle = globalThis.crypto?.subtle ?? null } = {}) {
  /** @type {any} */
  let index = null;
  try {
    index = await loadSceneIndex(base, fetchFn);
  } catch (e) {
    if (scene === null || v !== null) {
      throw new SceneLoadError("index-unavailable", `The scene list could not be loaded: ${/** @type {Error} */ (e).message}`, {
        retry: true, hint: "Check the connection (or the offline preview server) and try again.",
      });
    }
  }
  let resolved;
  try {
    if (!index) throw new ResolveError("unknown-scene", "no index");
    resolved = resolveScene(index, { scene, v });
  } catch (e) {
    const err = /** @type {ResolveError} */ (e);
    if (err.code === "unknown-scene" && v === null && scene !== null) {
      // Not published: a local-only scene (git-ignored test data) still opens by ?scene=, exactly as before M5.
      try {
        return { cfg: await loadSceneConfig(scene, base, fetchFn), index, resolved: { name: scene, path: `${scene}/`, versioned: false }, entry: null, build: null };
      } catch (le) {
        if (!(/** @type {any} */ (le).sceneNotFound)) throw le;
        throw new SceneLoadError("unknown-scene", `Scene "${scene}" is not in the scene list and has no local folder`, { links: index ? sceneLinks(index) : [] });
      }
    }
    const entry = index && scene ? sceneEntry(index, scene) : null;
    const links = err.code === "unknown-version" || err.code === "invalid-version"
      ? (entry?.versions ?? []).map((x) => ({ label: `v${x.version}${x.version === entry?.active ? " (active)" : ""}`, href: versionHref(/** @type {string} */ (scene), x.version) }))
      : err.code === "not-versioned" ? [{ label: scene ?? "", href: `?scene=${encodeURIComponent(scene ?? "")}` }]
      : index ? sceneLinks(index) : [];
    throw new SceneLoadError(err.code, err.message, { links });
  }
  const entry = sceneEntry(index, resolved.name);
  if (!resolved.versioned) return { cfg: await loadSceneConfig(resolved.name, base, fetchFn), index, resolved, entry, build: null };

  const baseUrl = `${base}/${resolved.path}`;
  const label = `${resolved.name} v${resolved.version}`;
  const get = async (/** @type {string} */ file) => {
    let res;
    try {
      res = await fetchFn(baseUrl + file);
    } catch (e) {
      throw new SceneLoadError("network", `${label}: ${file} could not be downloaded (${/** @type {Error} */ (e).message})`, { retry: true });
    }
    if (!res.ok) {
      throw new SceneLoadError("package-incomplete", `${label} is listed but ${file} is missing on the server (${res.status})`, {
        retry: true, hint: "The deployment is incomplete or still uploading. Try again, or open another version.",
        links: (entry?.versions ?? []).filter((x) => x.version !== resolved.version).map((x) => ({ label: `v${x.version}`, href: versionHref(resolved.name, x.version) })),
      });
    }
    return res;
  };
  const build = await (await get("build.json")).json();
  if (build.contentHash !== resolved.contentHash || build.venue !== resolved.name || build.sceneVersion !== resolved.version) {
    throw new SceneLoadError("hash-mismatch", `${label} on the server does not match the scene list (content ${String(build.contentHash).slice(0, 12)} vs ${String(resolved.contentHash).slice(0, 12)})`, {
      retry: true, hint: "A deployment may be half-finished, or a cache is serving old files. Reload in a minute.",
    });
  }
  const sceneBuf = await (await get("scene.json")).arrayBuffer();
  const listed = Array.isArray(build.files) ? build.files.find((/** @type {any} */ f) => f && f.path === "scene.json") : undefined;
  if (!listed || typeof listed.sha256 !== "string") {
    throw new SceneLoadError("hash-mismatch", `${label}: build.json does not list a checksum for scene.json, so it cannot be verified`, { retry: true });
  }
  const digest = await digestHex(sceneBuf, { subtle });
  if (digest.hex !== listed.sha256.toLowerCase()) {
    throw new SceneLoadError("hash-mismatch", `${label}: scene.json does not match its build.json checksum`, { retry: true });
  }
  let parsed;
  try {
    parsed = parseSceneConfig(JSON.parse(new TextDecoder().decode(sceneBuf)));
  } catch (e) {
    throw new SceneLoadError("invalid-scene-json", `${label}: ${/** @type {Error} */ (e).message}`);
  }
  return { cfg: { ...parsed, baseUrl }, index, resolved, entry, build, verified: { sceneJson: true, method: digest.method } };
}
