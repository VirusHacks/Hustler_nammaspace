// Local static-hosting integration check (M5-A). Serves a built site with static-serve.mjs (vercel.json headers) at
// the root and under a sub-path, then checks over real HTTP: direct URLs and refresh, relative asset paths, MIME
// types, cache policies (index refreshable, versioned packages immutable), every package file against build.json,
// development packages absent, no editor endpoints, no path traversal.
//
//   node scripts/dev/hosting-check.mjs viewer/dist [--source-index <index.json used for the build>] [--out results.json]
//
// Exit 0 = every check passed. No npm dependencies.
import { createHash } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { createStaticServer, loadRules } from "./static-serve.mjs";

const args = process.argv.slice(2);
const opt = (name, def) => (args.includes(name) ? args[args.indexOf(name) + 1] : def);
const dist = resolve(args.find((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--")) ?? "viewer/dist");
const repo = resolve(fileURLToPath(import.meta.url), "../../..");
const rules = loadRules(join(repo, "vercel.json"));
const sourceIndex = opt("--source-index", null);
const out = opt("--out", null);

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name}${detail ? ` ${detail}` : ""}`);
};
const sha = (b) => createHash("sha256").update(b).digest("hex");
const IMMUTABLE = "public, max-age=31536000, immutable";

async function listen(base) {
  const server = createStaticServer({ root: dist, base, rules });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  return { server, url: `http://127.0.0.1:${server.address().port}${base}` };
}

async function run(base) {
  const { server, url } = await listen(base);
  const tag = `[${base}]`;
  try {
    const page = await fetch(url);
    const html = await page.text();
    check(`${tag} site root serves index.html`, page.status === 200 && page.headers.get("content-type")?.startsWith("text/html"), page.status);
    check(`${tag} index.html is revalidated (no-cache)`, page.headers.get("cache-control") === "no-cache", page.headers.get("cache-control"));
    check(`${tag} asset paths are relative`, /src="\.\/assets\//.test(html) && !/(src|href)="\/(?!\/)/.test(html));
    const deployed = JSON.parse(readFileSync(join(dist, "scenes/index.json"), "utf8"));
    const versioned = deployed.scenes.filter((s) => s.versions);
    const firstV = versioned[0];
    for (const q of ["?scene=demo", firstV ? `?scene=${firstV.name}&v=${firstV.versions[0].version}` : "?scene=demo", "index.html?scene=demo#@0,0,0,0"]) {
      const r = await fetch(url + q);
      check(`${tag} direct URL / refresh ${q}`, r.status === 200 && (await r.text()) === html);
    }
    if (base !== "/") {
      const r = await fetch(url.slice(0, -1), { redirect: "manual" });
      check(`${tag} sub-path without trailing slash redirects`, r.status === 308 && r.headers.get("location") === base);
    }
    for (const a of readdirSync(join(dist, "assets"))) {
      const r = await fetch(`${url}assets/${a}`);
      const type = r.headers.get("content-type") ?? "";
      const want = a.endsWith(".js") ? "text/javascript" : a.endsWith(".css") ? "text/css" : a.endsWith(".wasm") ? "application/wasm" : "";
      check(`${tag} assets/${a}`, r.status === 200 && r.headers.get("cache-control") === IMMUTABLE && type.startsWith(want), `${type}; ${r.headers.get("cache-control")}`);
      const body = Buffer.from(await r.arrayBuffer());
      check(`${tag} assets/${a} has no editor endpoint`, !body.includes("/__namma/editor"));
    }
    const ir = await fetch(`${url}scenes/index.json`);
    const idx = await ir.json();
    check(`${tag} scenes/index.json refreshable`, ir.headers.get("cache-control") === "no-cache" && ir.headers.get("content-type") === "application/json", ir.headers.get("cache-control"));
    check(`${tag} scenes/index.json is the built one`, JSON.stringify(idx) === JSON.stringify(deployed));
    for (const s of deployed.scenes.filter((x) => !x.versions)) {
      const r = await fetch(`${url}scenes/${s.name}/scene.json`);
      check(`${tag} legacy ${s.name}/scene.json (1 h cache)`, r.status === 200 && r.headers.get("cache-control") === "public, max-age=3600, stale-while-revalidate=86400", r.headers.get("cache-control"));
    }
    for (const s of versioned) {
      for (const v of s.versions) {
        const br = await fetch(`${url}scenes/${v.path}build.json`);
        const build = await br.json();
        check(`${tag} ${v.path}build.json immutable, hash = index`, br.headers.get("cache-control") === IMMUTABLE && build.contentHash === v.contentHash);
        let okFiles = 0;
        const bad = [];
        for (const f of build.files) {
          const r = await fetch(`${url}scenes/${v.path}${f.path.split("/").map(encodeURIComponent).join("/")}`);
          const body = Buffer.from(await r.arrayBuffer());
          const ext = f.path.slice(f.path.lastIndexOf("."));
          const want = { ".spz": "application/octet-stream", ".ply": "application/octet-stream", ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml", ".md": "text/markdown; charset=utf-8", ".arworldmap": "application/octet-stream" }[ext];
          const good = r.status === 200 && sha(body) === f.sha256 && r.headers.get("cache-control") === IMMUTABLE && (!want || r.headers.get("content-type") === want);
          if (good) okFiles++; else bad.push(`${f.path} ${r.status} ${r.headers.get("content-type")}`);
        }
        check(`${tag} ${v.path}: every file served byte-exact, immutable, typed`, okFiles === build.files.length, bad.join("; ") || `${okFiles} files`);
      }
    }
    if (sourceIndex) {
      const src = JSON.parse(readFileSync(sourceIndex, "utf8"));
      for (const s of src.scenes.filter((x) => x.versions)) {
        for (const v of s.versions) {
          const listed = deployed.scenes.find((d) => d.name === s.name)?.versions?.some((d) => d.version === v.version);
          const r = await fetch(`${url}scenes/${v.path}build.json`);
          check(`${tag} ${v.path} ${listed ? "deployed" : "not deployed"} (${v.channel})`, listed ? r.status === 200 : r.status === 404, r.status);
        }
      }
    }
    const post = await fetch(`${url}__namma/editor/save`, { method: "POST", headers: { "content-type": "application/json" }, body: "{}" });
    check(`${tag} no editor save endpoint (POST refused)`, post.status === 405);
    const files = await fetch(`${url}__namma/editor/files?scene=demo`);
    check(`${tag} no editor files endpoint`, files.status === 404);
    const trav = await fetch(`${url}scenes/..%2f..%2fpackage.json`);
    check(`${tag} path traversal refused`, trav.status === 404);
  } finally {
    server.close();
  }
}

for (const base of ["/", "/namma/"]) await run(base);
const failed = results.filter((r) => !r.ok).length;
console.log(`hosting-check: ${results.length - failed}/${results.length} passed`);
if (out) writeFileSync(out, JSON.stringify(results, null, 1));
process.exit(failed ? 1 : 0);
