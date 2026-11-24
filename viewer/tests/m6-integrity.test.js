// M6-A correction of the plain-HTTP integrity gap (D-M6A-R M6R-14): scene.json is verified with a pure-JavaScript
// SHA-256 when WebCrypto is unavailable (insecure origins such as the hotspot preview), WebCrypto stays preferred,
// and verification is never skipped. The browser half (a real insecure context) is the `m6-insecure` smoke mode.
import { createHash, webcrypto } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, describe, expect, test } from "vitest";
import { digestHex, sha256HexSync } from "../src/core/sha256.js";
import { openScene } from "../src/core/scene-config.js";
import { contentHash } from "../build/scene-packages.js";
import { coverageSummary, describeScene } from "../src/ui/build-info.js";

const REPO = new URL("../../", import.meta.url).pathname;
const node = (/** @type {Uint8Array} */ b) => createHash("sha256").update(b).digest("hex");
const enc = (/** @type {string} */ s) => new TextEncoder().encode(s);

/** Deterministic pseudo-random bytes (xorshift32), so failures reproduce. @param {number} n @param {number} seed */
function bytes(n, seed) {
  const out = new Uint8Array(n);
  let x = seed >>> 0 || 1;
  for (let i = 0; i < n; i++) {
    x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0;
    out[i] = x & 0xff;
  }
  return out;
}

describe("pure-JavaScript SHA-256", () => {
  test("FIPS 180-4 / NIST known answers", () => {
    expect(sha256HexSync(enc(""))).toBe("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
    expect(sha256HexSync(enc("abc"))).toBe("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    expect(sha256HexSync(enc("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq")))
      .toBe("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1");
    expect(sha256HexSync(new Uint8Array(1000000).fill(0x61)))
      .toBe("cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0");
  });
  test("equals node:crypto for every length 0-300 (all padding boundaries) and larger buffers", () => {
    for (let n = 0; n <= 300; n++) {
      const b = bytes(n, n + 7);
      expect(sha256HexSync(b), `length ${n}`).toBe(node(b));
    }
    for (const n of [1023, 1024, 4096, 65535, 65536, 200003]) {
      const b = bytes(n, n);
      expect(sha256HexSync(b), `length ${n}`).toBe(node(b));
    }
  });
  test("one flipped bit anywhere changes the digest", () => {
    const b = bytes(777, 3);
    const ref = sha256HexSync(b);
    for (const i of [0, 55, 56, 63, 64, 400, 776]) {
      const c = b.slice();
      c[i] ^= 1;
      expect(sha256HexSync(c)).not.toBe(ref);
    }
  });
  test("digestHex prefers WebCrypto, falls back to JavaScript, and both agree", async () => {
    const b = bytes(5000, 11);
    const native = await digestHex(b, { subtle: /** @type {any} */ (webcrypto.subtle) });
    const js = await digestHex(b.buffer, { subtle: null });
    expect(native).toEqual({ hex: node(b), method: "webcrypto" });
    expect(js).toEqual({ hex: node(b), method: "js" });
  });
  test("reproduces every sha256 the pipeline's packager wrote for the shared package fixture", () => {
    const dir = join(REPO, "shared/fixtures/packages/tiny-room/v1");
    const build = JSON.parse(readFileSync(join(dir, "build.json"), "utf8"));
    expect(build.files.length).toBeGreaterThan(3);
    for (const f of build.files) expect(sha256HexSync(readFileSync(join(dir, f.path))), f.path).toBe(f.sha256);
  });
});

// --- openScene without WebCrypto (what a plain-http hotspot origin gives the page) ---------------------------------

const root = mkdtempSync(join(tmpdir(), "namma-m6-int-"));
afterAll(() => rmSync(root, { recursive: true, force: true }));
const sha = (/** @type {string} */ s) => createHash("sha256").update(s).digest("hex");
const dir = join(root, "scenes", "hall", "v1");
mkdirSync(dir, { recursive: true });
const SCENE = JSON.stringify({ version: 1, splat: { url: "splat.spz", matrix: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1] }, spawn: { x: 0, z: 0, yaw: 0 } });
const FILES = { "scene.json": SCENE, "splat.spz": "splat bytes" };
for (const [k, v] of Object.entries(FILES)) writeFileSync(join(dir, k), v);
const entries = Object.entries(FILES).map(([path, v]) => ({ path, bytes: Buffer.byteLength(v), sha256: sha(v) })).sort((a, b) => (a.path < b.path ? -1 : 1));
const BUILD = { version: 1, venue: "hall", sceneVersion: 1, contentHash: contentHash(entries), files: entries };
const INDEX = { default: "hall", scenes: [{ name: "hall", active: 1, versions: [{ version: 1, path: "hall/v1/", contentHash: BUILD.contentHash, channel: "production", labels: [] }] }] };

/** @param {(u: string) => string | null} [override] */
const fetcher = (override) => async (/** @type {string} */ u) => {
  const o = override?.(u);
  if (o !== null && o !== undefined) return new Response(o);
  if (u === "./scenes/index.json") return new Response(JSON.stringify(INDEX));
  if (u === "./scenes/hall/v1/build.json") return new Response(JSON.stringify(BUILD));
  try { return new Response(readFileSync(join(root, u.replace(/^\.\//, "")))); } catch { return new Response("", { status: 404 }); }
};

describe("openScene verifies scene.json without WebCrypto", () => {
  test("an intact package loads and reports the JavaScript digest", async () => {
    const r = await openScene({ scene: "hall" }, { fetchFn: fetcher(), subtle: null });
    expect(r.verified).toEqual({ sceneJson: true, method: "js" });
    const n = await openScene({ scene: "hall" }, { fetchFn: fetcher(), subtle: /** @type {any} */ (webcrypto.subtle) });
    expect(n.verified).toEqual({ sceneJson: true, method: "webcrypto" });
  });
  test("a tampered scene.json is refused (was silently accepted before M6-A)", async () => {
    const tampered = SCENE.replace('"yaw":0', '"yaw":1');
    expect(tampered).not.toBe(SCENE);
    const e = await openScene({ scene: "hall" }, { fetchFn: fetcher((u) => (u.endsWith("hall/v1/scene.json") ? tampered : null)), subtle: null }).catch((x) => x);
    expect(e.code).toBe("hash-mismatch");
    expect(e.message).toContain("scene.json does not match");
    expect(e.retry).toBe(true);
  });
  test("a build.json that does not list scene.json cannot be used (never skipped)", async () => {
    const noScene = JSON.stringify({ ...BUILD, files: entries.filter((f) => f.path !== "scene.json") });
    const e = await openScene({ scene: "hall" }, { fetchFn: fetcher((u) => (u.endsWith("build.json") ? noScene : null)), subtle: null }).catch((x) => x);
    expect(e.code).toBe("hash-mismatch");
    expect(e.message).toContain("does not list a checksum for scene.json");
  });
});

describe("partial releases show what they leave out (M6R-13)", () => {
  const cov = { complete: false, zones: ["zone-1", "zone-2", "zone-3"], unresolvedZones: ["zone-3"],
    unresolvedUnits: ["zone-3/s0", "zone-2/s1"], excludedPois: ["cabinet"] };
  test("coverage summary names unresolved zones, segments and unpublished places", () => {
    expect(coverageSummary(cov)).toBe("Coverage: zone zone-3 not reconstructed (unregistered); segment zone-2/s1 not reconstructed; places not published: cabinet");
    expect(coverageSummary({ complete: true })).toBeNull();
    expect(coverageSummary({ complete: false, excludedSegments: [1], excludedPois: [] })).toBe("Coverage: segment 1 not reconstructed");
    expect(coverageSummary({ complete: false, excludedPois: null })).toBe("Coverage: POI coverage unknown");
  });
  test("the footer of a partial version carries the summary next to its acknowledgement", () => {
    const entry = { name: "hall", active: 1, versions: [{ version: 1, path: "hall/v1/", contentHash: "a".repeat(64), channel: "production",
      labels: ["partial"], partialAck: "zone 3 recaptured tomorrow", coverage: cov }] };
    const d = describeScene({ resolved: /** @type {any} */ ({ name: "hall", versioned: true, version: 1, active: true, channel: "production", contentHash: "a".repeat(64) }),
      entry: /** @type {any} */ (entry), build: null, index: null });
    const ids = d.badges.map((b) => b.id);
    expect(ids).toEqual(["partial", "partial-ack", "coverage"]);
    expect(d.badges[2].text).toContain("zone zone-3 not reconstructed");
  });
});
