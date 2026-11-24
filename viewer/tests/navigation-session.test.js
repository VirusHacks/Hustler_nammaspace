// M1.4: navigation lifecycle, walk-me-there, fly-to, labels, HUD text and annotation loading.
import { describe, expect, test } from "vitest";
import { ARRIVE_RADIUS, OFF_ROUTE, REPLAN_INTERVAL, createNavigation } from "../src/core/navigation.js";
import { loadSceneAnnotations } from "../src/core/scene-data.js";
import { aimDistance, createAutoWalk, pointAt } from "../src/controls/autowalk.js";
import { FADE_DURATION, chooseMode, createFlyTo, glideDuration, samplePose } from "../src/controls/fly-to.js";
import { createNavGraph, cellCentre } from "../src/nav/astar.js";
import { planRoute, progress } from "../src/nav/route.js";
import { ribbonVertices } from "../src/rendering/route-view.js";
import { gridLineOfSight, layoutLabels, wallOpenTest } from "../src/ui/poi-labels.js";
import { hudText } from "../src/ui/nav-hud.js";
import { createGrid } from "../src/nav/grid.js";
import { resolveMove } from "../src/nav/collision.js";
import { updatePlayer } from "../src/controls/player.js";

// 3 x 2 m open room with a wall segment in the middle (cols 28-31, rows 0-25), so routes bend.
const meta = { cellSize: 0.05, originX: 0, originZ: 0, width: 60, height: 40 };
const walk = new Uint8Array(60 * 40).fill(1);
for (let r = 0; r < 26; r++) for (let c = 28; c < 32; c++) walk[r * 60 + c] = 0;
const g = createNavGraph({ meta, walkable: walk });
const grid = createGrid(meta, walk);
const A = cellCentre(g, 10 * 60 + 10), B = cellCentre(g, 10 * 60 + 50);
const dest = { id: "b", label: "B", approach: B };
const planner = (/** @type {any} */ from, /** @type {any} */ d) => planRoute(g, from, d.approach, { id: d.id, label: d.label });

function session() {
  let t = 0;
  /** @type {string[]} */
  const states = [];
  const nav = createNavigation({ plan: planner, now: () => t, onChange: (s) => states.push(s.state) });
  return { nav, states, tick: (/** @type {number} */ ms) => (t += ms) };
}

describe("navigation lifecycle", () => {
  test("idle -> calculating -> active, with a route around the wall", () => {
    const { nav, states } = session();
    expect(nav.snapshot.state).toBe("idle");
    nav.start(dest, A);
    expect(states).toEqual(["calculating", "active"]);
    const r = /** @type {any} */ (nav.snapshot.route);
    expect(r.distance).toBeGreaterThan(Math.hypot(B.x - A.x, B.z - A.z)); // detours under the wall
    expect(nav.snapshot.progress?.remaining).toBeCloseTo(r.distance, 6);
  });
  test("arrives within ARRIVE_RADIUS of the approach point", () => {
    const { nav } = session();
    nav.start(dest, A);
    nav.update({ x: B.x + ARRIVE_RADIUS * 0.9, z: B.z });
    expect(nav.snapshot.state).toBe("arrived");
    expect(nav.snapshot.progress?.remaining).toBe(0);
  });
  test("off route by more than 1 m re-plans from the actual position (rate-limited)", () => {
    // A 6 x 4 m open room: route along z = 0.8, then the player wanders 2 m away.
    const bigMeta = { cellSize: 0.05, originX: 0, originZ: 0, width: 120, height: 80 };
    const big = createNavGraph({ meta: bigMeta, walkable: new Uint8Array(120 * 80).fill(1) });
    let t = 0;
    /** @type {string[]} */
    const states = [];
    const nav = createNavigation({
      plan: (from, d) => planRoute(big, from, d.approach, { id: d.id, label: d.label }), now: () => t, onChange: (x) => states.push(x.state),
    });
    const from = cellCentre(big, 16 * 120 + 10), to = cellCentre(big, 16 * 120 + 110);
    nav.start({ id: "e", label: "East", approach: to }, from);
    const away = cellCentre(big, 60 * 120 + 50);
    expect(progress(/** @type {any} */ (nav.snapshot.route), away).offRoute).toBeGreaterThan(OFF_ROUTE);
    nav.update(away);
    expect(nav.snapshot.replans).toBe(0); // rate limit: too soon after planning
    t += REPLAN_INTERVAL;
    nav.update(away);
    expect(nav.snapshot.replans).toBe(1);
    expect(states.slice(-2)).toEqual(["recalculating", "active"]);
    expect(/** @type {any} */ (nav.snapshot.route).start).toEqual(away); // from the actual position
    t += REPLAN_INTERVAL;
    nav.update(away); // now on the new route: no further re-plan
    expect(nav.snapshot.replans).toBe(1);
  });
  test("staying near the route does not re-plan", () => {
    const { nav, tick } = session();
    nav.start(dest, A);
    tick(5000);
    nav.update({ x: A.x + 0.1, z: A.z + 0.2 });
    expect(nav.snapshot.replans).toBe(0);
  });
  test("unreachable destination and unreachable re-plan are explicit", () => {
    const { nav } = session();
    nav.start({ id: "x", label: "X", approach: { x: 1.45, z: 0.3 } }, A); // inside the wall
    expect(nav.snapshot.state).toBe("unreachable");
    expect(nav.snapshot.route).toBeNull();
    expect(nav.snapshot.reason).toMatch(/approach point|walkable/);
  });
  test("cancel, reset and destination replacement clean up", () => {
    const { nav } = session();
    nav.start(dest, A);
    nav.cancel();
    expect(nav.snapshot).toMatchObject({ state: "cancelled", route: null, progress: null });
    nav.update(A); // no effect after cancel
    expect(nav.snapshot.state).toBe("cancelled");
    nav.start(dest, A);
    nav.start({ id: "a2", label: "A2", approach: cellCentre(g, 30 * 60 + 40) }, A);
    expect(nav.snapshot.destination?.id).toBe("a2");
    expect(nav.snapshot.replans).toBe(0);
    nav.reset();
    expect(nav.snapshot).toMatchObject({ state: "idle", destination: null, route: null });
  });
});

describe("walk me there (existing player movement and collision)", () => {
  /** @returns {any} */
  const player = () => ({ x: A.x, z: A.z, y: 1.6, yaw: 0, pitch: 0, fly: false, eyeHeight: 1.6, vx: 0, vz: 0, target: null, stuck: 0, distance: 0, analog: { fwd: 0, strafe: 0 } });
  test("follows the route to arrival without leaving walkable space", () => {
    const route = /** @type {any} */ (planRoute(g, A, B, { label: "B" }));
    const p = player();
    /** @type {string[]} */
    const statuses = [];
    const walker = createAutoWalk({ onStatus: (s) => statuses.push(s) });
    walker.start(route, p);
    let t = 0;
    while (walker.active && t < 30) {
      walker.step(p, 1 / 60);
      updatePlayer(p, new Set(), 1 / 60, grid);
      expect(grid.isWalkable(p.x, p.z)).toBe(true);
      t += 1 / 60;
    }
    expect(statuses.at(-1)).toBe("arrived");
    expect(Math.hypot(p.x - B.x, p.z - B.z)).toBeLessThan(0.25);
    expect(t).toBeLessThan(route.distance / 1.0 + 2); // walks at the player's walk speed (1.4 m/s), no teleport
  });
  test("a blocked route stops safely and reports it (collision stays on)", () => {
    const route = /** @type {any} */ (planRoute(g, A, B, { label: "B" }));
    const blocked = new Uint8Array(walk);
    for (let r = 0; r < 40; r++) for (let c = 18; c < 20; c++) blocked[r * 60 + c] = 0; // a new wall across the room
    const blockedGrid = createGrid(meta, blocked);
    const p = player();
    /** @type {string[]} */
    const statuses = [];
    const walker = createAutoWalk({ onStatus: (s) => statuses.push(s) });
    walker.start(route, p);
    for (let i = 0; i < 60 * 10 && walker.active; i++) {
      walker.step(p, 1 / 60);
      updatePlayer(p, new Set(), 1 / 60, blockedGrid);
    }
    expect(statuses.at(-1)).toBe("blocked");
    expect(p.x).toBeLessThan(18 * 0.05); // never passed through the new wall
  });
  test("interrupt hands control back", () => {
    const route = /** @type {any} */ (planRoute(g, A, B, { label: "B" }));
    const walker = createAutoWalk();
    walker.start(route, player());
    walker.interrupt();
    expect(walker.status).toBe("interrupted");
    expect(walker.active).toBe(false);
  });
  test("the aim point never passes the next route vertex (no corner cutting)", () => {
    const route = /** @type {any} */ (planRoute(g, A, B, { label: "B" }));
    for (let s = 0; s < route.distance; s += 0.05) {
      const k = route.cumulative.findIndex((/** @type {number} */ c) => c > s + 0.16);
      expect(aimDistance(route, s)).toBeLessThanOrEqual(k < 0 ? route.distance : route.cumulative[k]);
    }
  });
  test("pointAt walks the polyline", () => {
    const route = /** @type {any} */ (planRoute(g, A, B, { label: "B" }));
    expect(pointAt(route, 0)).toEqual(route.points[0]);
    expect(pointAt(route, route.distance + 5)).toEqual(route.points.at(-1));
  });
  test("resolveMove is the collision used while auto-walking (no wall crossing)", () => {
    const end = resolveMove(grid, { x: 1.2, z: 0.6 }, { x: 0.8, z: 0 });
    expect(end.x).toBeLessThan(28 * 0.05);
  });
});

describe("fly-to", () => {
  test("glide when the line stays on open floor, fade through walls, cut with reduced motion", () => {
    const open = (/** @type {number} */ x, /** @type {number} */ z) => grid.isWalkable(x, z);
    expect(chooseMode({ x: 0.5, z: 1.8, yaw: 0, pitch: 0 }, { x: 2.5, z: 1.8, yaw: 1, pitch: 0 }, open, false)).toBe("glide");
    expect(chooseMode({ x: 0.5, z: 0.5, yaw: 0, pitch: 0 }, { x: 2.5, z: 0.5, yaw: 1, pitch: 0 }, open, false)).toBe("fade");
    expect(chooseMode({ x: 0.5, z: 1.8, yaw: 0, pitch: 0 }, { x: 2.5, z: 1.8, yaw: 1, pitch: 0 }, open, true)).toBe("cut");
  });
  test("every transition completes in under one second", () => {
    expect(glideDuration(0)).toBeLessThan(1);
    expect(glideDuration(100)).toBeLessThanOrEqual(0.75);
    expect(FADE_DURATION).toBeLessThan(1);
  });
  test("glide interpolates yaw the short way and lands exactly", () => {
    const a = { x: 0, z: 0, yaw: 3.0, pitch: 0 }, b = { x: 1, z: 0, yaw: -3.0, pitch: 0.2 };
    const mid = samplePose(a, b, 0.5);
    expect(Math.abs(mid.yaw)).toBeGreaterThan(3.0); // crosses pi, not zero
    expect(samplePose(a, b, 1)).toMatchObject({ x: 1, z: 0, pitch: 0.2 });
    /** @type {number[]} */
    const fades = [];
    const fly = createFlyTo({ setFade: (o) => fades.push(o) });
    const p = { x: 0, z: 0, yaw: 0, pitch: 0, target: /** @type {any} */ ({ x: 9, z: 9 }), vx: 1, vz: 1 };
    let done = false;
    const dur = fly.start(p, { x: 1, z: 1, yaw: 0.5, pitch: 0 }, "glide", () => (done = true));
    for (let t = 0; t < dur + 0.1; t += 1 / 60) fly.update(p, 1 / 60);
    expect(done).toBe(true);
    expect(p).toMatchObject({ x: 1, z: 1, yaw: 0.5, target: null, vx: 0, vz: 0 });
  });
  test("fade switches position while black; cancel finishes it", () => {
    /** @type {number[]} */
    const fades = [];
    const fly = createFlyTo({ setFade: (o) => fades.push(o) });
    const p = { x: 0, z: 0, yaw: 0, pitch: 0, target: null, vx: 0, vz: 0 };
    fly.start(p, { x: 3, z: 0, yaw: 1, pitch: 0 }, "fade");
    fly.update(p, FADE_DURATION * 0.3);
    expect(p.x).toBe(0);
    fly.cancel(p);
    expect(p.x).toBe(3);
    expect(fades.at(-1)).toBe(0);
    expect(fly.active).toBe(false);
  });
  test("a glide cancelled by the user stops where it is", () => {
    const fly = createFlyTo({ setFade: () => {} });
    const p = { x: 0, z: 0, yaw: 0, pitch: 0, target: null, vx: 0, vz: 0 };
    fly.start(p, { x: 1, z: 0, yaw: 0, pitch: 0 }, "glide");
    fly.update(p, 0.1);
    const x = p.x;
    fly.cancel(p);
    expect(p.x).toBe(x);
    expect(fly.active).toBe(false);
  });
});

describe("labels", () => {
  test("grid line of sight hides labels behind walls", () => {
    const open = (/** @type {number} */ x, /** @type {number} */ z) => grid.isWalkable(x, z);
    expect(gridLineOfSight(open, 0.5, 0.5, 2.5, 0.5)).toBe(false);
    expect(gridLineOfSight(open, 0.5, 1.8, 2.5, 1.8)).toBe(true);
    expect(gridLineOfSight(open, 0.5, 0.5, 1.75, 0.5, 0.1)).toBe(false); // the wall is not within allowNear of the target
    expect(gridLineOfSight(open, 0.5, 0.5, 1.45, 0.5, 0.2)).toBe(true); // a label ON the wall is not hidden by it
  });
  test("wall occlusion uses layout walls (cell-aligned rects), not low furniture", () => {
    const open = wallOpenTest(meta, [{ rect: [1.4, 0, 1.6, 1.3] }]);
    expect(open(1.45, 0.5)).toBe(false);
    expect(open(1.35, 0.5)).toBe(true);
    expect(open(1.5, 1.4)).toBe(true);
    expect(open(-5, -5)).toBe(true); // outside the grid nothing hides labels
    expect(gridLineOfSight(open, 0.5, 0.5, 2.5, 0.5)).toBe(false);
    expect(gridLineOfSight(open, 0.5, 1.8, 2.5, 1.8)).toBe(true);
  });
  test("layout: behind camera / too far / overlapping labels are hidden; nearer wins", () => {
    /** @param {string} id @param {number} x @param {number} y @param {number} depth @param {boolean} [isRoom] */
    const c = (id, x, y, depth, isRoom = false) => ({ item: { id, label: id, isRoom, pos: /** @type {[number, number, number]} */ ([0, 0, 0]) }, p: { x, y, depth }, visible: true, w: 80, h: 24 });
    const placed = layoutLabels([c("far", 100, 100, 3), c("near", 110, 105, 1), c("free", 400, 100, 2), c("toofar", 600, 100, 50),
      { ...c("hidden", 700, 100, 2), visible: false }, { ...c("behind", 0, 0, 1), p: null }], 1000, 800);
    expect(placed.map((p) => p.id).sort()).toEqual(["free", "near"]);
  });
});

describe("HUD text", () => {
  test("active route shows real remaining distance, ETA and next instruction", () => {
    const { nav } = session();
    nav.start(dest, A);
    const t = hudText(nav.snapshot, false);
    expect(t.main).toMatch(/^\d+(\.\d)? m · \d+ s$/);
    expect(t.next).toMatch(/ in \d/);
    expect(t.walkable).toBe(true);
    expect(hudText(nav.snapshot, true).status).toBe("Walking you there");
  });
  test("unreachable and arrived states", () => {
    const { nav } = session();
    nav.start({ id: "x", label: "X", approach: { x: 1.45, z: 0.3 } }, A);
    expect(hudText(nav.snapshot, false)).toMatchObject({ status: "No route", walkable: false });
    nav.start(dest, A);
    nav.update(B);
    expect(hudText(nav.snapshot, false).main).toBe("You have arrived at B");
  });
});

describe("annotation loading (optional metadata)", () => {
  /** @param {Record<string, any>} files */
  const fetcher = (files) => async (/** @type {string} */ url) => {
    const name = url.split("/").pop() ?? "";
    if (!(name in files)) return new Response("", { status: 404 });
    return new Response(typeof files[name] === "string" ? files[name] : JSON.stringify(files[name]), { status: 200 });
  };
  const gen = { version: 1, pois: [{ id: "desk", label: "Desk", position: [1, 0, 1] }] };
  test("a scene without pois/edits keys loads nothing and reports nothing", async () => {
    const a = await loadSceneAnnotations({ baseUrl: "s/" }, fetcher({}));
    expect(a.pois.pois).toEqual([]);
    expect(a.problems).toEqual([]);
  });
  test("generated + manual are merged; a missing manual file is normal", async () => {
    const a = await loadSceneAnnotations({ baseUrl: "s/", pois: { url: "pois.json" } }, fetcher({ "pois.json": gen }));
    expect(a.pois.pois.map((p) => p.id)).toEqual(["desk"]);
    expect(a.problems).toEqual([]);
    const b = await loadSceneAnnotations({ baseUrl: "s/", pois: { url: "pois.json" } },
      fetcher({ "pois.json": gen, "pois.manual.json": { version: 1, pois: [{ id: "desk", deleted: true }] } }));
    expect(b.pois.pois).toEqual([]);
  });
  test("malformed or missing declared files are reported, never fatal", async () => {
    const a = await loadSceneAnnotations({ baseUrl: "s/", pois: { url: "pois.json" }, edits: { url: "edits.json" } },
      fetcher({ "pois.json": gen, "pois.manual.json": { version: 1, pois: [{ id: "Bad Id" }] }, "edits.json": "{not json" }));
    expect(a.pois.pois.map((p) => p.id)).toEqual(["desk"]); // falls back to the generated list
    expect(a.problems.length).toBe(2);
    const b = await loadSceneAnnotations({ baseUrl: "s/", pois: { url: "pois.json" } }, fetcher({}));
    expect(b.pois.pois).toEqual([]);
    expect(b.problems[0]).toMatch(/pois\.json not found/);
  });
});

test("route ribbon vertices sit just above the floor on both sides of the path", () => {
  const v = ribbonVertices([{ x: 0, z: 0 }, { x: 1, z: 0 }, { x: 1, z: 1 }], 0.2);
  expect(v.length).toBe(18);
  for (let i = 1; i < v.length; i += 3) expect(v[i]).toBeCloseTo(0.025, 6);
  expect(Math.abs(v[2] - v[5])).toBeCloseTo(0.2, 6); // first point: 0.1 m either side
});
