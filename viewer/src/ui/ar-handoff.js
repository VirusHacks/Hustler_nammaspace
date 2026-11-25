// Web -> AR handoff (Architecture 5.8): on an iPhone, a POI card offers "Navigate in AR", a deep link into the
// NammaCapture app: nammacapture://navigate?scene=<venue>&poi=<id>, plus &v=<N>&hash=<contentHash> so the app
// resolves exactly the scene version this page shows (never a silently different one). Pure link code; cases are
// shared with the app's parser in shared/fixtures/contracts/deep-links.json. AR guidance itself is M8: the app only
// resolves the scene package and the destination until then.
import { VENUE_ID } from "../core/scene-index.js";

export const SCHEME = "nammacapture";
const POI_ID = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const VERSION = /^[1-9][0-9]{0,5}$/;
const HASH = /^[0-9a-f]{64}$/;

export class DeepLinkError extends Error {
  /** @param {string} code @param {string} message */
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

/** @typedef {{ scene: string, poi: string, version?: number | null, contentHash?: string | null }} Destination */

/** @param {string} s */
const isVenue = (s) => typeof s === "string" && s.length <= 64 && VENUE_ID.test(s);
/** @param {string} s */
const isPoi = (s) => typeof s === "string" && s.length <= 64 && POI_ID.test(s);

/** @param {Destination} d @returns {string} */
export function buildDeepLink({ scene, poi, version = null, contentHash = null }) {
  if (!isVenue(scene)) throw new DeepLinkError("invalid-scene", `"${scene}" is not a venue id`);
  if (!isPoi(poi)) throw new DeepLinkError("invalid-poi", `"${poi}" is not a POI id`);
  const parts = [`scene=${encodeURIComponent(scene)}`, `poi=${encodeURIComponent(poi)}`];
  if (version !== null && version !== undefined) {
    if (!VERSION.test(String(version))) throw new DeepLinkError("invalid-version", `${version} is not a version`);
    parts.push(`v=${version}`);
  }
  if (contentHash !== null && contentHash !== undefined) {
    if (!HASH.test(contentHash)) throw new DeepLinkError("invalid-hash", "content hash must be 64 hex characters");
    if (version === null || version === undefined) throw new DeepLinkError("hash-without-version", "a hash needs a version");
    parts.push(`hash=${contentHash}`);
  }
  return `${SCHEME}://navigate?${parts.join("&")}`;
}

/**
 * The viewer's own parser (the app's DeepLinks.swift follows the same fixture).
 * @param {string} text @returns {{ scene: string, poi: string, version: number | null, contentHash: string | null }}
 */
export function parseDeepLink(text) {
  let url;
  try {
    url = new URL(text);
  } catch {
    throw new DeepLinkError("malformed", "not a URL");
  }
  if (url.protocol !== `${SCHEME}:`) throw new DeepLinkError("wrong-scheme", `expected ${SCHEME}://`);
  if (url.hostname !== "navigate" || url.username || url.password || url.port || !["", "/"].includes(url.pathname)) {
    throw new DeepLinkError("unknown-action", "only nammacapture://navigate is supported");
  }
  const q = url.searchParams;
  for (const k of ["scene", "poi", "v", "hash"]) if (q.getAll(k).length > 1) throw new DeepLinkError("duplicate-parameter", `${k} given twice`);
  const scene = q.get("scene");
  if (!scene) throw new DeepLinkError("missing-scene", "scene is required");
  if (!isVenue(scene)) throw new DeepLinkError("invalid-scene", "scene is not a venue id");
  const poi = q.get("poi");
  if (!poi) throw new DeepLinkError("missing-poi", "poi is required");
  if (!isPoi(poi)) throw new DeepLinkError("invalid-poi", "poi is not a POI id");
  const v = q.get("v");
  if (v !== null && !VERSION.test(v)) throw new DeepLinkError("invalid-version", "v is not a version number");
  const hash = q.get("hash");
  if (hash !== null && !HASH.test(hash)) throw new DeepLinkError("invalid-hash", "hash must be 64 hex characters");
  if (hash !== null && v === null) throw new DeepLinkError("hash-without-version", "hash needs v");
  return { scene, poi, version: v === null ? null : Number(v), contentHash: hash };
}

/** iPhone / iPad Safari (iPadOS reports itself as a Mac with touch). @param {string} ua @param {number} touchPoints */
export const isIOS = (ua, touchPoints) => /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && touchPoints > 1);

/**
 * Whether POI cards on this device and scene offer the handoff, and how. Only versioned scenes have a package the
 * app can install, so legacy scenes never offer it. Missing AR metadata is reported, not hidden.
 * @param {object} o
 * @param {boolean} o.touch @param {string} o.ua @param {number} o.touchPoints
 * @param {import("../core/scene-index.js").ResolvedScene | null} o.resolved
 * @param {{ ar?: any }} o.cfg scene.json
 * @returns {null | { note: string, link: (poiId: string) => string | null }}
 */
export function createArHandoff({ touch, ua, touchPoints, resolved, cfg }) {
  if (!touch || !isIOS(ua, touchPoints) || !resolved?.versioned || !isVenue(resolved.name)) return null;
  const note = cfg.ar
    ? "Opens the Namma Capture app with this destination (iPhone app required)"
    : "Opens the Namma Capture app with this destination. This scene version has no AR data, so the app can only show the destination";
  return {
    note,
    link: (poiId) => {
      try {
        return buildDeepLink({ scene: resolved.name, poi: poiId, version: resolved.version, contentHash: resolved.contentHash });
      } catch {
        return null; // an id the app could not accept: no button rather than a broken link
      }
    },
  };
}
