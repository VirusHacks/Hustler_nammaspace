// M1.5: editor document model, the dev-only save endpoint (validation, persistence, security) and production exclusion.
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, test } from "vitest";
import { addEdit, addPoi, addRoom, createDoc, deletePoi, merged, newId, polygonAnchor, rectFrom, removeEdit, serialize, setFields, slugify, validate } from "../src/editor/editor-state.js";
import { API_PREFIX, HttpError, editorMiddleware, nammaEditorPlugin, readEditorFiles, saveEditorFile, sameOrigin, sha256 } from "../src/editor/save-server.js";
import { pointInPolygon } from "../src/nav/pois.js";

const SCENES = new URL("../public/scenes/", import.meta.url).pathname;
const gen = { version: 1, pois: [{ id: "desk", label: "Desk", position: [1, 0.7, 1] }] };

describe("editor document model", () => {
  test("add, edit, move, view pose and delete (tombstone) a POI", () => {
    let d = createDoc(gen, null, null);
    const { doc, id } = addPoi(d, { label: "Help Desk!", position: [2, 1, 2] });
    expect(id).toBe("help-desk");
    d = setFields(doc, id, { aliases: ["info"], category: "service", position: [2.5, 1, 2] });
    d = setFields(d, "desk", { label: "Front desk" }); // override a generated POI
    expect(merged(d).map((p) => [p.id, p.label])).toEqual([["desk", "Front desk"], ["help-desk", "Help Desk!"]]);
    d = deletePoi(d, "desk");
    expect(d.manual.pois.find((p) => p.id === "desk")).toEqual({ id: "desk", deleted: true });
    expect(merged(d).map((p) => p.id)).toEqual(["help-desk"]);
    expect(validate(d)).toEqual([]);
  });
  test("new ids never reuse an existing or deleted id", () => {
    let d = createDoc(gen, null, null);
    d = deletePoi(d, "desk");
    expect(newId(d, "Desk")).toBe("desk-2");
    expect(slugify("  Café — Main  ")).toBe("cafe-main");
  });
  test("a cleared field is removed (so the saved file reloads identically)", () => {
    let d = createDoc(gen, null, null);
    d = setFields(d, "desk", { category: "furniture" });
    d = setFields(d, "desk", { category: undefined });
    expect(d.manual.pois[0]).toEqual({ id: "desk" });
  });
  test("rooms: valid polygon with an inside label anchor; invalid outlines rejected", () => {
    const L = /** @type {[number, number][]} */ ([[0, 0], [4, 0], [4, 1], [1, 1], [1, 4], [0, 4]]);
    const [ax, az] = polygonAnchor(L);
    expect(pointInPolygon(ax, az, L)).toBe(true);
    const { doc } = addRoom(createDoc(gen, null, null), "Hall", "room", L);
    const room = merged(doc).find((p) => p.category === "room");
    expect(room?.polygon).toHaveLength(6);
    expect(validate(doc)).toEqual([]);
    expect(() => addRoom(doc, "Bow", "zone", [[0, 0], [2, 2], [2, 0], [0, 2]])).toThrow(/self-intersect/);
    expect(() => addRoom(doc, "Line", "room", [[0, 0], [1, 1]])).toThrow(/3 vertices/);
  });
  test("spatial edits: blocker line/rect, clear rect, stair area; tiny shapes rejected; removal", () => {
    let d = createDoc(gen, null, { version: 1 });
    d = addEdit(d, "blockers", { line: [[0, 0], [2, 0]], width: 0.1 });
    d = addEdit(d, "blockers", { rect: rectFrom([2, 2], [1, 1]) });
    d = addEdit(d, "clears", { rect: rectFrom([0, 0], [0.5, 0.5]) });
    d = addEdit(d, "stairs", { rect: rectFrom([3, 0], [4, 2]) });
    expect(d.edits.blockers?.[1]).toEqual({ rect: [1, 1, 2, 2] });
    expect(validate(d)).toEqual([]);
    expect(() => addEdit(d, "clears", { rect: [0, 0, 0.01, 1] })).toThrow(/5 cm/);
    expect(() => addEdit(d, "stairs", { line: [[0, 0], [1, 0]] })).toThrow(/only blockers/);
    d = removeEdit(d, "clears", 0);
    expect(d.edits.clears).toBeUndefined();
  });
  test("validation reports invalid data", () => {
    const d = createDoc(gen, { version: 1, pois: [{ id: "Bad Id" }] }, { version: 1, blockers: [{ rect: [2, 0, 1, 1] }] });
    expect(validate(d).length).toBe(2);
    const incomplete = createDoc(gen, { version: 1, pois: [{ id: "new-thing", label: "New" }] }, { version: 1 });
    expect(validate(incomplete)[0]).toMatch(/position/);
  });
});

/** A throwaway scenes root with copies of the demo scene files. */
function sandbox() {
  const root = mkdtempSync(join(tmpdir(), "namma-editor-"));
  mkdirSync(join(root, "demo"));
  for (const f of ["scene.json", "pois.json", "pois.manual.json", "edits.json"]) copyFileSync(join(SCENES, "demo", f), join(root, "demo", f));
  return root;
}

describe("save endpoint (dev only)", () => {
  test("reads the editable files with hashes", () => {
    const root = sandbox();
    const info = readEditorFiles(root, "demo");
    expect(info.declared).toEqual({ pois: true, edits: true });
    expect(info.files["pois.manual.json"].hash).toBe(sha256(readFileSync(join(root, "demo", "pois.manual.json"))));
  });
  test("persists POI changes, deletions and spatial edits atomically; reload returns them", () => {
    const root = sandbox();
    const info = readEditorFiles(root, "demo");
    let d = createDoc(info.generated, info.files["pois.manual.json"].content, info.files["edits.json"].content);
    d = setFields(d, "red-box", { label: "Big red box" });
    d = deletePoi(d, "pink-wall");
    d = addRoom(d, "Corner zone", "zone", [[0.2, 0.2], [1.2, 0.2], [1.2, 1.2], [0.2, 1.2]]).doc;
    d = addEdit(addEdit(addEdit(d, "blockers", { rect: [1, 1, 2, 2] }), "clears", { rect: [3, 3, 3.5, 3.5] }), "stairs", { rect: [0.5, 0.5, 1, 1] });
    d = addEdit(d, "blockers", { line: [[0, 2], [1, 2]], width: 0.1 });
    const a = saveEditorFile(root, { scene: "demo", file: "pois.manual.json", content: d.manual, baseHash: info.files["pois.manual.json"].hash });
    const b = saveEditorFile(root, { scene: "demo", file: "edits.json", content: d.edits, baseHash: info.files["edits.json"].hash });
    expect(a.ok && b.ok).toBe(true);
    const again = readEditorFiles(root, "demo"); // "browser reload"
    const reloaded = merged(createDoc(again.generated, again.files["pois.manual.json"].content, null));
    expect(reloaded.find((p) => p.id === "red-box")?.label).toBe("Big red box");
    expect(reloaded.some((p) => p.id === "pink-wall")).toBe(false); // deletion persists
    expect(reloaded.some((p) => p.id === "corner-zone" && p.polygon)).toBe(true);
    expect(again.files["edits.json"].content).toEqual(d.edits);
    expect(again.files["pois.manual.json"].hash).toBe(a.hash);
    expect(readdirSync(join(root, "demo")).filter((f) => f.endsWith(".tmp"))).toEqual([]); // no temp files left
    expect(readFileSync(join(root, "demo", "pois.manual.json"), "utf8")).toBe(serialize(d.manual));
  });
  test("rejects invalid data without touching the file", () => {
    const root = sandbox();
    const before = readFileSync(join(root, "demo", "edits.json"), "utf8");
    const h = sha256(before);
    expect(() => saveEditorFile(root, { scene: "demo", file: "edits.json", content: { version: 1, blockers: [{ rect: [2, 0, 1, 1] }] }, baseHash: h })).toThrow(HttpError);
    expect(() => saveEditorFile(root, { scene: "demo", file: "pois.manual.json", content: { version: 1, pois: [{ id: "new", label: "x" }] },
      baseHash: sha256(readFileSync(join(root, "demo", "pois.manual.json"))) })).toThrow(/position/);
    expect(readFileSync(join(root, "demo", "edits.json"), "utf8")).toBe(before);
  });
  test("path traversal and non-editor files are refused", () => {
    const root = sandbox();
    writeFileSync(join(root, "secret.json"), "{}");
    for (const scene of ["../demo", "..", "demo/../..", "/etc", "demo%2f..", "DEMO", "", 5]) {
      expect(() => saveEditorFile(root, { scene, file: "edits.json", content: { version: 1 }, baseHash: "missing" }), String(scene)).toThrow(HttpError);
    }
    for (const file of ["scene.json", "../scene.json", "grid.png", "pois.json", "/tmp/x.json"]) {
      expect(() => saveEditorFile(root, { scene: "demo", file, content: { version: 1 }, baseHash: "missing" }), file).toThrow(/only pois.manual.json and edits.json/);
    }
    expect(() => readEditorFiles(root, "nope")).toThrow(/not found/);
  });
  test("a stale base hash (another session saved) is a 409 conflict, nothing overwritten", () => {
    const root = sandbox();
    const info = readEditorFiles(root, "demo");
    saveEditorFile(root, { scene: "demo", file: "edits.json", content: { version: 1, stairs: [{ rect: [0, 0, 1, 1] }] }, baseHash: info.files["edits.json"].hash });
    try {
      saveEditorFile(root, { scene: "demo", file: "edits.json", content: { version: 1 }, baseHash: info.files["edits.json"].hash });
      throw new Error("expected a conflict");
    } catch (e) {
      expect(/** @type {HttpError} */ (e).status).toBe(409);
    }
    expect(JSON.parse(readFileSync(join(root, "demo", "edits.json"), "utf8")).stairs).toHaveLength(1);
  });
  test("cross-origin requests are refused", () => {
    expect(sameOrigin(/** @type {any} */ ({ headers: { host: "localhost:5173", origin: "http://localhost:5173" } }))).toBe(true);
    expect(sameOrigin(/** @type {any} */ ({ headers: { host: "localhost:5173", origin: "https://evil.example" } }))).toBe(false);
    /** @type {any} */
    const res = { statusCode: 0, headers: {}, setHeader() {}, body: "", end(/** @type {string} */ b) { this.body = b; } };
    editorMiddleware(SCENES)(/** @type {any} */ ({ url: "/files?scene=demo", method: "GET", headers: { host: "a", origin: "http://b" } }), res, () => {});
    expect(res.statusCode).toBe(403);
  });
});

describe("production builds expose no filesystem writes", () => {
  test("the plugin only applies to the dev server, and only in mode 'edit'", () => {
    const plugin = nammaEditorPlugin({ scenesRoot: SCENES });
    expect(plugin.apply).toBe("serve");
    /** @type {any[]} */
    const used = [];
    const server = (/** @type {string} */ mode) => ({ config: { mode, logger: { info() {} } }, middlewares: { use: (/** @type {any[]} */ ...a) => used.push(a) } });
    plugin.configureServer(server("development"));
    expect(used).toEqual([]);
    plugin.configureServer(server("edit"));
    expect(used[0][0]).toBe(API_PREFIX);
  });
  test("the browser loads the editor only in development (import.meta.env.DEV + ?edit)", () => {
    const main = readFileSync(new URL("../src/core/main.js", import.meta.url), "utf8");
    expect(main).toMatch(/import\.meta\.env\.DEV && params\.has\("edit"\)/);
    expect(main).toMatch(/await import\("\.\.\/editor\/editor-ui\.js"\)/);
    expect(main).not.toMatch(/^import .*editor/m); // never a static import
  });
  test("a production build contains no editor code or write endpoint (when dist/ exists)", () => {
    const dist = new URL("../dist/assets/", import.meta.url).pathname;
    if (!existsSync(dist)) return; // `npm run build` first; the M1 report records a fresh build scan
    for (const f of readdirSync(dist)) {
      const text = readFileSync(join(dist, f), "utf8");
      expect(text, f).not.toContain(API_PREFIX);
      expect(text, f).not.toContain("Scene editor");
    }
  });
});
