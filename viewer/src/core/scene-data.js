// Optional scene annotations through scene.json: "pois" (generated pois.json, with pois.manual.json beside it)
// and "edits" (edits.json). Everything here is optional: a scene without these keys loads exactly as before, and a
// missing or malformed file is reported without breaking the walkthrough.
import { parseEdits } from "./contracts.js";
import { mergePois } from "../nav/pois.js";

/** @typedef {import("../nav/pois.js").PoiList} PoiList */
/**
 * @typedef {object} SceneAnnotations
 * @property {PoiList} pois merged POIs and rooms (D-POI, D-ROOM)
 * @property {any} edits edits.json content (or { version: 1 })
 * @property {any} generated raw pois.json (or null)
 * @property {any} manual raw pois.manual.json (or null)
 * @property {string[]} problems human-readable problems (empty = all good)
 * @property {{ pois: boolean, edits: boolean }} declared which files scene.json declares
 */

export const MANUAL_POIS = "pois.manual.json";

/**
 * @param {string} url @param {(u: string) => Promise<Response>} fetchFn
 * @returns {Promise<{ ok: true, json: any } | { ok: false, missing: boolean, error: string }>}
 */
async function getJson(url, fetchFn) {
  try {
    const res = await fetchFn(url);
    if (res.status === 404) return { ok: false, missing: true, error: `${url} not found` };
    if (!res.ok) return { ok: false, missing: false, error: `${url}: HTTP ${res.status}` };
    return { ok: true, json: await res.json() };
  } catch (e) {
    return { ok: false, missing: false, error: `${url}: ${/** @type {Error} */ (e).message}` };
  }
}

/**
 * @param {{ baseUrl: string, pois?: { url: string }, edits?: { url: string } }} cfg
 * @param {(u: string) => Promise<Response>} [fetchFn]
 * @returns {Promise<SceneAnnotations>}
 */
export async function loadSceneAnnotations(cfg, fetchFn = (u) => fetch(u)) {
  /** @type {string[]} */
  const problems = [];
  let generated = null, manual = null, edits = { version: 1 };
  if (cfg.pois) {
    const [g, m] = await Promise.all([getJson(cfg.baseUrl + cfg.pois.url, fetchFn), getJson(cfg.baseUrl + MANUAL_POIS, fetchFn)]);
    if (g.ok) generated = g.json; else problems.push(g.error);
    if (m.ok) manual = m.json; else if (!m.missing) problems.push(m.error); // no manual file yet is normal
  }
  if (cfg.edits) {
    const e = await getJson(cfg.baseUrl + cfg.edits.url, fetchFn);
    if (e.ok) {
      try { edits = parseEdits(e.json); } catch (err) { problems.push(/** @type {Error} */ (err).message); }
    } else problems.push(e.error);
  }
  /** @type {PoiList} */
  let pois = { version: 1, pois: [] };
  try {
    pois = mergePois(generated, manual);
  } catch (err) {
    problems.push(/** @type {Error} */ (err).message);
    try { pois = mergePois(generated, null); } catch { /* both bad: no POIs, walkthrough still works */ }
  }
  return { pois, edits, generated, manual, problems, declared: { pois: !!cfg.pois, edits: !!cfg.edits } };
}
