// Development-only editor save endpoint (Architecture 6.3: "a dev-only plugin (npm run edit) that writes editor
// saves (pois.manual.json, edits.json) into the scene folder; absent from production builds").
// Node-only: imported by vite.config.js, never by browser code. The plugin applies to `vite serve` in mode "edit"
// only, so `vite build` / `vite preview` / static hosting never expose it.
//
// Safety: only the two editor files, only inside an existing scene folder (scene name is a strict slug, the
// resolved path must stay under the scenes root), JSON validated against the shared contracts before writing,
// atomic replace (temp file + rename in the same folder), optimistic concurrency (the client's base hash must match
// the file on disk, else 409), same-origin requests only, 1 MB body limit.
import { createHash, randomBytes } from "node:crypto";
import { existsSync, readFileSync, renameSync, unlinkSync, writeFileSync } from "node:fs";
import { join, resolve, sep } from "node:path";
import { parseEdits, parsePoisManual } from "../core/contracts.js";
import { mergePois } from "../nav/pois.js";
import { serialize } from "./editor-state.js";

export const API_PREFIX = "/__namma/editor";
export const EDITABLE_FILES = /** @type {const} */ (["pois.manual.json", "edits.json"]);
export const SCENE_NAME = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const MAX_BODY = 1_000_000;

export class HttpError extends Error {
  /** @param {number} status @param {string} message @param {object} [extra] */
  constructor(status, message, extra = {}) {
    super(message);
    this.status = status;
    this.extra = extra;
  }
}

/** @param {Buffer | string} data */
export const sha256 = (data) => createHash("sha256").update(data).digest("hex");

/**
 * The scene folder for a name, or throw. Rejects anything but a plain slug and anything resolving outside root.
 * @param {string} root scenes root (viewer/public/scenes) @param {unknown} name
 */
export function sceneDir(root, name) {
  if (typeof name !== "string" || !SCENE_NAME.test(name)) throw new HttpError(400, "invalid scene name");
  const base = resolve(root);
  const dir = resolve(base, name);
  if (!dir.startsWith(base + sep)) throw new HttpError(400, "scene path escapes the scenes folder");
  if (!existsSync(join(dir, "scene.json"))) throw new HttpError(404, `scene "${name}" not found`);
  return dir;
}

/** @param {string} dir @param {string} file */
function fileState(dir, file) {
  const p = join(dir, file);
  if (!existsSync(p)) return { exists: false, content: null, hash: "missing" };
  const raw = readFileSync(p);
  return { exists: true, content: JSON.parse(raw.toString("utf8")), hash: sha256(raw) };
}

/**
 * GET /files?scene=: the editable files with hashes, plus whether scene.json declares them.
 * @param {string} root @param {unknown} name
 */
export function readEditorFiles(root, name) {
  const dir = sceneDir(root, name);
  const scene = JSON.parse(readFileSync(join(dir, "scene.json"), "utf8"));
  return {
    scene: name,
    declared: { pois: !!scene.pois, edits: scene.edits?.url === "edits.json" },
    generated: scene.pois ? fileState(dir, scene.pois.url).content : null,
    files: Object.fromEntries(EDITABLE_FILES.map((f) => [f, fileState(dir, f)])),
  };
}

/**
 * POST /save {scene, file, content, baseHash}: validate and atomically replace one editor file.
 * @param {string} root @param {any} body @returns {{ ok: true, file: string, hash: string }}
 */
export function saveEditorFile(root, body) {
  if (!body || typeof body !== "object") throw new HttpError(400, "expected a JSON object");
  const dir = sceneDir(root, body.scene);
  const file = body.file;
  if (!EDITABLE_FILES.includes(file)) throw new HttpError(400, `only ${EDITABLE_FILES.join(" and ")} can be written`);
  const scene = JSON.parse(readFileSync(join(dir, "scene.json"), "utf8"));
  try {
    if (file === "pois.manual.json") {
      if (!scene.pois) throw new HttpError(400, 'scene.json does not declare "pois"; add { "pois": { "url": "pois.json" } } first');
      parsePoisManual(body.content);
      const generatedPath = join(dir, scene.pois.url);
      mergePois(existsSync(generatedPath) ? JSON.parse(readFileSync(generatedPath, "utf8")) : null, body.content);
    } else {
      if (scene.edits?.url !== "edits.json") throw new HttpError(400, 'scene.json does not declare "edits": { "url": "edits.json" }');
      parseEdits(body.content);
    }
  } catch (e) {
    if (e instanceof HttpError) throw e;
    throw new HttpError(422, /** @type {Error} */ (e).message);
  }
  const current = fileState(dir, file);
  if (body.baseHash !== current.hash) {
    throw new HttpError(409, `${file} changed on disk since you loaded it (another editor session?). Reload to merge.`, { currentHash: current.hash });
  }
  const data = serialize(body.content);
  const target = join(dir, file);
  const tmp = join(dir, `.${file}.${process.pid}.${randomBytes(6).toString("hex")}.tmp`);
  try {
    writeFileSync(tmp, data, { flag: "wx" });
    renameSync(tmp, target); // atomic on the same filesystem
  } catch (e) {
    try { unlinkSync(tmp); } catch { /* already gone */ }
    throw new HttpError(500, `could not write ${file}: ${/** @type {Error} */ (e).message}`);
  }
  return { ok: true, file, hash: sha256(data) };
}

/** Same-origin check: a page on another site must not be able to drive the local editor. @param {import("node:http").IncomingMessage} req */
export function sameOrigin(req) {
  const origin = req.headers.origin;
  if (!origin) return true; // same-origin GETs often omit it; writes also require the JSON content type
  try { return new URL(origin).host === req.headers.host; } catch { return false; }
}

/**
 * Connect middleware for the endpoint.
 * @param {string} root
 * @returns {(req: import("node:http").IncomingMessage, res: import("node:http").ServerResponse, next: () => void) => void}
 */
export function editorMiddleware(root) {
  /** @param {import("node:http").ServerResponse} res @param {number} status @param {object} obj */
  const send = (res, status, obj) => {
    res.statusCode = status;
    res.setHeader("Content-Type", "application/json");
    res.setHeader("Cache-Control", "no-store");
    res.end(JSON.stringify(obj));
  };
  return (req, res, next) => {
    const url = new URL(req.url ?? "/", "http://local");
    const route = url.pathname.replace(/\/+$/, "");
    if (route !== "/files" && route !== "/save") return next();
    if (!sameOrigin(req)) return send(res, 403, { ok: false, error: "cross-origin request refused" });
    try {
      if (route === "/files" && req.method === "GET") return send(res, 200, readEditorFiles(root, url.searchParams.get("scene")));
      if (route === "/save" && req.method === "POST") {
        if (!String(req.headers["content-type"] ?? "").startsWith("application/json")) return send(res, 415, { ok: false, error: "expected application/json" });
        /** @type {Buffer[]} */
        const chunks = [];
        let size = 0;
        req.on("data", (/** @type {Buffer} */ c) => {
          size += c.length;
          if (size > MAX_BODY) { send(res, 413, { ok: false, error: "request too large" }); req.destroy(); return; }
          chunks.push(c);
        });
        req.on("end", () => {
          if (res.writableEnded) return;
          try {
            send(res, 200, saveEditorFile(root, JSON.parse(Buffer.concat(chunks).toString("utf8"))));
          } catch (e) {
            const err = /** @type {any} */ (e);
            send(res, err instanceof HttpError ? err.status : 400, { ok: false, error: err.message, ...(err.extra ?? {}) });
          }
        });
        return;
      }
      return send(res, 405, { ok: false, error: "method not allowed" });
    } catch (e) {
      const err = /** @type {any} */ (e);
      return send(res, err instanceof HttpError ? err.status : 500, { ok: false, error: err.message });
    }
  };
}

/**
 * Vite plugin: active only for `vite serve --mode edit` (npm run edit).
 * @param {{ scenesRoot: string }} o
 */
export function nammaEditorPlugin({ scenesRoot }) {
  return {
    name: "namma-editor-save",
    apply: /** @type {const} */ ("serve"),
    /** @param {any} server */
    configureServer(server) {
      if (server.config.mode !== "edit") return;
      server.middlewares.use(API_PREFIX, editorMiddleware(scenesRoot));
      server.config.logger.info(`  namma editor: saves enabled for ${scenesRoot} (development only)`);
    },
  };
}
