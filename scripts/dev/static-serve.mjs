// Local static hosting that behaves like the deployment (M5-A): serves a built site (viewer/dist) with the cache and
// content-type headers from vercel.json, optionally under a sub-path, GET/HEAD only (no server-side code at all, so
// the development editor endpoints cannot exist). Offline/hotspot demo: bind 0.0.0.0 and open the Mac's address.
//
//   node scripts/dev/static-serve.mjs viewer/dist [--port 4173] [--host 127.0.0.1] [--base /namma/]
//
// No npm dependencies. The vercel.json `source` subset used by this repository is supported: literal paths, raw
// regular-expression groups "(...)" (lookaheads included) and ":name" / ":name*" parameters.
import { createReadStream, existsSync, readFileSync, statSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";

export const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".json": "application/json", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".svg": "image/svg+xml",
  ".wasm": "application/wasm", ".md": "text/markdown; charset=utf-8", ".txt": "text/plain; charset=utf-8",
  ".spz": "application/octet-stream", ".ply": "application/octet-stream", ".arworldmap": "application/octet-stream",
  ".zip": "application/zip",
};

/** vercel.json `source` -> RegExp over the path below the base (leading "/"). @param {string} source */
export function sourceToRegExp(source) {
  let out = "";
  for (let i = 0; i < source.length; ) {
    const c = source[i];
    if (c === "(") {
      let depth = 0, j = i;
      for (; j < source.length; j++) {
        if (source[j] === "\\") { j++; continue; }
        if (source[j] === "(") depth++;
        if (source[j] === ")" && --depth === 0) break;
      }
      out += source.slice(i, j + 1);
      i = j + 1;
    } else if (c === ":") {
      const m = /^:([A-Za-z_]\w*)(\*)?/.exec(source.slice(i));
      if (!m) throw new Error(`bad parameter in ${source}`);
      out += m[2] ? "(.*)" : "([^/]+)";
      i += m[0].length;
    } else {
      out += /[.+?^${}|[\]\\]/.test(c) ? `\\${c}` : c;
      i += 1;
    }
  }
  return new RegExp(`^${out}$`);
}

/** Headers for one path: every matching rule applies; a later rule replaces an earlier value of the same key. */
export function headersFor(rules, path) {
  const out = {};
  for (const r of rules) if (r.re.test(path)) for (const h of r.headers) out[h.key.toLowerCase()] = h.value;
  return out;
}

export function loadRules(vercelJson) {
  const cfg = JSON.parse(readFileSync(vercelJson, "utf8"));
  return (cfg.headers ?? []).map((h) => ({ source: h.source, re: sourceToRegExp(h.source), headers: h.headers }));
}

export function createStaticServer({ root, base = "/", rules = [] }) {
  const dir = resolve(root);
  const prefix = base.endsWith("/") ? base : `${base}/`;
  return createServer((req, res) => {
    const url = new URL(req.url ?? "/", "http://local");
    if (req.method !== "GET" && req.method !== "HEAD") {
      res.writeHead(405, { Allow: "GET, HEAD", "Content-Type": "text/plain" });
      return res.end("static hosting: GET and HEAD only\n");
    }
    if (!url.pathname.startsWith(prefix) && `${url.pathname}/` !== prefix) {
      res.writeHead(404, { "Content-Type": "text/plain" });
      return res.end("not under the base path\n");
    }
    if (`${url.pathname}/` === prefix) {           // /namma -> /namma/ (as static hosts do)
      res.writeHead(308, { Location: `${prefix}${url.search}` });
      return res.end();
    }
    let rel;
    try {
      rel = decodeURIComponent(url.pathname.slice(prefix.length - 1)); // keeps the leading "/"
    } catch {
      res.writeHead(400);
      return res.end();
    }
    let file = resolve(dir, `.${rel}`);
    if (file !== dir && !file.startsWith(dir + sep)) {
      res.writeHead(404);
      return res.end();
    }
    if (existsSync(file) && statSync(file).isDirectory()) {
      file = join(file, "index.html");
      rel = `${rel.endsWith("/") ? rel : `${rel}/`}index.html`.replace(/^\/index\.html$/, "/");
    }
    if (!existsSync(file) || !statSync(file).isFile()) {
      res.writeHead(404, { "Content-Type": "text/plain", "Cache-Control": "no-store" });
      return res.end("not found\n");
    }
    const headers = { "content-type": TYPES[extname(file).toLowerCase()] ?? "application/octet-stream",
      "content-length": String(statSync(file).size), ...headersFor(rules, rel) };
    res.writeHead(200, headers);
    if (req.method === "HEAD") return res.end();
    createReadStream(file).pipe(res);
  });
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const opt = (name, def) => (args.includes(name) ? args[args.indexOf(name) + 1] : def);
  const root = args.find((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--")) ?? "viewer/dist";
  const repo = resolve(fileURLToPath(import.meta.url), "../../..");
  const rules = loadRules(opt("--vercel", join(repo, "vercel.json")));
  const port = Number(opt("--port", "4173"));
  const host = opt("--host", "127.0.0.1");
  const base = opt("--base", "/");
  createStaticServer({ root, base, rules }).listen(port, host, () => {
    console.log(`static-serve: ${resolve(root)} at http://${host}:${port}${base} (vercel.json headers, GET/HEAD only)`);
  });
}
