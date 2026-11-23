import { readdirSync, readFileSync, existsSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { NAV_DEFAULTS, VIEWER_CONTRACTS, decodeHeight, gridBoundsProblems, navParams, validateContract } from "../src/core/contracts.js";
import { parseSceneConfig } from "../src/core/scene-config.js";

const REPO = new URL("../../", import.meta.url);
const json = (/** @type {string} */ rel) => JSON.parse(readFileSync(new URL(rel, REPO), "utf8"));
const { cases } = json("shared/fixtures/contracts/cases.json");

/** scene.json problems in the same shape as validateContract. @param {any} doc */
function sceneProblems(doc) {
  try {
    parseSceneConfig(doc);
    return [];
  } catch (e) {
    return [{ path: String(/** @type {Error} */ (e).message).replace("Invalid scene.json: ", "") }];
  }
}

const JS_CONTRACTS = ["scene", ...VIEWER_CONTRACTS];

describe("shared contract cases (shared/fixtures/contracts/cases.json)", () => {
  const mine = cases.filter((/** @type {any} */ c) => JS_CONTRACTS.includes(c.contract));
  test("the viewer covers scene, pois, pois-manual, edits and grid", () => {
    expect(new Set(mine.map((/** @type {any} */ c) => c.contract))).toEqual(new Set(JS_CONTRACTS));
    expect(mine.length).toBeGreaterThan(30);
  });
  test.each(mine.map((/** @type {any} */ c) => [`${c.contract}: ${c.name}`, c]))("%s", (_, c) => {
    const problems = c.contract === "scene" ? sceneProblems(c.doc) : validateContract(c.contract, c.doc);
    if (c.valid) expect(problems).toEqual([]);
    else expect(problems.some((p) => p.path.startsWith(c.error)), JSON.stringify(problems)).toBe(true);
  });
});

describe("existing scenes stay compatible", () => {
  const dirs = readdirSync(new URL("viewer/public/scenes/", REPO), { withFileTypes: true })
    .filter((d) => d.isDirectory() && existsSync(new URL(`viewer/public/scenes/${d.name}/scene.json`, REPO)))
    .map((d) => `viewer/public/scenes/${d.name}/scene.json`)
    .concat(["test/sample/scene/scene.json"]);
  test.each(dirs)("%s parses unchanged", (rel) => {
    const raw = json(rel);
    const cfg = parseSceneConfig(raw);
    expect(cfg.version).toBe(1);
    expect(cfg.grid.cellSize).toBe(0.05);
    expect(cfg.height).toBeUndefined(); // old scenes: no height map, flat-floor behaviour
    expect(navParams(cfg)).toEqual(NAV_DEFAULTS);
  });
});

test("height decoding: origin + value * step", () => {
  const meta = { origin: -0.4, step: 0.02 };
  expect(decodeHeight(0, meta)).toBe(-0.4);
  expect(decodeHeight(28, meta)).toBeCloseTo(0.16, 12);
  expect(() => decodeHeight(256, meta)).toThrow(RangeError);
  expect(() => decodeHeight(1.5, meta)).toThrow(RangeError);
});

test("nav defaults match the architecture", () => {
  expect(NAV_DEFAULTS).toEqual({ agentRadius: 0.25, clearance: 0.3, maxRise: 0.18, riseWindow: 0.3 });
  expect(navParams({ nav: { clearance: 0.4 } }).clearance).toBe(0.4);
});

describe("pinned grid bounds (shared/fixtures/contracts/grid-lineage.json)", () => {
  const { cases: lineage } = json("shared/fixtures/contracts/grid-lineage.json");
  test.each(lineage.map((/** @type {any} */ c) => [c.name, c]))("%s", (_, c) => {
    expect(gridBoundsProblems(c.previous, c.current).map((p) => p.path)).toEqual(c.errors);
  });
});

describe("POI merge fixture documents (shared/fixtures/contracts/poi-merge.json)", () => {
  const { scenarios } = json("shared/fixtures/contracts/poi-merge.json");
  test.each(scenarios.map((/** @type {any} */ s) => [s.name, s]))("%s: inputs and expected output agree with the contracts", (_, s) => {
    const errors = [
      ...validateContract("pois", s.generated).map((p) => `generated:${p.path}`),
      ...validateContract("pois-manual", s.manual).map((p) => `manual:${p.path}`),
    ];
    if (s.expected.valid) {
      expect(errors).toEqual([]);
      expect(validateContract("pois", s.expected.merged)).toEqual([]);
    } else if (errors.length) {
      expect(errors.some((e) => e.startsWith(s.expected.error))).toBe(true);
    } else {
      expect(s.expected.error).toMatch(/^manual:pois\[\d+\]\.(label|position)$/); // incomplete addition: a merge rule
    }
  });
});
