// M1 spatial features for one loaded scene: POIs and rooms, labels, search, place cards, fly-to, routes,
// walk-me-there and the minimap overlay. Wires the pure nav/* engine to the existing player, camera, grid and
// render loop. Created once per scene load; dispose() clears every listener, overlay and GPU resource.
import * as THREE from "three";
import { circleWalkable } from "../nav/collision.js";
import { cellAt, cellCentre, createNavGraph, nearestCell, reachableFrom } from "../nav/astar.js";
import { createClearanceField } from "../nav/clearance.js";
import { isRoom, resolvePois, roomAreas, roomAt } from "../nav/pois.js";
import { planRoute } from "../nav/route.js";
import { createSearchIndex } from "../nav/search.js";
import { createAutoWalk } from "../controls/autowalk.js";
import { chooseMode, createFlyTo } from "../controls/fly-to.js";
import { createRouteView, floorFollowPoints } from "../rendering/route-view.js";
import { createRoomView } from "../rendering/room-view.js";
import { createInfoCard } from "../ui/info-card.js";
import { createNavHud } from "../ui/nav-hud.js";
import { createPoiLabels, gridLineOfSight, wallOpenTest } from "../ui/poi-labels.js";
import { createSearchBar } from "../ui/search-bar.js";
import { createNavigation } from "./navigation.js";

/** @typedef {import("../nav/pois.js").Poi} Poi */
/** @typedef {import("../nav/pois.js").ResolvedPoi} ResolvedPoi */
/** @typedef {import("./navigation.js").NavSnapshot} NavSnapshot */
/**
 * @typedef {object} PlayerState
 * @property {number} x @property {number} z @property {number} y @property {number} yaw @property {number} pitch
 * @property {number} eyeHeight @property {{x: number, z: number} | null} target @property {number} vx @property {number} vz
 * @property {{ fwd: number, strafe: number }} analog
 */
/**
 * @typedef {object} SpatialContext
 * @property {THREE.Scene} scene
 * @property {THREE.PerspectiveCamera} camera
 * @property {PlayerState} player
 * @property {any} grid existing walkability grid (nav/grid.js)
 * @property {{ grid: any, eyeHeight: number, nav?: any }} cfg
 * @property {{ toast: (msg: string, ms?: number) => void }} hud
 * @property {{ setOverlay: (o: any) => void } | null} minimap
 * @property {() => void} invalidate force the next frames to render
 * @property {Poi[]} pois merged POIs and rooms
 * @property {string[]} problems annotation problems to report
 * @property {boolean} debug
 * @property {{ rect: [number, number, number, number] }[] | null} [walls] layout.json walls (label occlusion)
 * @property {{ note: string, link: (poiId: string) => string | null } | null} [arHandoff] M5-A web -> AR deep links
 */

const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const $ = (/** @type {string} */ id) => /** @type {HTMLElement} */ (document.getElementById(id));

/** @param {SpatialContext} ctx */
export function createSpatial(ctx) {
  const { scene, camera, player, grid, cfg, hud, minimap, invalidate } = ctx;
  const metrics = { searchMs: /** @type {number[]} */ ([]), flyMs: /** @type {{ mode: string, planned: number, measured: number }[]} */ ([]), planMs: /** @type {number[]} */ ([]) };

  // --- navigation graph (cached for this grid; grid.png is authoritative in M1, edits apply on rebuild) ---------
  const walkable = /** @type {Uint8Array} */ (grid.walkable);
  const field = createClearanceField(cfg.grid, walkable);
  // M7: height field and stair areas (attached to the grid by main.js when scene.json has `height`)
  const graph = createNavGraph({ meta: cfg.grid, walkable, field, heightValues: grid.heightValues ?? null,
    heightMeta: grid.heightMeta ?? null, stairs: grid.stairs ?? null, params: cfg.nav ?? {} });
  const floorAt = (/** @type {number} */ x, /** @type {number} */ z) => (grid.floorAt ? grid.floorAt(x, z) : 0);
  const startCell = nearestCell(graph, player.x, player.z, (i) => graph.safeMask[i] === 1, 2);
  const reach = startCell >= 0 ? reachableFrom(graph, startCell) : new Uint8Array(walkable.length);
  // Label occlusion: tall walls from layout.json when available (furniture is below eye level), else the grid.
  const labelOpen = ctx.walls?.length ? wallOpenTest(cfg.grid, ctx.walls) : (/** @type {number} */ x, /** @type {number} */ z) => grid.isWalkable(x, z);

  /** @type {Poi[]} */ let pois = [];
  /** @type {Map<string, ResolvedPoi>} */ let resolved = new Map();
  let rooms = roomAreas([]);
  let searchIndex = createSearchIndex([]);
  let roomView = createRoomView([]);
  scene.add(roomView.group);

  const routeView = createRouteView();
  scene.add(routeView.group);
  let version = 0; // bumps when overlays change: part of the render-gate key

  const labels = createPoiLabels($("poi-labels"), { onSelect: (id) => select(id, false) });
  const card = createInfoCard($("info-card"), { onGo: (id) => go(id), onClose: () => select(null, false) });
  const fade = $("fade");
  const flyTo = createFlyTo({ setFade: (o) => { fade.style.opacity = String(o); fade.style.pointerEvents = o > 0 ? "auto" : "none"; } });
  let walkRetries = 0;
  const autowalk = createAutoWalk({
    onStatus: (s) => {
      if (s === "arrived") nav.update(player);
      if (s === "interrupted") hud.toast("Walking stopped: you have control");
      if (s === "blocked") {
        if (walkRetries < 2 && nav.snapshot.destination) {
          walkRetries++;
          nav.replan(player);
          const r = nav.snapshot.route;
          if (nav.snapshot.state === "active" && r) autowalk.start(r, player);
        } else hud.toast("Walking stopped: the way is blocked");
      }
      hudRefresh(true);
    },
  });
  const navHud = createNavHud($("nav-hud"), {
    onWalk: () => { const r = nav.snapshot.route; if (r) { walkRetries = 0; autowalk.start(r, player); hudRefresh(true); } },
    onStopWalk: () => { autowalk.stop(); hudRefresh(true); },
    onEnd: () => endRoute(),
  });
  const nav = createNavigation({
    plan: (from, dest) => {
      const t0 = performance.now();
      const r = planRoute(graph, from, dest.approach, { id: dest.id, label: dest.label, rooms });
      metrics.planMs.push(performance.now() - t0);
      return r;
    },
    onChange: (s) => onNav(s),
  });
  const searchBar = createSearchBar($("search"), {
    search: (q) => searchIndex.search(q),
    onPick: (id) => select(id, true),
    onTiming: (ms) => metrics.searchMs.push(ms),
  });

  /** @type {string | null} */ let selected = null;

  // --- data -------------------------------------------------------------------------------------------------
  /** Replace the POI set (scene load, editor edits). @param {Poi[]} next */
  function setPois(next) {
    pois = next;
    resolved = new Map(resolvePois(graph, reach, pois).map((r) => [r.poi.id, r]));
    rooms = roomAreas(pois);
    searchIndex = createSearchIndex(pois);
    scene.remove(roomView.group);
    const outlines = roomView.outlines;
    roomView.dispose();
    roomView = createRoomView(rooms);
    roomView.setOutlines(outlines);
    scene.add(roomView.group);
    labels.setItems(pois.map((p) => ({ id: p.id, label: p.label, isRoom: isRoom(p), pos: /** @type {[number, number, number]} */ (p.position) })));
    if (selected && !resolved.has(selected)) select(null, false);
    version++;
    invalidate();
  }

  /** @param {string} id */
  function cardData(id) {
    const r = /** @type {ResolvedPoi} */ (resolved.get(id));
    const p = r.poi;
    const room = r.roomRecord?.label ?? (p.room && !r.roomRecord ? p.room : "");
    const kind = r.isRoom ? (p.category === "zone" ? "Zone" : "Room") : p.category ? p.category.charAt(0).toUpperCase() + p.category.slice(1) : "";
    return {
      id, title: p.label, subtitle: [kind, room].filter(Boolean).join(" · "), aliases: p.aliases ?? [],
      reachable: !!r.approach,
      note: r.approach ? (r.approachDistance > 0.25 ? `Route ends ${r.approachDistance.toFixed(1)} m away, on open floor` : "") : "Not reachable on foot from the walkable area",
      ar: arFor(id),
    };
  }

  /** M5-A: "Navigate in AR" deep link on iPhones for versioned scenes (ar-handoff.js); undefined = no button. @param {string} id */
  function arFor(id) {
    const href = ctx.arHandoff?.link(id);
    return href && ctx.arHandoff ? { href, note: ctx.arHandoff.note } : undefined;
  }

  /** Best viewpoint for a POI: its view pose if standable and reachable, else its approach point facing it. @param {ResolvedPoi} r */
  function viewPose(r) {
    const p = r.poi;
    if (p.view) {
      const [vx, , vz] = p.view.position;
      const near = nearestCell(graph, vx, vz, (i) => graph.safeMask[i] === 1, 0.5);
      if (circleWalkable(grid, vx, vz, 0.25) && near >= 0 && reach[near] === 1) {
        const e = new THREE.Euler().setFromQuaternion(new THREE.Quaternion(...p.view.quaternion), "YXZ");
        return { x: vx, z: vz, yaw: e.y, pitch: Math.max(-0.6, Math.min(0.6, e.x)) };
      }
    }
    const a = r.approach ?? { x: player.x, z: player.z };
    const [px, py, pz] = p.position;
    const d = Math.hypot(px - a.x, pz - a.z);
    const yaw = d > 0.05 ? Math.atan2(-(px - a.x), -(pz - a.z)) : player.yaw;
    const pitch = r.isRoom ? 0 : Math.max(-0.6, Math.min(0.5, Math.atan2(py - (floorAt(a.x, a.z) + player.eyeHeight), Math.max(d, 0.5))));
    return { x: a.x, z: a.z, yaw, pitch };
  }

  // --- selection, fly-to, navigation ------------------------------------------------------------------------
  /** @param {string | null} id @param {boolean} fly */
  function select(id, fly) {
    selected = id && resolved.has(id) ? id : null;
    labels.select(selected);
    const r = selected ? resolved.get(selected) : null;
    roomView.select(r?.isRoom ? selected : null);
    if (r) card.show(cardData(r.poi.id)); else card.hide();
    if (fly && r) {
      autowalk.stop();
      const to = viewPose(r);
      const mode = chooseMode(player, to, (x, z) => grid.isWalkable(x, z), reducedMotion());
      const t0 = performance.now();
      const planned = flyTo.start(player, to, mode, () => metrics.flyMs.push({ mode, planned, measured: performance.now() - t0 }));
    }
    overlayRefresh();
    version++;
    invalidate();
  }

  /** @param {string} id */
  function go(id) {
    const r = resolved.get(id);
    if (!r) return;
    if (!r.approach) { hud.toast(`${r.poi.label} is not reachable on foot`); return; }
    flyTo.finish(player);
    autowalk.stop();
    walkRetries = 0;
    nav.start({ id, label: r.poi.label, approach: r.approach }, player);
    card.hide();
  }

  function endRoute() {
    autowalk.stop();
    nav.cancel();
    nav.reset();
  }

  /** @param {NavSnapshot} s */
  function onNav(s) {
    if (s.route && (s.state === "active" || s.state === "arrived")) routeView.show(grid.heightValues ? floorFollowPoints(s.route.points, floorAt) : s.route.points);
    else if (s.state !== "recalculating" && s.state !== "calculating") routeView.clear();
    if (s.state === "active" && autowalk.active && s.route) autowalk.retarget(s.route, player);
    if (s.state === "arrived") { autowalk.stop(); hud.toast(`Arrived at ${s.destination?.label ?? "destination"}`); }
    if (s.state === "unreachable") { autowalk.stop(); hud.toast(s.reason ?? "No route", 4000); }
    overlayRefresh();
    hudRefresh(true);
    version++;
    invalidate();
  }

  function overlayRefresh() {
    const s = nav.snapshot;
    const r = selected ? resolved.get(selected) : null;
    const dest = s.destination?.approach ?? r?.approach ?? null;
    minimap?.setOverlay({ route: s.route ? s.route.points : null, dest });
  }

  let lastHud = 0;
  /** @param {boolean} [force] */
  function hudRefresh(force = false) {
    const now = performance.now();
    if (!force && now - lastHud < 200) return;
    lastHud = now;
    navHud.update(nav.snapshot, autowalk.active);
  }

  // --- per-frame hooks (called from main.js) ----------------------------------------------------------------
  const v3 = new THREE.Vector3();
  const fwd = new THREE.Vector3();
  return {
    graph, field, reach, metrics, nav, autowalk, flyTo, searchBar,
    get pois() { return pois; },
    get resolved() { return resolved; },
    get selected() { return selected; },
    setPois,
    select,
    go,
    endRoute,
    /** The user moved or looked: hand control back (walk-me-there and glides stop). */
    interrupt() {
      if (autowalk.active) autowalk.interrupt();
      if (flyTo.active) flyTo.cancel(player);
    },
    /** @param {number} dt @param {boolean} userMoving keys or joystick held */
    beforePlayerUpdate(dt, userMoving) {
      if (userMoving) this.interrupt();
      if (flyTo.active) flyTo.update(player, dt);
      else if (autowalk.active) autowalk.step(player, dt);
    },
    afterPlayerUpdate() {
      if (nav.snapshot.state === "active") nav.update(player);
      hudRefresh();
    },
    /** True while a transition owns the player (skip normal movement). */
    get busy() { return flyTo.active; },
    renderKey: () => `${version}:${flyTo.active}:${autowalk.active}`,
    /** Re-place labels after a render. */
    afterRender() {
      const w = innerWidth, h = innerHeight;
      camera.getWorldDirection(fwd);
      labels.update(
        (pos) => {
          v3.set(pos[0], pos[1], pos[2]);
          const depth = v3.clone().sub(camera.position).dot(fwd);
          if (depth <= 0) return null;
          v3.project(camera);
          return { x: (v3.x * 0.5 + 0.5) * w, y: (-v3.y * 0.5 + 0.5) * h, depth };
        },
        (item) => gridLineOfSight(labelOpen, camera.position.x, camera.position.z, item.pos[0], item.pos[2], item.isRoom ? 2.5 : 0.9),
        w, h);
    },
    /** In Rooms mode a floor click selects the room under it. @param {number} x @param {number} z */
    roomClick(x, z) {
      const r = roomAt(pois, x, z);
      if (r) select(r.id, false);
      return !!r;
    },
    get roomsOn() { return roomView.outlines; },
    /** @param {boolean} on */
    setRooms(on) { roomView.setOutlines(on); version++; invalidate(); },
    /** @param {boolean} on */
    setLabels(on) { labels.setVisible(on); },
    get labelsOn() { return labels.visible; },
    /** Escape: close the card, then end the route. Returns true if it did something. */
    escape() {
      if (card.open) { select(null, false); return true; }
      if (nav.snapshot.state !== "idle") { endRoute(); return true; }
      return false;
    },
    /** @param {number} x @param {number} z  (debug/tests) */
    cellCentreAt: (x, z) => cellCentre(graph, cellAt(graph, x, z)),
    dispose() {
      endRoute();
      card.hide();
      labels.setItems([]);
      scene.remove(routeView.group, roomView.group);
      routeView.dispose();
      roomView.dispose();
      minimap?.setOverlay({ route: null, dest: null });
    },
  };
}
