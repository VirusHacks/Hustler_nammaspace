// Versioned scene packages in the static site (M5-A; Architecture 5.8 "Web delivery", 7 "Rollback").
// Node-only: imported by vite.config.js. The scene list is viewer/public/scenes/index.json (served at
// <site>/scenes/index.json); its versioned entries point at immutable package folders in the repository's
// scenes/<venue>/v<N>/ (written by pipeline/namma/package.py, listed by `namma release publish`).
//
//   vite build   production (default): the deployed index is the production view (development versions removed,
//                venues whose active version is development removed); every listed version folder is copied into
//                dist/scenes/<venue>/v<N>/ and checked against its build.json (sha256, sizes, content hash = index),
//                with the hosting budgets (each file < 100 MB, mobile splat <= 15 MB). Any problem fails the build.
//                NAMMA_SCENE_CHANNEL=development builds a labelled development site with every version instead.
//   vite serve   the same folders are served read-only from scenes/ (all channels; development only).
//
// NAMMA_SCENE_INDEX / NAMMA_SCENES_ROOT replace the index and package root (explicit development workflows and the
// local static-hosting tests). Nothing here ever writes into scenes/.
import { createHash } from "node:crypto";
import { copyFileSync, createReadStream, existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve, sep } from "node:path";
import { checkSceneIndex, productionView } from "../src/core/scene-index.js";

export const MAX_FILE_BYTES = 100_000_000;
export const MAX_MOBILE_SPLAT_BYTES = 15_000_000;
const TYPES = /** @type {Record<string, string>} */ ({
  ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml", ".md": "text/markdown; charset=utf-8",
  ".spz": "application/octet-stream", ".ply": "application/octet-stream", ".arworldmap": "application/octet-stream",
});

/** @param {string} p */
const sha256File = (p) => createHash("sha256").update(readFileSync(p)).digest("hex");

/** @param {{ path: string, sha256: string }[]} files */
export const contentHash = (files) =>
  createHash("sha256").update([...files].sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0)).map((e) => `${e.path}:${e.sha256};`).join("")).digest("hex");

/**
 * Problems with one package folder against its build.json and the index record (empty = OK).
 * @param {string} dir @param {{ name: string }} entry @param {import("../src/core/scene-index.js").IndexVersion} v
 */
export function packageProblems(dir, entry, v) {
  if (!existsSync(join(dir, "build.json"))) return [`${v.path}: build.json missing (not a package)`];
  /** @type {any} */
  const build = JSON.parse(readFileSync(join(dir, "build.json"), "utf8"));
  /** @type {string[]} */
  const out = [];
  if (build.venue !== entry.name || build.sceneVersion !== v.version) out.push(`${v.path}: build.json says ${build.venue} v${build.sceneVersion}`);
  if (build.contentHash !== v.contentHash) out.push(`${v.path}: content hash ${String(build.contentHash).slice(0, 12)} differs from the index`);
  if (contentHash(build.files) !== build.contentHash) out.push(`${v.path}: build.json contentHash does not match its file list`);
  const scene = existsSync(join(dir, "scene.json")) ? JSON.parse(readFileSync(join(dir, "scene.json"), "utf8")) : {};
  const mobile = scene.splat?.mobileUrl;
  const listed = new Set();
  for (const f of build.files) {
    listed.add(f.path);
    const p = resolve(dir, f.path);
    if (!p.startsWith(resolve(dir) + sep)) { out.push(`${v.path}: ${f.path} leaves the package folder`); continue; }
    if (!existsSync(p)) { out.push(`${v.path}${f.path}: missing`); continue; }
    const size = statSync(p).size;
    if (size !== f.bytes || sha256File(p) !== f.sha256) out.push(`${v.path}${f.path}: does not match build.json`);
    if (size >= MAX_FILE_BYTES) out.push(`${v.path}${f.path}: ${(size / 1e6).toFixed(1)} MB (every file must be < 100 MB)`);
    if (f.path === mobile && size > MAX_MOBILE_SPLAT_BYTES) out.push(`${v.path}${f.path}: mobile splat over 15 MB`);
  }
  for (const rel of walk(dir)) if (rel !== "build.json" && !listed.has(rel)) out.push(`${v.path}${rel}: not listed in build.json`);
  for (const need of ["scene.json", scene.splat?.url]) if (need && !listed.has(need)) out.push(`${v.path}: required ${need} not in the package`);
  return out;
}

/** @param {string} dir @param {string} [prefix] @returns {string[]} */
function walk(dir, prefix = "") {
  return readdirSync(dir, { withFileTypes: true }).flatMap((d) =>
    d.name === ".DS_Store" ? [] : d.isDirectory() ? walk(join(dir, d.name), `${prefix}${d.name}/`) : [`${prefix}${d.name}`]);
}

/**
 * The deployed index and the package folders to copy, or throw with every problem.
 * @param {any} index @param {"production" | "development"} channel
 */
export function deployPlan(index, channel) {
  checkSceneIndex(index);
  if (channel === "development") return { view: { ...index, channel: "development" }, dropped: [] };
  const { view, dropped, error } = productionView(index);
  if (error || !view) throw new Error(`scenes/index.json: the default scene "${index.default}" has no production version (${error})`);
  return { view, dropped };
}

/**
 * @param {{ indexPath: string, scenesRoot: string, legacyRoot: string, channel?: string }} o
 */
export function scenePackagesPlugin({ indexPath, scenesRoot, legacyRoot, channel = "production" }) {
  if (channel !== "production" && channel !== "development") throw new Error(`NAMMA_SCENE_CHANNEL must be production or development, got ${channel}`);
  /** @type {string} */
  let outScenes;
  const readIndex = () => JSON.parse(readFileSync(indexPath, "utf8"));
  return {
    name: "namma-scene-packages",
    /** @param {any} config */
    configResolved(config) {
      outScenes = resolve(config.root, config.build.outDir, "scenes");
    },
    /** @param {any} server */
    configureServer(server) {
      // Dev server: the index (possibly NAMMA_SCENE_INDEX) and read-only versioned packages from scenes/.
      server.middlewares.use("/scenes", (/** @type {any} */ req, /** @type {any} */ res, /** @type {() => void} */ next) => {
        const url = new URL(req.url ?? "/", "http://local");
        if (req.method !== "GET" && req.method !== "HEAD") return next();
        if (url.pathname === "/index.json" && resolve(indexPath) !== resolve(legacyRoot, "index.json")) {
          res.setHeader("Content-Type", "application/json");
          res.setHeader("Cache-Control", "no-cache");
          return res.end(readFileSync(indexPath));
        }
        const m = /^\/([a-z0-9]+(?:-[a-z0-9]+)*)\/v([1-9][0-9]{0,5})\/(.+)$/.exec(url.pathname);
        if (!m) return next();
        let index;
        try { index = checkSceneIndex(readIndex()); } catch { return next(); }
        const entry = index.scenes.find((s) => s.name === m[1] && s.versions?.some((v) => v.version === Number(m[2])));
        if (!entry) return next();
        const dir = resolve(scenesRoot, m[1], `v${m[2]}`);
        const file = resolve(dir, decodeURIComponent(m[3]));
        if (!file.startsWith(dir + sep) || !existsSync(file) || !statSync(file).isFile()) return next();
        res.setHeader("Content-Type", TYPES[file.slice(file.lastIndexOf("."))] ?? "application/octet-stream");
        res.setHeader("Cache-Control", "no-cache");
        createReadStream(file).pipe(res);
      });
    },
    closeBundle() {
      if (!outScenes || !existsSync(outScenes)) return; // vite serve never bundles
      const index = readIndex();
      const { view, dropped } = deployPlan(index, /** @type {"production" | "development"} */ (channel));
      /** @type {string[]} */
      const problems = [];
      for (const s of view.scenes) {
        if (!s.versions) continue;
        if (existsSync(join(legacyRoot, s.name))) problems.push(`${s.name}: is both a legacy scene folder and a versioned venue`);
        for (const v of s.versions) {
          const src = resolve(scenesRoot, s.name, `v${v.version}`);
          if (!existsSync(src)) { problems.push(`${v.path}: package folder missing in ${scenesRoot}`); continue; }
          const p = packageProblems(src, s, v);
          if (p.length) { problems.push(...p); continue; }
          const dst = join(outScenes, s.name, `v${v.version}`);
          for (const rel of walk(src)) {
            mkdirSync(dirname(join(dst, rel)), { recursive: true });
            copyFileSync(join(src, rel), join(dst, rel));
          }
          problems.push(...packageProblems(dst, s, v).map((x) => `copied ${x}`));
        }
      }
      if (problems.length) throw new Error(`scene packages: ${problems.length} problem(s)\n  ${problems.join("\n  ")}`);
      writeFileSync(join(outScenes, "index.json"), `${JSON.stringify(view, null, 2)}\n`);
      for (const d of dropped) console.log(`scene-packages: ${d} not deployed (development channel)`);
      const n = view.scenes.reduce((/** @type {number} */ a, /** @type {any} */ s) => a + (s.versions?.length ?? 0), 0);
      console.log(`scene-packages: ${channel} index with ${view.scenes.length} scene(s), ${n} versioned package(s)`);
    },
  };
}
