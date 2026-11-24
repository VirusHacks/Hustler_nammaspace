// M1.2/M1.3: POI merge (shared fixture), approach resolution and search.
import { readFileSync } from "node:fs";
import { describe, expect, test } from "vitest";
import { createNavGraph, reachableFrom } from "../src/nav/astar.js";
import { PoiMergeError, mergePois, pointInPolygon, resolvePois, roomAreas, roomAt } from "../src/nav/pois.js";
import { createSearchIndex } from "../src/nav/search.js";

const FIX = new URL("../../shared/fixtures/", import.meta.url);
const { scenarios } = JSON.parse(readFileSync(new URL("contracts/poi-merge.json", FIX), "utf8"));

describe("POI merge: shared fixture shared/fixtures/contracts/poi-merge.json", () => {
  test.each(scenarios.map((/** @type {any} */ s) => [s.name, s]))("%s", (_, s) => {
    if (s.expected.valid) {
      expect(mergePois(s.generated, s.manual)).toEqual(s.expected.merged);
    } else {
      try {
        mergePois(s.generated, s.manual);
        throw new Error("expected a merge error");
      } catch (e) {
        expect(e).toBeInstanceOf(PoiMergeError);
        expect(/** @type {PoiMergeError} */ (e).path.startsWith(s.expected.error)).toBe(true);
      }
    }
  });
  test("missing files are empty lists; a polygon on a non-room after merge is rejected", () => {
    expect(mergePois(null, null)).toEqual({ version: 1, pois: [] });
    const gen = { version: 1, pois: [{ id: "desk", label: "Desk", position: [0, 0, 0] }] };
    expect(() => mergePois(gen, { version: 1, pois: [{ id: "desk", polygon: [[0, 0], [1, 0], [1, 1]] }] })).toThrow(/merged:pois\[0\]\.polygon/);
  });
});

// 40 x 30 room (2.0 x 1.5 m) with a wall at col 20 rows 0-19, so the right half is reached around the bottom.
function room() {
  const meta = { cellSize: 0.05, originX: 0, originZ: 0, width: 60, height: 40 };
  const walk = new Uint8Array(60 * 40).fill(1);
  for (let r = 0; r < 26; r++) for (let c = 28; c < 32; c++) walk[r * 60 + c] = 0;
  for (let r = 0; r < 40; r++) for (let c = 45; c < 60; c++) if (r < 12) walk[r * 60 + c] = 0; // a closed pocket corner
  const g = createNavGraph({ meta, walkable: walk });
  return { g, reach: reachableFrom(g, 20 * 60 + 10) };
}

describe("approach positions", () => {
  const { g, reach } = room();
  test("a POI on a wall is approached from the nearest reachable cell with >= 0.30 m clearance", () => {
    const [r] = resolvePois(g, reach, [{ id: "wall-sign", label: "Sign", position: [1.5, 1.2, 0.5] }]);
    expect(r.approach).not.toBeNull();
    const i = Math.floor(/** @type {any} */ (r.approach).z / 0.05) * 60 + Math.floor(/** @type {any} */ (r.approach).x / 0.05);
    expect(g.field.clearance[i]).toBeGreaterThanOrEqual(0.3 - 1e-9);
    expect(reach[i]).toBe(1);
    expect(r.poi.position).toEqual([1.5, 1.2, 0.5]); // the label anchor never moves
  });
  test("unreachable POIs are reported, never silently claimed", () => {
    const sealed = createNavGraph({ meta: { cellSize: 0.05, originX: 0, originZ: 0, width: 30, height: 30 }, walkable: new Uint8Array(900) });
    const [r] = resolvePois(sealed, new Uint8Array(900), [{ id: "x", label: "X", position: [0.5, 0, 0.5] }]);
    expect(r.approach).toBeNull();
    expect(r.approachDistance).toBe(Infinity);
  });
  test("rooms: point in polygon, smallest containing room, areas, room links", () => {
    /** @type {import("../src/nav/pois.js").Poi[]} */
    const pois = [
      { id: "hall", label: "Hall", category: "room", position: [1, 0, 1], polygon: [[0, 0], [3, 0], [3, 2], [0, 2]] },
      { id: "queue", label: "Queue", category: "zone", position: [0.5, 0, 0.5], polygon: [[0.2, 0.2], [1, 0.2], [1, 1], [0.2, 1]] },
      { id: "desk", label: "Desk", position: [2, 0, 1], room: "Hall" },
    ];
    expect(pointInPolygon(1, 1, /** @type {any} */ (pois[0].polygon))).toBe(true);
    expect(roomAt(pois, 0.5, 0.5)?.id).toBe("queue");
    expect(roomAt(pois, 2.5, 1.5)?.id).toBe("hall");
    expect(roomAt(pois, 5, 5)).toBeNull();
    expect(roomAreas(pois).map((r) => r.id)).toEqual(["hall", "queue"]);
    const resolved = resolvePois(g, reach, pois);
    expect(resolved[2].roomRecord?.id).toBe("hall");
    expect(resolved[0].isRoom).toBe(true);
  });
});

describe("search", () => {
  /** @type {import("../src/nav/pois.js").Poi[]} */
  const pois = [
    { id: "kitchen", label: "Kitchen", category: "room", position: [0, 0, 0] },
    { id: "living-room", label: "Living room", category: "room", aliases: ["lounge"], position: [0, 0, 0] },
    { id: "armchair", label: "Armchair", category: "seating", room: "living-room", position: [0, 0, 0] },
    { id: "lamp-a", label: "Lamp", category: "lighting", room: "living-room", position: [0, 0, 0] },
    { id: "lamp-b", label: "Lamp", category: "lighting", room: "kitchen", position: [0, 0, 0] },
    { id: "kitchen-island", label: "Kitchen island", category: "furniture", room: "kitchen", position: [0, 0, 0] },
  ];
  const idx = createSearchIndex(pois);
  const ids = (/** @type {string} */ q) => idx.search(q).map((r) => r.entry.id);
  test("exact label first, case-insensitive", () => {
    expect(ids("kitchen")[0]).toBe("kitchen");
    expect(ids("KITCHEN")[0]).toBe("kitchen");
    expect(idx.search("Kitchen")[0].exact).toBe(true);
  });
  test("partial queries", () => expect(ids("arm")).toContain("armchair"));
  test("aliases", () => expect(ids("lounge")[0]).toBe("living-room"));
  test("categories", () => expect(ids("seating")).toContain("armchair"));
  test("room associations", () => expect(ids("living")).toEqual(expect.arrayContaining(["living-room", "armchair"])));
  test("misspellings", () => {
    expect(ids("kitchn")[0]).toBe("kitchen");
    expect(ids("armchiar")).toContain("armchair");
  });
  test("empty and no-result queries", () => {
    expect(idx.search("")).toEqual([]);
    expect(idx.search("   ")).toEqual([]);
    expect(idx.search("zzqxj")).toEqual([]);
  });
  test("duplicate labels are distinguished by room", () => {
    const lamps = idx.search("lamp").filter((r) => r.entry.label === "Lamp");
    expect(lamps).toHaveLength(2);
    expect(new Set(lamps.map((r) => r.entry.subtitle))).toEqual(new Set(["Lighting · Living room", "Lighting · Kitchen"]));
  });
  test("rooms are marked as rooms", () => {
    expect(idx.entries.find((e) => e.id === "kitchen")?.kind).toBe("room");
    expect(idx.entries.find((e) => e.id === "kitchen")?.subtitle).toBe("Room");
  });
});
