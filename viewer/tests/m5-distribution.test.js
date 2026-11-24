// M5-A static scene distribution in the viewer: the shared scene-index contract, version resolution, loading a
// versioned package (with integrity checks and actionable errors), desktop/mobile splat choice, the footer and the
// build plugin's deploy plan. Packages here are tiny labelled test folders written by the tests, never reconstructions.
import { createHash } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, truncateSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, describe, expect, test } from "vitest";
import { indexProblems, productionView, resolveScene, ResolveError } from "../src/core/scene-index.js";
import { chooseSplatUrl, openScene, parseSceneIndex, SceneLoadError } from "../src/core/scene-config.js";
import { describeScene, sceneMenu } from "../src/ui/build-info.js";
import { contentHash, deployPlan, packageProblems } from "../build/scene-packages.js";

const REPO = new URL("../../", import.meta.url).pathname;
const FIX = JSON.parse(readFileSync(join(REPO, "shared/fixtures/contracts/scene-index.json"), "utf8"));
const VERSIONED = FIX.cases.find((/** @type {any} */ c) => c.name === "versioned").index;
const sha = (/** @type {Buffer | string} */ b) => createHash("sha256").update(b).digest("hex");

describe("shared scene-index fixture (same cases as pytest and Swift)", () => {
  test.each(FIX.cases.map((/** @type {any} */ c) => [c.name, c]))("%s", (_n, c) => {
    expect([...new Set(indexProblems(c.index).map((p) => p.code))].sort()).toEqual(c.problems);
  });
  test.each(FIX.views.map((/** @type {any} */ c) => [c.name, c]))("production view: %s", (_n, c) => {
    const { view, dropped, error } = productionView(c.index);
    expect(view).toEqual(c.production);
    expect(dropped).toEqual(c.dropped);
    expect(error).toEqual(c.error ?? null);
  });
  test("resolve cases", () => {
    for (const r of FIX.resolve) {
      let got;
      try {
        got = resolveScene(VERSIONED, { scene: r.query.scene ?? null, v: r.query.v ?? null });
      } catch (e) {
        got = { error: /** @type {ResolveError} */ (e).code };
      }
      expect(got, JSON.stringify(r.query)).toEqual(r.expect);
    }
  });
  test("the Round 2 index defaults to the published bedroom package", () => {
    const idx = parseSceneIndex(JSON.parse(readFileSync(join(REPO, "viewer/public/scenes/index.json"), "utf8")));
    expect(idx.scenes.map((scene) => scene.name)).toEqual(["bedroom"]);
    expect(resolveScene(idx, {})).toMatchObject({ name: "bedroom", path: "bedroom/v5/", versioned: true, channel: "production" });
    expect(resolveScene(idx, { scene: "bedroom" })).toEqual(resolveScene(idx, {}));
  });
});

// --- a tiny versioned package on disk, served through a fake fetch -------------------------------------------------

const root = mkdtempSync(join(tmpdir(), "namma-m5-"));
afterAll(() => rmSync(root, { recursive: true, force: true }));

/** @param {string} venue @param {number} n @param {Record<string, any>} [extraScene] */
function writePackage(venue, n, extraScene = {}) {
  const dir = join(root, "scenes", venue, `v${n}`);
  mkdirSync(dir, { recursive: true });
  const scene = { version: 1, splat: { url: "splat.spz", mobileUrl: "splat-mobile.spz", matrix: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] },
    spawn: { x: 0, z: 0, yaw: 0 }, ...extraScene };
  const files = { "scene.json": JSON.stringify(scene), "splat.spz": `desktop splat v${n}`, "splat-mobile.spz": `mobile v${n}` };
  for (const [k, v] of Object.entries(files)) writeFileSync(join(dir, k), v);
  const entries = Object.entries(files).map(([path, v]) => ({ path, bytes: Buffer.byteLength(v), sha256: sha(v) })).sort((a, b) => (a.path < b.path ? -1 : 1));
  const build = { version: 1, venue, sceneVersion: n, contentHash: contentHash(entries), files: entries };
  writeFileSync(join(dir, "build.json"), JSON.stringify(build));
  return { dir, build };
}
const p1 = writePackage("campus", 1);
const p2 = writePackage("campus", 2, { ar: { zones: [] } });
const p3 = writePackage("campus", 3);
/** @param {number} n @param {string} hash @param {"production" | "development"} [channel] @param {string[]} [labels] */
const rec = (n, hash, channel = "production", labels = []) => ({ version: n, path: `campus/v${n}/`, contentHash: hash, channel, labels });
const INDEX = {
  default: "demo",
  scenes: [{ name: "demo", title: "Demo", synthetic: true },
    { name: "campus", title: "Campus", active: 2, versions: [rec(1, p1.build.contentHash), rec(2, p2.build.contentHash), rec(3, p3.build.contentHash, "development", ["synthetic", "gate-overridden"])] }],
};
writeFileSync(join(root, "scenes", "index.json"), JSON.stringify(INDEX));
mkdirSync(join(root, "scenes", "demo"), { recursive: true });
writeFileSync(join(root, "scenes", "demo", "scene.json"), JSON.stringify({ version: 1, splat: { url: "s.ply", matrix: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] }, spawn: { x: 0, z: 0, yaw: 0 } }));

/** @type {string[]} */
let requested = [];
/** Static-host stand-in: relative URLs under ./scenes map to the temp folder. @param {string} url */
const fakeFetch = async (url) => {
  requested.push(url);
  if (!url.startsWith("./scenes/")) throw new Error(`unexpected absolute URL ${url}`);
  try {
    return new Response(readFileSync(join(root, url.slice(2))));
  } catch {
    return new Response("not found", { status: 404 });
  }
};

describe("openScene: version resolution and integrity", () => {
  test("bare versioned scene opens the active version; ?v= pins one", async () => {
    const a = await openScene({ scene: "campus" }, { fetchFn: fakeFetch });
    expect(a.resolved).toMatchObject({ version: 2, active: true });
    expect(a.cfg.baseUrl).toBe("./scenes/campus/v2/");
    expect(a.build.contentHash).toBe(p2.build.contentHash);
    const b = await openScene({ scene: "campus", v: "1" }, { fetchFn: fakeFetch });
    expect(b.resolved).toMatchObject({ version: 1, active: false });
    expect(b.cfg.baseUrl).toBe("./scenes/campus/v1/");
  });
  test("all URLs stay relative (static hosting under any sub-path)", async () => {
    requested = [];
    await openScene({ scene: "campus" }, { fetchFn: fakeFetch });
    expect(requested.every((u) => u.startsWith("./scenes/"))).toBe(true);
    expect(requested).toEqual(["./scenes/index.json", "./scenes/campus/v2/build.json", "./scenes/campus/v2/scene.json"]);
  });
  test("legacy scenes and the default load exactly as before", async () => {
    const d = await openScene({}, { fetchFn: fakeFetch });
    expect(d.resolved).toEqual({ name: "demo", path: "demo/", versioned: false });
    expect(d.cfg.baseUrl).toBe("./scenes/demo/");
    expect(d.build).toBeNull();
  });
  test("a local-only scene (not in the index) still opens by ?scene=", async () => {
    mkdirSync(join(root, "scenes", "localonly"), { recursive: true });
    writeFileSync(join(root, "scenes", "localonly", "scene.json"), readFileSync(join(root, "scenes", "demo", "scene.json")));
    const l = await openScene({ scene: "localonly" }, { fetchFn: fakeFetch });
    expect(l.cfg.baseUrl).toBe("./scenes/localonly/");
    expect(l.entry).toBeNull();
  });
  test("unknown version: error lists the published versions to open instead", async () => {
    const err = await openScene({ scene: "campus", v: "9" }, { fetchFn: fakeFetch }).catch((e) => e);
    expect(err).toBeInstanceOf(SceneLoadError);
    expect(err.code).toBe("unknown-version");
    expect(err.links.map((/** @type {any} */ l) => l.href)).toEqual(["?scene=campus&v=1", "?scene=campus&v=2", "?scene=campus&v=3"]);
    expect(err.links[1].label).toBe("v2 (active)");
  });
  test("unknown scene: list of scenes; a legacy scene with ?v= is refused", async () => {
    const e1 = await openScene({ scene: "nope", v: "1" }, { fetchFn: fakeFetch }).catch((e) => e);
    expect(e1.code).toBe("unknown-scene");
    expect(e1.links.length).toBe(2);
    const e2 = await openScene({ scene: "demo", v: "1" }, { fetchFn: fakeFetch }).catch((e) => e);
    expect(e2.code).toBe("not-versioned");
  });
  test("index unreachable: retry offered", async () => {
    const down = async () => { throw new TypeError("Failed to fetch"); };
    const err = await openScene({}, { fetchFn: down }).catch((e) => e);
    expect(err.code).toBe("index-unavailable");
    expect(err.retry).toBe(true);
  });
  test("a package that does not match the index is refused (hash mismatch, tampered scene.json, missing files)", async () => {
    const bad = JSON.parse(JSON.stringify(INDEX));
    bad.scenes[1].versions[0].contentHash = "f".repeat(64);
    const withIndex = (/** @type {any} */ idx) => async (/** @type {string} */ u) => (u === "./scenes/index.json" ? new Response(JSON.stringify(idx)) : fakeFetch(u));
    const e1 = await openScene({ scene: "campus", v: "1" }, { fetchFn: withIndex(bad) }).catch((e) => e);
    expect(e1.code).toBe("hash-mismatch");
    expect(e1.retry).toBe(true);
    const tampered = async (/** @type {string} */ u) => (u.endsWith("campus/v1/scene.json") ? new Response('{"version":1}') : fakeFetch(u));
    const e2 = await openScene({ scene: "campus", v: "1" }, { fetchFn: tampered }).catch((e) => e);
    expect(e2.code).toBe("hash-mismatch");
    expect(e2.message).toContain("scene.json does not match");
    const missing = async (/** @type {string} */ u) => (u.endsWith("build.json") ? new Response("", { status: 404 }) : fakeFetch(u));
    const e3 = await openScene({ scene: "campus" }, { fetchFn: missing }).catch((e) => e);
    expect(e3.code).toBe("package-incomplete");
    expect(e3.links.map((/** @type {any} */ l) => l.href)).toEqual(["?scene=campus&v=1", "?scene=campus&v=3"]);
  });
});

describe("desktop and mobile splat", () => {
  test("touch devices get the mobile splat when there is one; desktop always the full splat", () => {
    const cfg = { baseUrl: "./scenes/campus/v2/", splat: { url: "splat.spz", mobileUrl: "splat-mobile.spz" } };
    expect(chooseSplatUrl(cfg, false)).toBe("./scenes/campus/v2/splat.spz");
    expect(chooseSplatUrl(cfg, true)).toBe("./scenes/campus/v2/splat-mobile.spz");
    expect(chooseSplatUrl({ baseUrl: "./scenes/demo/", splat: { url: "s.ply" } }, true)).toBe("./scenes/demo/s.ply");
  });
});

describe("footer and picker", () => {
  const entry = INDEX.scenes[1];
  test("version, content hash and labels are explicit", () => {
    const active = describeScene({ resolved: resolveScene(/** @type {any} */ (INDEX), { scene: "campus" }), entry: /** @type {any} */ (entry), build: p2.build, index: /** @type {any} */ (INDEX) });
    expect(active.line).toBe(`Campus · v2 · ${p2.build.contentHash.slice(0, 12)}`);
    expect(active.badges).toEqual([]);
    const dev = describeScene({ resolved: resolveScene(/** @type {any} */ (INDEX), { scene: "campus", v: "3" }), entry: /** @type {any} */ (entry), build: p3.build, index: /** @type {any} */ (INDEX) });
    expect(dev.badges.map((b) => b.id)).toEqual(["development", "synthetic", "gate-overridden", "older"]);
    expect(dev.line).toContain("v3 (not active)");
    expect(dev.older).toEqual({ active: 2, href: "?scene=campus" });
    const demo = describeScene({ resolved: { name: "demo", path: "demo/", versioned: false }, entry: /** @type {any} */ (INDEX.scenes[0]), build: null, index: /** @type {any} */ (INDEX) });
    expect(demo.line).toBe("Demo · unversioned");
    expect(demo.badges.map((b) => b.id)).toEqual(["synthetic"]);
    const devBuild = describeScene({ resolved: { name: "demo", path: "demo/", versioned: false }, entry: /** @type {any} */ (INDEX.scenes[0]), build: null, index: /** @type {any} */ ({ ...INDEX, channel: "development" }) });
    expect(devBuild.badges[0].id).toBe("dev-build");
  });
  test("picker lists every scene and version, newest first, marking the current one", () => {
    const m = sceneMenu(/** @type {any} */ (INDEX), resolveScene(/** @type {any} */ (INDEX), { scene: "campus", v: "1" }));
    expect(m.map((s) => [s.name, s.current, s.synthetic])).toEqual([["demo", false, true], ["campus", true, false]]);
    expect(m[1].versions.map((v) => [v.label, v.href, v.current])).toEqual([
      ["v3 · development", "?scene=campus&v=3", false], ["v2 (active)", "?scene=campus&v=2", false], ["v1", "?scene=campus&v=1", true]]);
  });
});

describe("build plugin deploy plan", () => {
  test("production drops development versions and labels nothing; development keeps all and labels the index", () => {
    const prod = deployPlan(INDEX, "production");
    expect(prod.dropped).toEqual(["campus/v3"]);
    expect(prod.view.scenes[1].versions?.map((v) => v.version)).toEqual([1, 2]);
    expect(prod.view.channel).toBeUndefined();
    const dev = deployPlan(INDEX, "development");
    expect(dev.view.channel).toBe("development");
    expect(dev.view.scenes[1].versions?.length).toBe(3);
    const devDefault = { ...INDEX, default: "campus", scenes: [INDEX.scenes[0], { ...INDEX.scenes[1], active: 3 }] };
    expect(() => deployPlan(devDefault, "production")).toThrow("no production version");
  });
  test("package checks: content hash rule, tampering, extra files, budgets", () => {
    const v = INDEX.scenes[1].versions?.[0];
    expect(packageProblems(p1.dir, { name: "campus" }, /** @type {any} */ (v))).toEqual([]);
    writeFileSync(join(p1.dir, "stray.txt"), "x");
    writeFileSync(join(p1.dir, "splat.spz"), "changed");
    const problems = packageProblems(p1.dir, { name: "campus" }, /** @type {any} */ (v));
    expect(problems).toContain("campus/v1/splat.spz: does not match build.json");
    expect(problems).toContain("campus/v1/stray.txt: not listed in build.json");
    const big = writePackage("bigvenue", 1);
    truncateSync(join(big.dir, "splat-mobile.spz"), 15_000_001); // sparse
    const b = JSON.parse(readFileSync(join(big.dir, "build.json"), "utf8"));
    const e = b.files.find((/** @type {any} */ f) => f.path === "splat-mobile.spz");
    e.bytes = 15_000_001;
    e.sha256 = sha(readFileSync(join(big.dir, "splat-mobile.spz")));
    b.contentHash = contentHash(b.files);
    writeFileSync(join(big.dir, "build.json"), JSON.stringify(b));
    const bp = packageProblems(big.dir, { name: "bigvenue" }, /** @type {any} */ ({ version: 1, path: "bigvenue/v1/", contentHash: b.contentHash }));
    expect(bp).toEqual(["bigvenue/v1/splat-mobile.spz: mobile splat over 15 MB"]);
  });
  test("the JS content-hash rule equals the pipeline's (sorted path:sha256; concatenation)", () => {
    const files = [{ path: "b", sha256: "2" }, { path: "a", sha256: "1" }];
    expect(contentHash(files)).toBe(sha("a:1;b:2;"));
  });
});
