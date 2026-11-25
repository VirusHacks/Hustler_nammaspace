import * as THREE from "three";
import { SparkRenderer, SplatMesh } from "@sparkjsdev/spark";
import { findNearestWalkable } from "../nav/collision.js";
import { attachHeights, loadGrid, loadHeightValues } from "../nav/grid.js";
import { rectMask } from "../nav/height.js";
import { createDebugOverlay, createHud } from "../ui/hud.js";
import { createLayoutView, describeObject, loadLayout } from "../rendering/layout-view.js";
import { applyMouseLook, createKeyState, hasMovementKey, isEditableTarget } from "../controls/input.js";
import { createCompare } from "../ui/compare.js";
import { createMinimap } from "../ui/minimap.js";
import { createPlanView } from "../ui/plan-view.js";
import { floorPointFromRay, headBob, isClick, scrollTarget } from "../controls/motion.js";
import { createPlayer, resetPlayer, toggleFly, updatePlayer } from "../controls/player.js";
import { ACTIONS, COMPARE, keyLabel } from "../controls/keys.js";
import { SceneLoadError, chooseSplatUrl, loadSceneIndex, openScene, sceneLinks } from "./scene-config.js";
import { describeScene, renderBuildInfo, sceneMenu } from "../ui/build-info.js";
import { createArHandoff } from "../ui/ar-handoff.js";
import { decodeSpot, encodeSpot } from "../ui/spot.js";
import { createToolbar } from "../ui/toolbar.js";
import { createRenderGate, naturalFov } from "../rendering/render-loop.js";
import { createResolutionController } from "../rendering/resolution.js";
import { loadTour } from "../ui/tour.js";
import { inJoystickZone, joystickVector } from "../controls/touch.js";
import { loadSceneAnnotations } from "./scene-data.js";
import { createSpatial } from "./spatial.js";

const DRAG_SENS = 0.003; // rad/px, grab-the-world direction
const LOCK_SENS = 0.002; // rad/px, game mode (pointer lock)
const TOUCH_SENS = 0.005; // rad/px, finger drag (grab direction)
const JOY_RADIUS = 60; // px

const params = new URLSearchParams(location.search); // ?scene=<name>[&v=<N>] picks a scene; no param = scenes/index.json "default"
const debug = params.has("debug");
const touchUi = matchMedia("(pointer: coarse)").matches; // phones and tablets
const hud = createHud({ touch: touchUi });

const renderer = new THREE.WebGLRenderer({ antialias: false });
renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
renderer.setSize(innerWidth, innerHeight);
document.getElementById("app").appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0e0f12);
scene.add(new SparkRenderer({ renderer }));
const camera = new THREE.PerspectiveCamera(naturalFov(innerWidth / innerHeight), innerWidth / innerHeight, 0.05, 200);
camera.rotation.order = "YXZ";
if (debug) window.namma = { camera, scene, renderer };

let forceFrames = 2; // > 0 forces renders even when the view is still (resize, mode changes)
const invalidate = () => (forceFrames = 2);

addEventListener("resize", () => {
  camera.aspect = innerWidth / innerHeight;
  camera.fov = naturalFov(camera.aspect);
  invalidate();
  camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight);
});

// Floor ring that marks where a click or scroll is taking you.
function createTargetRing() {
  const material = new THREE.MeshBasicMaterial({ color: 0x4f9cf9, transparent: true, opacity: 0.9, depthTest: false });
  const ring = new THREE.Mesh(new THREE.RingGeometry(0.16, 0.22, 48), material);
  ring.rotation.x = -Math.PI / 2;
  ring.renderOrder = 10;
  ring.visible = false;
  return ring;
}

async function start() {
  hud.setStage("Loading the scene list…");
  // M5-A: ?scene= and ?v= resolve through scenes/index.json (versioned packages are checked against it).
  const { cfg, index, resolved, entry, build, verified } = await openScene({ scene: params.get("scene") || null, v: params.get("v") });
  const sceneName = resolved.name;
  const splatUrl = chooseSplatUrl(cfg, touchUi); // lighter splat on phones
  const splatName = splatUrl === cfg.baseUrl + cfg.splat.url ? "3D splat" : "mobile 3D splat";
  hud.setStage(`Loading ${entry?.title ?? sceneName}${resolved.versioned ? ` v${resolved.version}` : ""}: ${splatName}…`);
  const splat = new SplatMesh({
    url: splatUrl,
    onProgress: (e) => e.lengthComputable && hud.setProgress(e.loaded / e.total, `${(e.loaded / 1e6).toFixed(1)} of ${(e.total / 1e6).toFixed(1)} MB`),
  });
  // Our matrix already maps the COLMAP frame to Y-up metres: no OpenCV flip here.
  splat.matrixAutoUpdate = false;
  splat.matrix.fromArray(cfg.splat.matrix);
  scene.add(splat);
  const [grid, tour, layout, annotations] = await Promise.all([
    cfg.grid ? loadGrid(cfg.grid, cfg.baseUrl) : null,
    cfg.tour ? loadTour(cfg.tour, cfg.baseUrl).catch(() => null) : null, // tour and layout are optional polish
    cfg.layout ? loadLayout(cfg.layout, cfg.baseUrl).catch(() => null) : null,
    loadSceneAnnotations(cfg), // M1: optional POIs, rooms and edits; problems are reported, never fatal
    splat.initialized.catch((/** @type {Error} */ e) => {
      throw new SceneLoadError("splat-failed", `The ${splatName} could not be loaded (${e?.message ?? e})`, {
        retry: true, hint: "Check the connection, or try another version from the scene list.",
      });
    }),
  ]);
  const info = describeScene({ resolved, entry, build, index });
  renderBuildInfo(document.getElementById("build-info"), info, index ? sceneMenu(index, resolved) : null);
  document.title = `${info.title} · Namma Space`;
  const arHandoff = createArHandoff({ touch: touchUi, ua: navigator.userAgent, touchPoints: navigator.maxTouchPoints, resolved, cfg });

  // M7: 2.5D floor (height.png) and stair areas (edits.json) for floor-following, the step rule and A*
  if (grid && cfg.height) {
    const values = await loadHeightValues(cfg.grid, cfg.height, cfg.baseUrl);
    const stairs = rectMask(cfg.grid, (annotations.edits?.stairs ?? []).map((/** @type {any} */ s) => s.rect));
    attachHeights(grid, values, cfg.height, stairs, cfg.nav ?? {});
  }
  const player = createPlayer(cfg, grid);
  // A shared "#@x,z,yaw,pitch" link drops you right there (on load, or when pasted into an open tab).
  function goToSpot(hash) {
    const spot = decodeSpot(hash);
    if (!spot) return;
    const p = grid ? findNearestWalkable(grid, spot.x, spot.z, 0.25, 3) : spot;
    if (p) Object.assign(player, { x: p.x, z: p.z, yaw: spot.yaw, pitch: spot.pitch, target: null, vx: 0, vz: 0 });
  }
  goToSpot(location.hash);
  addEventListener("hashchange", () => goToSpot(location.hash)); // replaceState below never fires this
  let touring = null; // { t } while the guided tour plays; any movement input hands control back
  let bob = true;
  const keys = createKeyState(window, document);
  const minimapCanvas = document.getElementById("minimap");
  const minimap = grid ? createMinimap(minimapCanvas, grid.image, cfg.grid, layout?.objects ?? []) : null;
  if (!minimap) minimapCanvas.classList.add("hidden");
  const layoutView = layout ? createLayoutView(layout) : null;
  if (layoutView) scene.add(layoutView.group);
  const loadMs = performance.now(); // navigation start -> scene ready (splat, grid, annotations loaded)
  const debugTick = debug ? createDebugOverlay(`${splat.numSplats.toLocaleString()} gaussians · load ${(loadMs / 1000).toFixed(1)} s`) : null;
  const ring = createTargetRing();
  scene.add(ring);
  // M1: POIs, rooms, search, routes and walk-me-there (needs the walkability grid).
  const spatial = grid
    ? createSpatial({ scene, camera, player, grid, cfg, hud, minimap, invalidate, pois: annotations.pois.pois, problems: annotations.problems, debug, walls: layout?.walls ?? null, arHandoff })
    : null;
  spatial?.setPois(annotations.pois.pois);
  if (annotations.problems.length) {
    console.warn("Scene annotations:", annotations.problems);
    // #info, not the toast: the help hint toast must not hide this message.
    hud.showInfo(`Some place data could not be loaded (${annotations.problems.length} problem${annotations.problems.length > 1 ? "s" : ""}); walking still works`, 10000);
  }
  /** @type {null | { consumeClick: (x: number, z: number) => boolean, active: boolean }} */
  let editor = null;

  const canvas = renderer.domElement;
  const raycaster = new THREE.Raycaster();
  const locked = () => document.pointerLockElement === canvas;
  canvas.style.cursor = "grab";

  function walkToScreenPoint(cx, cy) {
    raycaster.setFromCamera(new THREE.Vector2((cx / innerWidth) * 2 - 1, -(cy / innerHeight) * 2 + 1), camera);
    const picked = layoutView?.pick(raycaster); // in Outline mode a click inspects an object instead of walking
    if (picked) {
      hud.showInfo(describeObject(picked));
      return;
    }
    const hit = floorPointFromRay(raycaster.ray.origin, raycaster.ray.direction);
    if (hit && editor?.consumeClick(hit.x, hit.z)) return; // ?edit: an active tool takes the click
    if (hit && spatial?.roomsOn && spatial.roomClick(hit.x, hit.z)) return; // Rooms view: click selects a room
    const goal = hit && grid ? findNearestWalkable(grid, hit.x, hit.z, 0.25, 1.0) : hit;
    if (!goal) return;
    touring = null;
    spatial?.interrupt();
    player.target = goal;
  }

  // Mouse: drag to look, click the floor to walk there (touch input arrives in its own module).
  let drag = null;
  canvas.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0 || locked()) return;
    drag = { x: e.clientX, y: e.clientY, t: performance.now(), lastX: e.clientX, lastY: e.clientY };
    try {
      canvas.setPointerCapture(e.pointerId); // keeps the drag when the cursor leaves the canvas
    } catch {}
    canvas.style.cursor = "grabbing";
    hud.hideHelp();
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerType !== "mouse") return;
    const dx = e.clientX - drag.lastX;
    const dy = e.clientY - drag.lastY;
    drag.lastX = e.clientX;
    drag.lastY = e.clientY;
    if (!dx && !dy) return;
    touring = null;
    spatial?.interrupt();
    applyMouseLook(player, -dx, -dy, DRAG_SENS);
  });
  canvas.addEventListener("pointerup", (e) => {
    if (!drag || e.pointerType !== "mouse") return;
    if (isClick(drag, { x: e.clientX, y: e.clientY, t: performance.now() })) walkToScreenPoint(e.clientX, e.clientY);
    drag = null;
    canvas.style.cursor = "grab";
  });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    touring = null;
    spatial?.interrupt();
    player.target = scrollTarget(player, e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY);
  }, { passive: false });

  // Touch: one finger in the bottom-left zone is a joystick, any other finger drags to look, a tap walks.
  const joyEl = document.getElementById("joystick");
  const thumbEl = document.getElementById("joystick-thumb");
  const touches = new Map();
  const hasJoystick = () => [...touches.values()].some((t) => t.role === "joy");
  canvas.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse") return;
    hud.hideHelp();
    touring = null;
    const role = !hasJoystick() && inJoystickZone(e.clientX, e.clientY, innerWidth, innerHeight) ? "joy" : "look";
    touches.set(e.pointerId, { role, x: e.clientX, y: e.clientY, t: performance.now(), lastX: e.clientX, lastY: e.clientY });
    if (role === "joy") {
      Object.assign(joyEl.style, { left: `${e.clientX}px`, top: `${e.clientY}px` });
      thumbEl.style.transform = "translate(-50%, -50%)";
      joyEl.classList.remove("hidden");
    }
  });
  canvas.addEventListener("pointermove", (e) => {
    const t = touches.get(e.pointerId);
    if (!t) return;
    touring = null;
    spatial?.interrupt();
    if (t.role === "joy") {
      player.analog = joystickVector(t, { x: e.clientX, y: e.clientY }, JOY_RADIUS);
      let dx = e.clientX - t.x;
      let dy = e.clientY - t.y;
      const len = Math.hypot(dx, dy);
      if (len > JOY_RADIUS) [dx, dy] = [(dx * JOY_RADIUS) / len, (dy * JOY_RADIUS) / len];
      thumbEl.style.transform = `translate(calc(-50% + ${dx}px), calc(-50% + ${dy}px))`;
    } else {
      applyMouseLook(player, -(e.clientX - t.lastX), -(e.clientY - t.lastY), TOUCH_SENS);
      t.lastX = e.clientX;
      t.lastY = e.clientY;
    }
  });
  const endTouch = (e) => {
    const t = touches.get(e.pointerId);
    if (!t) return;
    touches.delete(e.pointerId);
    if (t.role === "joy") {
      player.analog = { fwd: 0, strafe: 0 };
      joyEl.classList.add("hidden");
    } else if (e.type === "pointerup" && isClick(t, { x: e.clientX, y: e.clientY, t: performance.now() })) {
      walkToScreenPoint(e.clientX, e.clientY);
    }
  };
  canvas.addEventListener("pointerup", endTouch);
  canvas.addEventListener("pointercancel", endTouch);

  // Game mode: pointer lock, mouse looks directly.
  document.addEventListener("mousemove", (e) => {
    if (!locked()) return;
    touring = null;
    spatial?.interrupt();
    applyMouseLook(player, e.movementX, e.movementY, LOCK_SENS);
  });
  document.getElementById("help").addEventListener("click", () => hud.hideHelp());

  // Toolbar + shortcuts.
  let minimapOn = !!minimap;
  const toggleMinimap = () => {
    if (!minimap) return;
    minimap.toggle();
    minimapOn = !minimapOn;
    toolbar.setActive("minimap", minimapOn);
  toolbar.setActive("labels", true);
  function toggleLabels() {
    if (!spatial) return;
    spatial.setLabels(!spatial.labelsOn);
    toolbar.setActive("labels", spatial.labelsOn);
    invalidate();
  }
  function toggleRooms() {
    if (!spatial) return;
    spatial.setRooms(!spatial.roomsOn);
    toolbar.setActive("rooms", spatial.roomsOn);
    hud.toast(spatial.roomsOn ? "Rooms: click a room on the floor or its label" : "Rooms off");
  }
    invalidate();
  };
  const toggleOutline = () => {
    if (!layoutView) return;
    layoutView.setVisible(!layoutView.visible);
    toolbar.setActive("outline", layoutView.visible);
    invalidate();
    hud.toast(layoutView.visible
      ? `Outline: ${layout.walls.length} wall pieces, ${layout.objects.length} objects (click one)`
      : "Outline off");
  };
  const toggleTour = () => {
    if (tour) touring = touring ? null : { t: tour.nearestTime(player.x, player.z) };
  };
  const share = async () => {
    history.replaceState(null, "", encodeSpot(player));
    try {
      if (touchUi && navigator.share) await navigator.share({ title: document.title, url: location.href });
      else {
        await navigator.clipboard.writeText(location.href);
        hud.toast("Link copied: it opens at this exact spot");
      }
    } catch {
      hud.toast(location.href, 8000); // no clipboard (e.g. plain-http LAN preview): show it to copy by hand
    }
  };
  // Floor plan: built on first open; a click teleports to the nearest walkable spot.
  const planEl = document.getElementById("plan");
  let planView = null;
  const planOpen = () => !planEl.classList.contains("hidden");
  const closePlan = () => {
    planEl.classList.add("hidden");
    toolbar.setActive("plan", false);
  };
  const togglePlan = async () => {
    if (!cfg.plan) return;
    if (planOpen()) return closePlan();
    planView ??= await createPlanView(document.getElementById("plan-svg"), cfg.baseUrl + cfg.plan.url, {
      onPick: (w) => {
        const p = grid ? findNearestWalkable(grid, w.x, w.z, 0.25, 1.5) : w;
        if (!p) return hud.toast("Pick a spot on the floor");
        touring = null;
        Object.assign(player, { x: p.x, z: p.z, target: null, vx: 0, vz: 0 });
        closePlan();
      },
    });
    planView.update(player);
    planEl.classList.remove("hidden");
    toolbar.setActive("plan", true);
  };
  planEl.querySelector(".close").addEventListener("click", closePlan);

  // Photo-vs-twin comparison: the camera jumps to a real capture pose with the photo's own FOV.
  let comparing = false;
  const compare = cfg.views?.length
    ? createCompare(
        { root: document.getElementById("compare"), photo: document.getElementById("compare-photo"),
          divider: document.getElementById("compare-divider"), caption: document.getElementById("compare-caption") },
        cfg.views, cfg.baseUrl,
        {
          onView: (v) => {
            camera.position.fromArray(v.position);
            camera.quaternion.set(...v.quaternion);
            camera.fov = v.fovY;
            camera.updateProjectionMatrix();
            invalidate();
          },
          onExit: () => {
            comparing = false;
            toolbar.setActive("compare", false);
            camera.fov = naturalFov(camera.aspect);
            camera.updateProjectionMatrix();
            invalidate();
          },
        })
    : null;
  const toggleCompare = () => {
    if (!compare) return;
    if (compare.active) return compare.exit();
    touring = null;
    comparing = true;
    toolbar.setActive("compare", true);
    compare.enter();
  };
  addEventListener("resize", () => compare?.active && compare.relayout());

  const toolbar = createToolbar(document.getElementById("toolbar"), [
    { id: "tour", label: "Guided tour", key: keyLabel(ACTIONS.tour), onClick: toggleTour, hidden: !tour },
    { id: "outline", label: "Outline of walls and objects", key: keyLabel(ACTIONS.outline), onClick: toggleOutline, hidden: !layoutView },
    { id: "plan", label: "Floor plan", key: keyLabel(ACTIONS.plan), onClick: togglePlan, hidden: !cfg.plan },
    { id: "compare", label: "Compare with real photos", key: keyLabel(ACTIONS.compare), onClick: toggleCompare, hidden: !compare },
    { id: "minimap", label: "Minimap", key: keyLabel(ACTIONS.minimap), onClick: toggleMinimap, hidden: !minimap },
    { id: "labels", label: "Place labels", key: keyLabel(ACTIONS.labels), onClick: () => toggleLabels(), hidden: !spatial?.pois.length },
    { id: "rooms", label: "Rooms and zones (click a room)", key: keyLabel(ACTIONS.rooms), onClick: () => toggleRooms(), hidden: !spatial?.pois.some((p) => p.polygon) },
    { id: "share", label: "Share this spot", onClick: share },
    { id: "game", label: "Game mode (mouse capture)", key: keyLabel(ACTIONS.game), onClick: () => canvas.requestPointerLock(), hidden: touchUi },
    { id: "fullscreen", label: "Full screen", onClick: () => (document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen()), hidden: !document.fullscreenEnabled },
    { id: "help", label: "Help", key: keyLabel(ACTIONS.help), onClick: () => hud.showHelp() },
  ]);
  toolbar.setActive("minimap", minimapOn);
  toolbar.setActive("labels", true);
  function toggleLabels() {
    if (!spatial) return;
    spatial.setLabels(!spatial.labelsOn);
    toolbar.setActive("labels", spatial.labelsOn);
    invalidate();
  }
  function toggleRooms() {
    if (!spatial) return;
    spatial.setRooms(!spatial.roomsOn);
    toolbar.setActive("rooms", spatial.roomsOn);
    hud.toast(spatial.roomsOn ? "Rooms: click a room on the floor or its label" : "Rooms off");
  }
  document.addEventListener("pointerlockchange", () => {
    hud.setReticle(locked());
    toolbar.setActive("game", locked());
  });
  // Bindings live in keys.js; tests/keys.test.js fails if one key gets two actions.
  const shortcuts = new Map([
    [ACTIONS.tour, toggleTour],
    [ACTIONS.outline, toggleOutline],
    [ACTIONS.plan, togglePlan],
    [ACTIONS.compare, toggleCompare],
    [ACTIONS.minimap, toggleMinimap],
    [ACTIONS.game, () => (locked() ? document.exitPointerLock() : canvas.requestPointerLock())],
    [ACTIONS.fly, () => toggleFly(player, grid)],
    [ACTIONS.reset, () => resetPlayer(player, grid)],
    [ACTIONS.bob, () => (bob = !bob)],
    [ACTIONS.help, () => hud.showHelp()],
    [ACTIONS.close, () => (planOpen() ? closePlan() : spatial?.escape())],
    [ACTIONS.search, () => spatial?.searchBar.focus()],
    [ACTIONS.labels, toggleLabels],
    [ACTIONS.rooms, toggleRooms],
  ]);
  const compareKeys = new Map([
    [COMPARE.next, () => compare.next()],
    [COMPARE.prev, () => compare.prev()],
    [COMPARE.exit, () => compare.exit()],
  ]);
  addEventListener("keydown", (e) => {
    if (e.repeat || isEditableTarget(e.target)) return; // typing a place name never moves you
    if (e.code === ACTIONS.search) e.preventDefault(); // don't type the "/" into the box
    if (compare?.active && compareKeys.has(e.code)) return compareKeys.get(e.code)();
    shortcuts.get(e.code)?.();
    if (hasMovementKey(new Set([e.code]))) hud.hideHelp();
  });

  hud.hideLoading();
  hud.showHelp(() => hud.toast(touchUi
    ? "Drag to look · joystick bottom-left · tap the floor to walk"
    : "Drag to look · click the floor to walk · T for a guided tour", 6000));
  let tourShown = false;
  const clock = new THREE.Clock();
  const maxRatio = Math.min(devicePixelRatio, 1.5);
  const resolution = createResolutionController({ max: maxRatio, start: maxRatio, min: Math.min(0.6, maxRatio) });
  const gate = createRenderGate(30);
  let lastHash = 0;
  let renderCount = 0;
  renderer.setAnimationLoop((now) => {
    const dt = clock.getDelta();
    if (comparing) {
      // The compare module owns the camera; keep rendering while Spark settles, then idle.
      const key = `cmp:${camera.position.toArray().join()}:${camera.quaternion.toArray().join()}:${camera.fov}`;
      const forced = forceFrames > 0;
      if (forced) forceFrames -= 1;
      if (gate.shouldRender(key, forced)) renderer.render(scene, camera);
      return;
    }
    if (touring && hasMovementKey(keys.pressed)) touring = null;
    if (touring) {
      touring.t += dt;
      const { x, z, yaw, pitch } = tour.sample(touring.t);
      Object.assign(player, { x, z, yaw, pitch, y: player.eyeHeight, target: null });
      if (touring.t >= tour.duration) touring = null;
    } else {
      spatial?.beforePlayerUpdate(dt, hasMovementKey(keys.pressed) || !!(player.analog?.fwd || player.analog?.strafe));
      if (!spatial?.busy) updatePlayer(player, keys.pressed, dt, grid);
      spatial?.afterPlayerUpdate();
    }
    if (!!touring !== tourShown) {
      tourShown = !!touring;
      toolbar.setActive("tour", tourShown);
    }
    const bobY = bob && !player.fly ? headBob(player.distance) : 0;
    camera.position.set(player.x, player.y + bobY, player.z);
    camera.rotation.set(player.pitch, player.yaw, 0);
    ring.visible = !!player.target;
    if (player.target) ring.position.set(player.target.x, 0.02, player.target.z);
    const c = camera.position;
    const pose = `${c.x.toFixed(3)},${c.y.toFixed(3)},${c.z.toFixed(3)},${player.yaw.toFixed(4)},${player.pitch.toFixed(4)},${ring.visible},${spatial?.renderKey() ?? ""}`;
    const forced = forceFrames > 0;
    if (forced) forceFrames -= 1;
    if (!gate.shouldRender(pose, forced)) return; // nothing changed: let the GPU (and the phone battery) rest
    renderer.render(scene, camera);
    renderCount += 1;
    spatial?.afterRender();
    const ratio = resolution.update(dt * 1000);
    if (Math.abs(ratio - renderer.getPixelRatio()) > 0.01) renderer.setPixelRatio(ratio);
    minimap?.draw(player);
    debugTick?.(now, player);
    if (now - lastHash > 1000) {
      lastHash = now;
      history.replaceState(null, "", encodeSpot(player)); // the address bar is always a shareable spot
    }
  });
  if (debug) Object.assign(window.namma, { player, grid, keys, tour, layout, layoutView, resolution, renders: () => renderCount, frameStats: debugTick?.stats, loadMs, startTour: () => (touring = { t: 0 }), spatial, annotations, resolved, build, verified, splatUrl, info, arHandoff });
  // ?edit in the development editor (npm run edit): the editor module is not part of production builds.
  if (import.meta.env.DEV && params.has("edit") && spatial) {
    const { startEditor } = await import("../editor/editor-ui.js");
    editor = await startEditor({ sceneName, cfg, annotations, spatial, scene, camera, player, hud, invalidate });
  }
}

start().catch(async (err) => {
  console.error(err);
  // Every failure offers a way on: published versions, the scene list, or a retry (M5-A SceneLoadError).
  const links = err.links?.length ? err.links : err.sceneNotFound ? await loadSceneIndex().then(sceneLinks, () => []) : [];
  const versionLinks = err.code === "unknown-version" || err.code === "invalid-version" || err.code === "package-incomplete";
  hud.showError(err.message || String(err), links, { retry: !!err.retry, hint: err.hint ?? "", linksTitle: versionLinks ? "Published versions:" : "Available scenes:", code: err.code ?? "error" });
});
