// Viewer browser smoke test (M0.1, extended in M1). No npm dependencies: Node >= 22 built-in WebSocket + a local
// Chromium-based browser driven over the Chrome DevTools Protocol, with a throwaway profile in the output folder.
//
// Production build (M0.1 walkthrough checks + M1 navigation checks + mobile emulation):
//   cd viewer && npm run build && npx vite preview --port 4179 --strictPort
//   node scripts/dev/viewer-smoke.mjs "<browser binary>" /tmp/namma-smoke prod http://localhost:4179/
// Round 2 production (bedroom only):
//   node scripts/dev/viewer-smoke.mjs "<browser binary>" /tmp/namma-round2 round-2 https://<production-host>/
// Local editor persistence (dev server in edit mode; edits the demo scene's pois.manual.json and edits.json):
//   cd viewer && npx vite --mode edit --port 5180 --strictPort
//   node scripts/dev/viewer-smoke.mjs "<browser binary>" /tmp/namma-smoke-edit editor http://localhost:5180/
// M5-A versioned scenes (a development-channel build served by scripts/dev/static-serve.mjs, under a sub-path):
//   node scripts/dev/static-serve.mjs /tmp/dist-dev --port 4191 --base /namma/
//   node scripts/dev/viewer-smoke.mjs "<browser binary>" /tmp/namma-smoke-m5 m5 http://127.0.0.1:4191/namma/ <venue>
// M6-A plain-http integrity (the hotspot case: an insecure origin, so no WebCrypto). The browser maps the made-up
// host namma-hotspot.test to 127.0.0.1, so the page is a genuine non-secure context; the same server is also opened
// through 127.0.0.1 (a secure context) as the control:
//   node scripts/dev/static-serve.mjs /tmp/dist-dev --port 4191 --base /namma/
//   node scripts/dev/viewer-smoke.mjs "<browser binary>" /tmp/namma-smoke-m6 m6-insecure http://namma-hotspot.test:4191/namma/ <venue>
// M7 2.5D movement (a local scene folder with height.png + a stair area; any build):
//   node scripts/dev/viewer-smoke.mjs "<browser binary>" /tmp/namma-smoke-m7 m7 http://127.0.0.1:4192/ m7-stairs
// Writes results.json and screenshots to the output folder.
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";

const [browser, out, mode = "prod", BASE = "http://localhost:4179/", VENUE = "synthetic-room"] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const PORT = 9333;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const proc = spawn(browser, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${out}/profile`,
  "--no-first-run", "--disable-extensions", "--use-angle=metal", "--enable-gpu", "--ignore-gpu-blocklist",
  "--window-size=1280,800", "--host-resolver-rules=MAP namma-hotspot.test 127.0.0.1", "about:blank"], { stdio: "ignore" });

let ws, id = 0;
const pending = new Map(), events = [];
const send = (method, params = {}) => new Promise((res, rej) => {
  const n = ++id;
  pending.set(n, { res, rej });
  ws.send(JSON.stringify({ id: n, method, params }));
});
const evalJs = async (expr) => {
  const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error(`eval failed: ${expr.slice(0, 120)}: ${JSON.stringify(r.exceptionDetails).slice(0, 400)}`);
  return r.result.value;
};
const KEYS = { KeyW: ["w", 87], KeyS: ["s", 83], KeyA: ["a", 65], KeyD: ["d", 68], KeyM: ["m", 77], KeyP: ["p", 80], KeyN: ["n", 78],
  Escape: ["Escape", 27], KeyR: ["r", 82], Slash: ["/", 191], ArrowDown: ["ArrowDown", 40], Enter: ["Enter", 13], Tab: ["Tab", 9] };
const keyDown = (code) => send("Input.dispatchKeyEvent", { type: "keyDown", code, key: KEYS[code][0], windowsVirtualKeyCode: KEYS[code][1] });
const keyUp = (code) => send("Input.dispatchKeyEvent", { type: "keyUp", code, key: KEYS[code][0], windowsVirtualKeyCode: KEYS[code][1] });
const key = async (code, holdMs = 40) => { await keyDown(code); await sleep(holdMs); await keyUp(code); };
const type = (text) => send("Input.insertText", { text });
const click = async (x, y) => {
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount: 1 });
  await sleep(40);
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", buttons: 0, clickCount: 1 });
  await sleep(120);
};
const shot = async (name) => {
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(`${out}/${name}.png`, Buffer.from(data, "base64"));
};
const results = [];
const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); console.log(`${ok ? "PASS" : "FAIL"} ${name} ${detail ?? ""}`); };
const pos = () => evalJs(`(({x, z, yaw}) => ({x, z, yaw}))(window.namma.player)`);
const navState = () => evalJs(`window.namma.spatial.nav.snapshot.state`);
const splatRequests = async () => {
  const net = events.filter((e) => e.method === "Network.requestWillBeSent").map((e) => e.params.request.url);
  const perf = await evalJs(`[...performance.getEntriesByType("resource").map((e) => e.name), ...(window.__splatUrls || [])]`);
  return [...new Set([...net, ...perf].filter((u) => /\.(spz|ply)(\?|$)/.test(u)).map((u) => u.split("/").slice(-2).join("/")))];
};
async function drag(dx) {
  await send("Input.dispatchMouseEvent", { type: "mousePressed", x: 640, y: 420, button: "left", buttons: 1, clickCount: 1 });
  for (let i = 1; i <= 20; i++) { await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 640 + (i * dx) / 20, y: 420, button: "left", buttons: 1 }); await sleep(16); }
  await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: 640 + dx, y: 420, button: "left", buttons: 0, clickCount: 1 });
  await sleep(200);
}
const consoleErrors = (allowNetwork404 = false) => events.filter((e) => e.method === "Runtime.exceptionThrown"
  || (e.method === "Runtime.consoleAPICalled" && e.params.type === "error")
  || (e.method === "Log.entryAdded" && e.params.entry.level === "error" && !(allowNetwork404 && e.params.entry.source === "network")))
  .map((e) => e.params.exceptionDetails?.exception?.description ?? e.params.entry?.text ?? e.params.args?.map((a) => a.value ?? a.description).join(" "));
const waitFor = async (expr, timeoutMs = 10000, every = 100) => {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) { if (await evalJs(expr).catch(() => false)) return Date.now() - t0; await sleep(every); }
  return -1;
};

async function waitLoaded(expectedUrl, timeoutMs = 90000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const s = await evalJs(`(() => location.href.split("#")[0] === ${JSON.stringify(new URL(expectedUrl).href.split("#")[0])} && !!document.getElementById("error") && ({ loaded: document.getElementById("loading")?.classList.contains("hidden"),
      error: !document.getElementById("error")?.classList.contains("hidden"), msg: document.getElementById("error-msg")?.textContent,
      ready: !!(window.namma && window.namma.player) }))()`).catch(() => ({}));
    if (!s) { await sleep(300); continue; }
    if (s.error) return s;
    if (s.loaded && s.ready) return s;
    await sleep(500);
  }
  return { timeout: true };
}
async function open(url) {
  events.length = 0;
  await send("Page.navigate", { url: "about:blank" });
  await send("Page.navigate", { url });
  const st = await waitLoaded(url);
  await sleep(1500);
  await evalJs(`document.getElementById("help").click()`); // dismiss the help card the way a visitor does
  await sleep(200);
  return st;
}
/** Visible label rectangles from the DOM. */
// A label counts as visible only if it has a real on-screen box and is the topmost element at its centre.
const visibleLabels = () => evalJs(`[...document.querySelectorAll(".poi-label")].map((e) => ({ e, r: e.getBoundingClientRect() }))
  .filter(({ e, r }) => r.width > 10 && r.height > 10 && r.x >= 0 && r.y >= 0 && r.right <= innerWidth && r.bottom <= innerHeight
    && document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2) === e)
  .map(({ e, r }) => ({ id: e.dataset.id, room: e.classList.contains("room"), x: r.x + r.width / 2, y: r.y + r.height / 2 }))`);

// --- M0.1 walkthrough checks (unchanged intent) + corrected spawn -------------------------------------------------
async function walkthrough(scene, hash = "") {
  const st = await open(`${BASE}?scene=${scene}&debug${hash}`);
  check(`${scene}: scene loads (production build)`, st.loaded && !st.error, JSON.stringify(st));
  if (!st.loaded) return false;
  const info = await evalJs(`(() => { const n = window.namma; const hud = (document.body.innerText.match(/([\\d,]+) gaussians/) || [])[1];
    return { gaussians: hud ? Number(hud.replace(/,/g, "")) : 0, renders: n.renders(), webgl2: n.renderer.capabilities.isWebGL2 }; })()`);
  const splats = await splatRequests();
  check(`${scene}: splat fetched, Gaussians loaded, frames rendered`, info.gaussians > 1000 && info.renders > 0 && splats.length === 1, JSON.stringify({ ...info, splats }));
  await shot(`${scene}-loaded`);
  const p0 = await pos();
  await key("KeyW", 1200); await sleep(400);
  const p1 = await pos();
  const moved = Math.hypot(p1.x - p0.x, p1.z - p0.z);
  check(`${scene}: W moves the player from the default spawn (first heading)`, moved > 0.3, `moved ${moved.toFixed(3)} m from ${JSON.stringify(p0)}`);
  await key("KeyS", 600); await sleep(300);
  const p2 = await pos();
  check(`${scene}: S moves back`, Math.hypot(p2.x - p1.x, p2.z - p1.z) > 0.15, JSON.stringify(p2));
  const samples = [];
  await keyDown("KeyW");
  for (let i = 0; i < 40; i++) { await sleep(250); samples.push(await evalJs(`(({x, z}) => ({x, z, ok: window.namma.grid.isWalkable(x, z)}))(window.namma.player)`)); }
  await keyUp("KeyW");
  const last = samples.slice(-8), drift = Math.hypot(last.at(-1).x - last[0].x, last.at(-1).z - last[0].z);
  check(`${scene}: collision keeps the player on walkable cells`, samples.every((s) => s.ok), `${samples.length} samples`);
  check(`${scene}: walking into a wall stops (collision)`, drift < 0.3, `last 2 s moved ${drift.toFixed(3)} m`);
  const y0 = (await pos()).yaw;
  await drag(200);
  const y1 = (await pos()).yaw;
  check(`${scene}: mouse drag turns the view`, Math.abs(y1 - y0) > 0.1, `yaw ${y0.toFixed(3)} -> ${y1.toFixed(3)}`);
  const mm0 = await evalJs(`!document.getElementById("minimap").classList.contains("hidden")`);
  await key("KeyM"); await sleep(200);
  const mm1 = await evalJs(`!document.getElementById("minimap").classList.contains("hidden")`);
  await key("KeyM");
  check(`${scene}: minimap visible and M toggles it`, mm0 === true && mm1 === false, `${mm0} -> ${mm1}`);
  await key("KeyP"); await sleep(500);
  const plan = await evalJs(`!document.getElementById("plan").classList.contains("hidden") && document.getElementById("plan-svg").innerHTML.length`);
  await key("Escape"); await sleep(200);
  check(`${scene}: floor plan opens (P)`, plan > 100, `svg chars ${plan}`);
  return true;
}

// --- M1 navigation checks -----------------------------------------------------------------------------------
async function navigation(scene, query, pickLabel) {
  const st = await open(`${BASE}?scene=${scene}&debug`);
  if (!st.loaded) return check(`${scene}: M1 page loads`, false, JSON.stringify(st));
  const meta = await evalJs(`({ pois: window.namma.spatial.pois.length, rooms: window.namma.spatial.pois.filter((p) => p.polygon).length,
    unreachable: [...window.namma.spatial.resolved.values()].filter((r) => !r.approach).map((r) => r.poi.id), problems: window.namma.annotations.problems })`);
  check(`${scene}: POIs and rooms load; every POI has an approach position`, meta.pois > 0 && meta.rooms > 0 && meta.unreachable.length === 0 && meta.problems.length === 0, JSON.stringify(meta));
  // labels
  await drag(-60); await sleep(300);
  let labels = await visibleLabels();
  for (let k = 0; k < 6 && labels.filter((l) => !l.room).length === 0; k++) { await drag(220); labels = await visibleLabels(); }
  check(`${scene}: spatial POI labels are visible`, labels.length > 0, JSON.stringify(labels.map((l) => l.id)));
  await shot(`${scene}-labels`);
  const target = labels.find((l) => !l.room) ?? labels[0];
  if (target) {
    await click(target.x, target.y); await sleep(250);
    const card = await evalJs(`({ open: !document.getElementById("info-card").classList.contains("hidden"), title: document.getElementById("info-card-title")?.textContent, selected: window.namma.spatial.selected })`);
    check(`${scene}: clicking a label opens its card (POI selection)`, card.open && card.selected === target.id, JSON.stringify(card));
    await key("Escape"); await sleep(150);
  }
  // room selection: Rooms view + click the floor inside a room polygon (projected through the real camera)
  await key("KeyN"); await sleep(200);
  const roomPick = await evalJs(`(() => { const s = window.namma.spatial, cam = window.namma.camera;
    for (const p of s.pois.filter((q) => q.polygon)) {
      const cx = p.polygon.reduce((a, v) => a + v[0], 0) / p.polygon.length, cz = p.polygon.reduce((a, v) => a + v[1], 0) / p.polygon.length;
      for (const [dx, dz] of [[0, 0], [0.4, 0], [-0.4, 0], [0, 0.4], [0, -0.4], [0.8, 0.8], [-0.8, -0.8]]) {
        const v = new cam.position.constructor(cx + dx, 0, cz + dz).project(cam);
        if (Math.abs(v.x) < 0.8 && v.y > -0.85 && v.y < -0.05 && v.z < 1) return { id: p.id, x: (v.x + 1) / 2 * innerWidth, y: (1 - v.y) / 2 * innerHeight };
      }
    } return null; })()`);
  if (roomPick) {
    await click(roomPick.x, roomPick.y); await sleep(250);
    const sel = await evalJs(`window.namma.spatial.selected`);
    check(`${scene}: Rooms view: clicking inside a room polygon selects the room`, sel === roomPick.id, `${sel} expected ${roomPick.id}`);
    await shot(`${scene}-room-selected`);
    await key("Escape");
  } else {
    const roomLabel = (await visibleLabels()).find((l) => l.room);
    if (roomLabel) { await click(roomLabel.x, roomLabel.y); await sleep(200); }
    const sel = await evalJs(`window.namma.spatial.selected`);
    check(`${scene}: room selected through its label (no room floor in view)`, !!roomLabel && sel === roomLabel.id, `${sel}`);
    await key("Escape");
  }
  await key("KeyN"); await sleep(150);
  // search: typing must not move the player (query contains w/a/s/d letters on purpose)
  const before = await pos();
  await key("Slash"); await sleep(100);
  const focused = await evalJs(`document.activeElement?.id`);
  const t0 = Date.now();
  await type(query);
  await sleep(150);
  const after = await pos();
  const results = await evalJs(`[...document.querySelectorAll("#search-results li[data-id]")].map((l) => l.querySelector(".label").textContent)`);
  const searchMs = await evalJs(`window.namma.spatial.metrics.searchMs.slice(-${query.length})`);
  check(`${scene}: search focuses with / and typing does not move the player`, focused === "search-input" && Math.hypot(after.x - before.x, after.z - before.z) < 1e-6, `typed "${query}" focus=${focused}`);
  check(`${scene}: search returns ranked results`, results.length > 0 && results[0] === pickLabel, JSON.stringify(results));
  // pick with the keyboard: fly-to must complete in under 1 s (measured in the page)
  await key("Enter");
  const tFly = await waitFor(`!window.namma.spatial.flyTo.active && window.namma.spatial.metrics.flyMs.length > 0`, 3000, 20);
  const fly = await evalJs(`window.namma.spatial.metrics.flyMs.at(-1)`);
  const sel = await evalJs(`({ selected: window.namma.spatial.selected, card: !document.getElementById("info-card").classList.contains("hidden") })`);
  check(`${scene}: result selection flies to the viewpoint and opens the card`, sel.card && tFly >= 0, JSON.stringify(sel));
  check(`${scene}: search + fly-to under 1 s`, fly && fly.measured < 1000 && Math.max(...searchMs) < 50,
    `fly ${fly?.mode} ${fly?.measured?.toFixed(0)} ms (planned ${(fly?.planned * 1000).toFixed(0)} ms), search per keystroke max ${Math.max(...searchMs).toFixed(2)} ms, wall ${Date.now() - t0} ms incl. typing`);
  await sleep(300);
  await shot(`${scene}-search-card`);
  // go here -> route: back to the start, then the farthest reachable place (a long walk), via its card
  await key("KeyR"); await sleep(300);
  const far = await evalJs(`(() => { const p = window.namma.player; let best = null, d = -1;
    for (const r of window.namma.spatial.resolved.values()) if (r.approach && !r.isRoom) { const k = Math.hypot(r.approach.x - p.x, r.approach.z - p.z); if (k > d) { d = k; best = r.poi.id; } }
    return best; })()`);
  await evalJs(`window.namma.spatial.select(${JSON.stringify(far)}, false)`);
  await sleep(150);
  await evalJs(`document.querySelector('#info-card [data-act="go"]').click()`);
  await sleep(300);
  const route = await evalJs(`(() => { const s = window.namma.spatial.nav.snapshot; return { state: s.state, pts: s.route?.points.length, dist: s.route?.distance, eta: s.route?.eta, ins: s.route?.instructions.map((i) => i.text),
    hud: document.getElementById("nav-hud").innerText, plan: window.namma.spatial.metrics.planMs.at(-1) }; })()`);
  check(`${scene}: Go here plans a route (A*) and shows the HUD`, route.state === "active" && route.pts >= 2 && /m ·/.test(route.hud), `to ${far}: ${JSON.stringify(route)}`);
  const minimapRoute = await evalJs(`(() => { const c = document.getElementById("minimap"), x = c.getContext("2d").getImageData(0, 0, c.width, c.height).data; let n = 0;
    for (let i = 0; i < x.length; i += 4) if (x[i] > 230 && x[i + 1] > 180 && x[i + 1] < 220 && x[i + 2] < 120) n++; return n; })()`);
  check(`${scene}: minimap shows the route and destination`, minimapRoute > 20, `${minimapRoute} route-coloured pixels`);
  await shot(`${scene}-route`);
  // walk me there -> arrival (collision stays on: every sample on walkable floor)
  await evalJs(`document.querySelector('#nav-hud [data-act="walk"]').click()`);
  const walkSamples = [];
  let state = "active";
  const tw = Date.now();
  while (Date.now() - tw < 30000) {
    await sleep(200);
    walkSamples.push(await evalJs(`(({x, z}) => window.namma.grid.isWalkable(x, z))(window.namma.player)`));
    state = await navState();
    if (state !== "active" && state !== "recalculating") break;
  }
  await shot(`${scene}-arrived`);
  check(`${scene}: Walk me there arrives (collision on throughout)`, state === "arrived" && walkSamples.every(Boolean), `state ${state} after ${(Date.now() - tw) / 1000}s, ${walkSamples.length} samples`);
  await evalJs(`document.querySelector('#nav-hud [data-act="end"]').click()`);
  await sleep(200);
  // destination change + cancellation
  const ids = await evalJs(`[...window.namma.spatial.resolved.values()].filter((r) => r.approach).map((r) => r.poi.id)`);
  await evalJs(`window.namma.spatial.go(${JSON.stringify(ids[0])})`);
  await sleep(150);
  await evalJs(`window.namma.spatial.go(${JSON.stringify(ids[ids.length - 1])})`);
  await sleep(150);
  const replaced = await evalJs(`window.namma.spatial.nav.snapshot.destination?.id`);
  check(`${scene}: destination replacement keeps one route`, replaced === ids[ids.length - 1], replaced);
  await evalJs(`document.querySelector('#nav-hud [data-act="end"]').click()`);
  await sleep(200);
  const cleared = await evalJs(`({ state: window.namma.spatial.nav.snapshot.state, route: window.namma.spatial.nav.snapshot.route, hud: document.getElementById("nav-hud").classList.contains("hidden"),
    ribbon: window.namma.scene.children.some((c) => c.renderOrder === 9 && c.children.length > 0) })`);
  check(`${scene}: End route cancels and clears ribbon and HUD`, cleared.state === "idle" && !cleared.route && cleared.hud && !cleared.ribbon, JSON.stringify(cleared));
  // replanning: start a route, then walk away from it with the keys
  await evalJs(`window.namma.spatial.go(${JSON.stringify(ids[0])})`);
  await sleep(200);
  // walk (existing click-to-walk target, collision on) to reachable floor more than 1.4 m from the route
  const stray = await evalJs(`(() => { const s = window.namma.spatial, g = s.graph, r = s.nav.snapshot.route, p = window.namma.player;
    const off = (q) => { let best = Infinity; for (let k = 1; k < r.points.length; k++) { const a = r.points[k - 1], b = r.points[k];
      const vx = b.x - a.x, vz = b.z - a.z, L = vx * vx + vz * vz || 1, t = Math.max(0, Math.min(1, ((q.x - a.x) * vx + (q.z - a.z) * vz) / L));
      best = Math.min(best, Math.hypot(q.x - a.x - vx * t, q.z - a.z - vz * t)); } return best; };
    let pick = null, d = Infinity;
    for (let i = 0; i < s.reach.length; i++) { if (!s.reach[i] || g.field.clearance[i] < 0.4) continue;
      const c = { x: g.meta.originX + ((i % g.width) + 0.5) * g.meta.cellSize, z: g.meta.originZ + (Math.floor(i / g.width) + 0.5) * g.meta.cellSize };
      const k = Math.hypot(c.x - p.x, c.z - p.z); if (off(c) <= 1.4 || k >= d) continue;
      let clear = true; // straight-line walk over safe cells only (click-to-walk is not pathfinding)
      for (let t = 0; t <= 1 && clear; t += 0.02 / Math.max(k, 0.02)) {
        const x = p.x + (c.x - p.x) * t, z = p.z + (c.z - p.z) * t;
        const cc = Math.floor((x - g.meta.originX) / g.meta.cellSize), rr = Math.floor((z - g.meta.originZ) / g.meta.cellSize);
        clear = g.safeMask[rr * g.width + cc] === 1;
      }
      if (clear) { d = k; pick = c; } }
    return pick; })()`);
  let how = "click-to-walk";
  if (stray) await evalJs(`window.namma.player.target = ${JSON.stringify(stray)}`);
  else { // narrow floor: use the existing "share this spot" link (#@x,z,yaw,pitch) to stand far from the route
    how = "share-spot link";
    const farSpot = await evalJs(`(() => { const s = window.namma.spatial, g = s.graph, r = s.nav.snapshot.route; let pick = null, best = 0;
      for (let i = 0; i < s.reach.length; i++) { if (!s.reach[i] || g.field.clearance[i] < 0.4) continue;
        const c = { x: g.meta.originX + ((i % g.width) + 0.5) * g.meta.cellSize, z: g.meta.originZ + (Math.floor(i / g.width) + 0.5) * g.meta.cellSize };
        const d = Math.min(...r.points.map((q) => Math.hypot(q.x - c.x, q.z - c.z))); if (d > best) { best = d; pick = c; } }
      return pick; })()`);
    await evalJs(`location.hash = "@" + [${farSpot.x}, ${farSpot.z}, 0, 0].map((v) => v.toFixed(3)).join(",")`);
  }
  let replans = 0;
  for (let i = 0; i < 40 && replans === 0; i++) { await sleep(250); replans = await evalJs(`window.namma.spatial.nav.snapshot.replans`); }
  const off = await evalJs(`window.namma.spatial.nav.snapshot.state`);
  check(`${scene}: straying more than 1 m re-plans the route`, replans >= 1 && (off === "active" || off === "arrived"), `${how} ${JSON.stringify(stray)}; replans ${replans}, state ${off}`);
  await evalJs(`window.namma.spatial.endRoute()`);
  const errs = consoleErrors();
  check(`${scene}: no browser console errors during the M1 scenario`, errs.length === 0, JSON.stringify(errs).slice(0, 400));
}

async function missingMetadata(scene = "demo") {
  await send("Fetch.enable", { patterns: [{ urlPattern: "*pois.json*" }, { urlPattern: "*pois.manual.json*" }] });
  const st = await open(`${BASE}?scene=${scene}&debug`);
  const r = await evalJs(`({ pois: window.namma.spatial.pois.length, problems: window.namma.annotations.problems,
    message: !document.getElementById("info").classList.contains("hidden") ? document.getElementById("info").innerText : "" })`);
  const p0 = await pos(); await key("KeyW", 800); await sleep(300); const p1 = await pos();
  check("missing optional POI files: walkthrough still works, problem reported and shown", st.loaded && r.pois === 0 && r.problems.length > 0
    && /could not be loaded/.test(r.message) && Math.hypot(p1.x - p0.x, p1.z - p0.z) > 0.2, JSON.stringify(r));
  check("missing optional POI files: no script errors (only the intentional 404)", consoleErrors(true).length === 0, JSON.stringify(consoleErrors(true)));
  await send("Fetch.disable");
}

async function mobile() {
  await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 });
  await send("Emulation.setEmitTouchEventsForMouse", { enabled: true, configuration: "mobile" });
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  const st = await open(`${BASE}?scene=bedroom&debug`);
  const req = await splatRequests();
  check("emulated phone: bedroom loads and selects the mobile splat", st.loaded && req.length === 1 && req[0].endsWith("splat-mobile.spz"), JSON.stringify(req));
  await shot("mobile-bedroom-loaded");
  await evalJs(`(() => { const i = document.getElementById("search-input"); i.focus(); })()`);
  await type("wardrobe"); await sleep(200);
  await shot("mobile-search");
  await key("Enter");
  await waitFor(`!window.namma.spatial.flyTo.active`, 3000);
  await sleep(300);
  await shot("mobile-card");
  // Start the route at the spawn so it must navigate from a different position than the search viewpoint.
  await key("KeyR"); await sleep(150);
  await evalJs(`document.querySelector('#info-card [data-act="go"]').click()`);
  await sleep(400);
  await shot("mobile-route");
  const layout = await evalJs(`(() => { const r = (id) => document.getElementById(id).getBoundingClientRect();
    const joy = { left: 0, top: innerHeight * 0.5, right: innerWidth * 0.5, bottom: innerHeight };
    const overlap = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
    return { overflowX: document.documentElement.scrollWidth > innerWidth, hud: r("nav-hud"), search: r("search"), hudOverJoystickZone: overlap(r("nav-hud"), joy), state: window.namma.spatial.nav.snapshot.state }; })()`);
  check("emulated phone: route works, no horizontal overflow, HUD clear of the joystick zone", layout.state === "active" && !layout.overflowX && !layout.hudOverJoystickZone, JSON.stringify(layout));
  await send("Emulation.clearDeviceMetricsOverride");
  await send("Emulation.setTouchEmulationEnabled", { enabled: false });
}

async function editor() {
  const st = await open(`${BASE}?scene=demo&debug&edit`);
  const panel = await evalJs(`({ shown: !document.getElementById("editor").classList.contains("hidden"), status: document.querySelector("#editor .status")?.innerText })`);
  check("editor: ?edit shows the editor in the dev server (npm run edit)", st.loaded && panel.shown && panel.status === "All changes saved", JSON.stringify(panel));
  await shot("editor-open");
  const tool = (name) => evalJs(`document.querySelector('#editor [data-tool="${name}"]').click()`);
  const floor = (fx, fz) => evalJs(`(() => { const cam = window.namma.camera; const v = new cam.position.constructor(${fx}, 0, ${fz}).project(cam);
    const x = (v.x + 1) / 2 * innerWidth, y = (1 - v.y) / 2 * innerHeight;
    return { x, y, ok: v.z < 1 && Math.abs(v.x) < 1 && Math.abs(v.y) < 1 && document.elementFromPoint(x, y)?.tagName === "CANVAS" }; })()`);
  // stand in the room looking at the floor so every click lands on it
  await evalJs(`Object.assign(window.namma.player, { x: 1.6, z: 3.7, yaw: -0.35, pitch: -0.8, target: null })`);
  await sleep(400);
  const misses = [];
  const at = async (fx, fz) => { const p = await floor(fx, fz); if (!p.ok) misses.push([fx, fz]); await click(p.x, p.y); return p.ok; };
  // POI creation + rename
  await tool("add-poi"); await at(2.8, 2.7);
  const created = await evalJs(`window.namma.spatial.selected`);
  await evalJs(`(() => { const i = document.getElementById("ed-label"); i.focus(); i.select(); })()`);
  await type("Smoke test place"); await key("Tab"); await sleep(150);
  await evalJs(`(() => { const i = document.getElementById("ed-aliases"); i.focus(); })()`);
  await type("probe, check"); await key("Tab"); await sleep(150);
  // room polygon
  await tool("room"); await at(2.0, 2.2); await at(3.0, 2.2); await at(3.0, 2.9); await at(2.0, 2.9);
  await evalJs(`document.querySelector('#editor [data-act="finish"]').click()`);
  // blocker line, blocker rect, clear rect, stair area
  await tool("blocker-line"); await at(3.3, 2.1); await at(4.0, 2.1);
  await tool("blocker-rect"); await at(3.3, 2.5); await at(3.7, 2.8);
  await tool("clear"); await at(3.9, 2.5); await at(4.3, 2.8);
  await tool("stairs"); await at(2.2, 3.1); await at(2.7, 3.3);
  // delete through a tombstone
  await evalJs(`window.namma.spatial.select("green-wall", false)`); await sleep(250);
  await evalJs(`document.querySelector('#editor [data-act="delete"]').click()`);
  await sleep(150);
  const dirty = await evalJs(`document.querySelector("#editor .status").innerText`);
  await shot("editor-drawn");
  await evalJs(`document.querySelector('#editor [data-act="save"]').click()`);
  const savedMs = await waitFor(`/Saved/.test(document.querySelector("#editor .status").innerText)`, 5000);
  check("editor: create, edit, draw and delete, then save", created && dirty === "Unsaved changes" && savedMs >= 0 && !misses.length, `${created}; before save "${dirty}"; off-floor clicks ${JSON.stringify(misses)}`);
  // reload: everything persisted
  await open(`${BASE}?scene=demo&debug&edit`);
  const persisted = await evalJs(`(async () => { const s = window.namma.spatial.pois; const e = await (await fetch("scenes/demo/edits.json", { cache: "no-store" })).json();
    const p = s.find((q) => q.label === "Smoke test place");
    return { place: !!p, aliases: p?.aliases, room: s.some((q) => q.category === "room" && q.label === "New room" && q.polygon?.length === 4),
      greenWall: s.some((q) => q.id === "green-wall"), blockers: e.blockers?.length, lines: e.blockers?.filter((b) => b.line).length, clears: e.clears?.length, stairs: e.stairs?.length }; })()`);
  check("editor: POI, room, deletion and spatial edits persist across reload",
    persisted.place && persisted.room && !persisted.greenWall && persisted.blockers === 2 && persisted.lines === 1 && persisted.clears === 1 && persisted.stairs === 1
    && JSON.stringify(persisted.aliases) === '["probe","check"]', JSON.stringify(persisted));
  await shot("editor-reloaded");
  // invalid data and path traversal are rejected by the endpoint
  const api = await evalJs(`(async () => { const post = (b) => fetch("/__namma/editor/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then((r) => r.status);
    return { invalid: await post({ scene: "demo", file: "edits.json", content: { version: 1, blockers: [{ rect: [2, 0, 1, 1] }] }, baseHash: "x" }),
      traversal: await post({ scene: "../demo", file: "edits.json", content: { version: 1 }, baseHash: "x" }),
      otherFile: await post({ scene: "demo", file: "scene.json", content: { version: 1 }, baseHash: "x" }),
      stale: await post({ scene: "demo", file: "edits.json", content: { version: 1 }, baseHash: "0".repeat(64) }) }; })()`);
  check("editor: invalid data, path traversal, other files and stale saves are refused", api.invalid === 422 && api.traversal === 400 && api.otherFile === 400 && api.stale === 409, JSON.stringify(api));
}

async function prodHasNoEditor(scene = "demo") {
  const st = await open(`${BASE}?scene=${scene}&debug&edit`);
  const r = await evalJs(`(async () => { const res = await fetch("/__namma/editor/files?scene=${scene}"); const t = await res.text();
    return { status: res.status, isEditorJson: t.trim().startsWith("{") && t.includes('"files"'), panelHidden: document.getElementById("editor").classList.contains("hidden"),
      save: await fetch("/__namma/editor/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).then((x) => x.status) }; })()`);
  check("production build: ?edit shows no editor and the save endpoint does not exist", st.loaded && r.panelHidden && !r.isEditorJson && r.save !== 200, JSON.stringify(r));
}

// --- M5-A: versioned scenes, version switching, integrity failures, mobile splat and the AR handoff link -------------
/** Optional Fetch.requestPaused handler (returns a promise) used by the M5 checks; unset = the old 404 behaviour. */
let fetchOverride = null;
const errorState = () => evalJs(`({ shown: !document.getElementById("error").classList.contains("hidden"), code: document.getElementById("error").dataset.code,
  msg: document.getElementById("error-msg").textContent, links: [...document.querySelectorAll("#error-links a")].map((a) => a.getAttribute("href")),
  retry: !document.getElementById("error-retry").classList.contains("hidden"), title: document.getElementById("error-links-title").textContent })`);
const footer = () => evalJs(`({ text: document.querySelector("#build-info .build-text")?.textContent ?? "", badges: [...document.querySelectorAll("#build-info .build-line .badge")].map((b) => b.dataset.badge),
  visible: !document.getElementById("build-info").classList.contains("hidden") })`);
const labelsText = () => evalJs(`[...document.querySelectorAll(".poi-label")].map((e) => e.textContent.trim())`);
async function openError(url) {
  events.length = 0;
  await send("Page.navigate", { url: "about:blank" });
  await send("Page.navigate", { url });
  await waitFor(`!document.getElementById("error").classList.contains("hidden")`, 20000);
  return errorState();
}

async function m5() {
  const index = await (await fetch(`${BASE}scenes/index.json`)).json();
  const entry = index.scenes.find((s) => s.name === VENUE);
  check("m5: the served index lists the versioned venue (development build)", !!entry && entry.versions.length >= 2 && index.channel === "development", JSON.stringify(entry?.versions.map((v) => v.version)));
  if (!entry) return;
  const active = entry.versions.find((v) => v.version === entry.active), older = entry.versions.find((v) => v.version !== entry.active);
  // legacy default still opens, labelled
  events.length = 0;
  await send("Page.navigate", { url: `${BASE}` });
  const bare = await waitFor(`!document.getElementById("build-info").classList.contains("hidden")`, 60000);
  let f = await footer();
  check("m5: bare URL opens the legacy default, footer says unversioned and synthetic", bare >= 0 && /unversioned/.test(f.text) && f.badges.includes("dev-build") && f.badges.includes("synthetic"), JSON.stringify(f));
  let st;
  // active version
  st = await open(`${BASE}?scene=${VENUE}&debug`);
  f = await footer();
  const r = await evalJs(`({ resolved: window.namma.resolved, splatUrl: window.namma.splatUrl, base: location.pathname })`);
  check("m5: ?scene= opens the active version", st.loaded && r.resolved.version === entry.active && r.resolved.active === true, JSON.stringify(r.resolved));
  check("m5: footer shows version and content hash, development + synthetic labels", f.text.includes(`v${entry.active}`) && f.text.includes(active.contentHash.slice(0, 12))
    && ["development", "synthetic", "gate-overridden"].every((b) => f.badges.includes(b)), JSON.stringify(f));
  const reqs = await splatRequests();
  check("m5: desktop loads the full splat from the version folder under the sub-path", reqs.length === 1 && reqs[0] === `v${entry.active}/splat.spz`, JSON.stringify(reqs));
  const builds = events.filter((e) => e.method === "Network.requestWillBeSent").map((e) => e.params.request.url).filter((u) => /build\.json|scene\.json|index\.json/.test(u));
  check("m5: package files fetched relative to the sub-path", builds.length >= 3 && builds.every((u) => u.startsWith(BASE)), JSON.stringify(builds));
  const lt = await labelsText();
  await shot("m5-active-version");
  // POI search, fly-to, A*, ribbon and walk-me-there on the versioned scene
  await evalJs(`document.getElementById("search-input").focus()`);
  await type("whiteboard"); await sleep(250);
  await key("Enter");
  await waitFor(`!window.namma.spatial.flyTo.active`, 4000); await sleep(300);
  const card = await evalJs(`({ open: !document.getElementById("info-card").classList.contains("hidden"), title: document.getElementById("info-card-title")?.textContent, ar: !!document.querySelector("#info-card .ar-link") })`);
  check("m5: search + fly-to opens the POI card (desktop: no AR link)", card.open && /whiteboard/i.test(card.title) && !card.ar, JSON.stringify(card));
  await key("KeyR"); await sleep(400); // back to the spawn, so the route has somewhere to go
  await evalJs(`document.querySelector('#info-card [data-act="go"]').click()`); await sleep(400);
  const routeState = await navState();
  const ribbon = await evalJs(`window.namma.spatial.renderKey()`);
  check("m5: Go here plans an A* route with the ribbon", routeState === "active" || routeState === "arrived", `${routeState} ${String(ribbon).slice(0, 60)}`);
  await shot("m5-route");
  const walk = await evalJs(`(() => { const b = document.querySelector('#nav-hud [data-act="walk"]'); if (b) b.click(); return !!b; })()`);
  const arrived = walk ? await waitFor(`window.namma.spatial.nav.snapshot.state === "arrived"`, 30000, 250) : -1;
  check("m5: walk me there reaches the destination", walk && arrived >= 0, `walk ${walk}, ${arrived} ms`);
  // pinned older version, then switch through the picker
  st = await open(`${BASE}?scene=${VENUE}&v=${older.version}&debug`);
  f = await footer();
  const lt1 = await labelsText();
  check("m5: ?v= pins an older version, footer marks it not active", st.loaded && f.text.includes(`v${older.version} (not active)`) && f.badges.includes("older") && f.text.includes(older.contentHash.slice(0, 12)), JSON.stringify(f));
  check("m5: the two versions show their own content (POI label differs)", JSON.stringify(lt) !== JSON.stringify(lt1), `${JSON.stringify(lt)} vs ${JSON.stringify(lt1)}`);
  await evalJs(`document.querySelector("#build-info .build-line").click()`); await sleep(200);
  await shot("m5-version-picker");
  const menu = await evalJs(`({ open: !document.getElementById("scene-menu").classList.contains("hidden"), links: [...document.querySelectorAll("#scene-menu a")].map((a) => a.getAttribute("href")) })`);
  check("m5: picker lists scenes and every version", menu.open && entry.versions.every((v) => menu.links.includes(`?scene=${VENUE}&v=${v.version}`)), JSON.stringify(menu));
  const href = `?scene=${VENUE}&v=${entry.active}`;
  await evalJs(`document.querySelector('#scene-menu a[href="${href}"]').click()`);
  await sleep(500);
  st = await waitLoaded(new URL(href, BASE).href);
  await sleep(800);
  await waitFor(`!document.getElementById("build-info").classList.contains("hidden")`, 30000);
  const sw = { search: await evalJs(`location.search`), footer: await footer() };
  check("m5: choosing a version in the picker switches to it (full page load)", sw.search === href && sw.footer.text.includes(`v${entry.active} · ${active.contentHash.slice(0, 12)}`), JSON.stringify(sw));
  // refresh keeps the version
  await send("Page.reload", {}); await sleep(500);
  await waitFor(`!document.getElementById("build-info").classList.contains("hidden")`, 30000);
  const rf = await footer();
  check("m5: refresh keeps the same version", rf.text.includes(`v${entry.active} · ${active.contentHash.slice(0, 12)}`), rf.text);
  check("m5: no console errors on versioned loads", consoleErrors(true).length === 0, JSON.stringify(consoleErrors(true)));
  // actionable failures
  let e = await openError(`${BASE}?scene=${VENUE}&v=99`);
  check("m5: unknown version shows the published versions", e.shown && e.code === "unknown-version" && e.title === "Published versions:" && e.links.length === entry.versions.length, JSON.stringify(e));
  await shot("m5-unknown-version");
  e = await openError(`${BASE}?scene=${VENUE}&v=abc`);
  check("m5: malformed version is refused with the version list", e.shown && e.code === "invalid-version", JSON.stringify(e));
  e = await openError(`${BASE}?scene=no-such-venue`);
  check("m5: unknown scene lists the published scenes", e.shown && e.code === "unknown-scene" && e.links.length === index.scenes.length, JSON.stringify(e));
  await send("Fetch.enable", { patterns: [{ urlPattern: `*${VENUE}/v${entry.active}/build.json*` }] });
  fetchOverride = (p) => send("Fetch.fulfillRequest", { requestId: p.requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(JSON.stringify({ venue: VENUE, sceneVersion: entry.active, contentHash: "0".repeat(64), files: [] })).toString("base64") });
  e = await openError(`${BASE}?scene=${VENUE}`);
  check("m5: a package that does not match the index is refused with a retry", e.shown && e.code === "hash-mismatch" && e.retry, JSON.stringify(e));
  await shot("m5-hash-mismatch");
  fetchOverride = null; // the default handler answers 404: a listed but missing package file
  e = await openError(`${BASE}?scene=${VENUE}`);
  check("m5: a missing package file offers retry and the other versions", e.shown && e.code === "package-incomplete" && e.retry && e.links.length === entry.versions.length - 1, JSON.stringify(e));
  await send("Fetch.disable");
  await send("Fetch.enable", { patterns: [{ urlPattern: "*.spz*" }] });
  e = await openError(`${BASE}?scene=${VENUE}`);
  check("m5: a splat that cannot be downloaded is an actionable error", e.shown && e.code === "splat-failed" && e.retry, JSON.stringify(e));
  await send("Fetch.disable");
  // phone: mobile splat and the AR handoff link
  await send("Emulation.setUserAgentOverride", { userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1" });
  await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 });
  await send("Emulation.setEmitTouchEventsForMouse", { enabled: true, configuration: "mobile" });
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  st = await open(`${BASE}?scene=${VENUE}&debug`);
  const mreq = await splatRequests();
  check("m5: emulated iPhone selects the mobile splat of the active version", st.loaded && mreq.length === 1 && mreq[0] === `v${entry.active}/splat-mobile.spz`, JSON.stringify(mreq));
  await evalJs(`document.getElementById("search-input").focus()`);
  await type("whiteboard"); await sleep(250); await key("Enter");
  await waitFor(`!window.namma.spatial.flyTo.active`, 4000); await sleep(300);
  const ar = await evalJs(`(() => { const a = document.querySelector("#info-card .ar-link"); return { href: a?.getAttribute("href"), note: document.querySelector("#info-card .ar-note")?.textContent,
    overflowX: document.documentElement.scrollWidth > innerWidth, footer: document.getElementById("build-info").getBoundingClientRect().toJSON(), search: document.getElementById("search").getBoundingClientRect().toJSON() }; })()`);
  const want = `nammacapture://navigate?scene=${VENUE}&poi=main-whiteboard&v=${entry.active}&hash=${active.contentHash}`;
  check("m5: iPhone POI card offers Navigate in AR pinned to this version", ar.href === want, JSON.stringify(ar.href));
  check("m5: missing AR metadata is stated on the card", /no AR data/.test(ar.note ?? ""), ar.note);
  check("m5: phone layout: footer below search, no horizontal overflow", !ar.overflowX && ar.footer.top >= ar.search.bottom, JSON.stringify({ f: ar.footer, s: ar.search }));
  await shot("m5-mobile-ar-card");
  st = await open(`${BASE}?scene=demo&debug`);
  await evalJs(`document.getElementById("search-input").focus()`);
  await type("red box"); await sleep(250); await key("Enter");
  await waitFor(`!window.namma.spatial.flyTo.active`, 4000); await sleep(300);
  const legacyAr = await evalJs(`({ card: !document.getElementById("info-card").classList.contains("hidden"), ar: !!document.querySelector("#info-card .ar-link") })`);
  check("m5: legacy scene on iPhone: no AR link (no package to install)", st.loaded && legacyAr.card && !legacyAr.ar, JSON.stringify(legacyAr));
  await send("Emulation.clearDeviceMetricsOverride");
  await send("Emulation.setTouchEmulationEnabled", { enabled: false });
  await send("Emulation.setUserAgentOverride", { userAgent: "" });
}

// M6-A: scene.json verification on an insecure (plain-http, non-localhost) origin, where crypto.subtle is absent.
async function insecure() {
  const local = BASE.replace("//namma-hotspot.test:", "//127.0.0.1:"); // Node cannot resolve the mapped host
  check("m6: the page origin is a made-up LAN host (not localhost)", BASE.includes("//namma-hotspot.test:"), BASE);
  const index = await (await fetch(`${local}scenes/index.json`)).json();
  const entry = index.scenes.find((s) => s.name === VENUE);
  if (!entry) { check("m6: venue in the served index", false, VENUE); return; }
  let st = await open(`${BASE}?scene=${VENUE}&debug`);
  const ctx = await evalJs(`({ secure: window.isSecureContext, subtle: typeof globalThis.crypto?.subtle, verified: window.namma?.verified ?? null, version: window.namma?.resolved?.version })`);
  check("m6: insecure context really has no WebCrypto", ctx.secure === false && ctx.subtle === "undefined", JSON.stringify(ctx));
  check("m6: intact package loads and scene.json was verified with the JavaScript SHA-256", st.loaded && !st.error && ctx.verified?.sceneJson === true && ctx.verified?.method === "js" && ctx.version === entry.active, JSON.stringify({ st, ctx }));
  await shot("m6-insecure-loaded");
  const sceneUrl = `${local}scenes/${VENUE}/v${entry.active}/scene.json`;
  const original = await (await fetch(sceneUrl)).text();
  const tampered = original.replace(/"yaw":\s*(-?[0-9.]+)/, (m, v) => m.replace(v, String(Number(v) + 1)));
  check("m6: tampered copy differs from the served scene.json", tampered !== original && tampered.length > 10, `${original.length} bytes`);
  await send("Fetch.enable", { patterns: [{ urlPattern: `*${VENUE}/v${entry.active}/scene.json*` }] });
  fetchOverride = (p) => send("Fetch.fulfillRequest", { requestId: p.requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(tampered).toString("base64") });
  let e = await openError(`${BASE}?scene=${VENUE}`);
  check("m6: tampered scene.json is refused on the insecure origin (not skipped)", e.shown && e.code === "hash-mismatch" && /scene\.json does not match/.test(e.msg) && e.retry, JSON.stringify(e));
  await shot("m6-insecure-tampered");
  await send("Fetch.disable");
  const build = await (await fetch(`${local}scenes/${VENUE}/v${entry.active}/build.json`)).json();
  const unlisted = { ...build, files: build.files.filter((f) => f.path !== "scene.json") };
  await send("Fetch.enable", { patterns: [{ urlPattern: `*${VENUE}/v${entry.active}/build.json*` }] });
  fetchOverride = (p) => send("Fetch.fulfillRequest", { requestId: p.requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(JSON.stringify(unlisted)).toString("base64") });
  e = await openError(`${BASE}?scene=${VENUE}`);
  check("m6: a build.json without a scene.json checksum is refused", e.shown && e.code === "hash-mismatch" && /does not list a checksum/.test(e.msg), JSON.stringify(e));
  await send("Fetch.disable");
  fetchOverride = null;
  // control: the same server through 127.0.0.1 is a secure context and uses WebCrypto
  st = await open(`${local}?scene=${VENUE}&debug`);
  const c2 = await evalJs(`({ secure: window.isSecureContext, verified: window.namma?.verified ?? null })`);
  check("m6: control on a secure origin verifies with WebCrypto", st.loaded && c2.secure === true && c2.verified?.method === "webcrypto", JSON.stringify(c2));
  const errs = consoleErrors(true).filter((x) => !/hash-mismatch|does not match|does not list|Failed to load resource/.test(String(x)));
  check("m6: no unexpected console errors", errs.length === 0, JSON.stringify(errs));
}

// M7: floor-following, the step rule and height-aware routes on a scene with height.png and a stair area.
async function m7() {
  const st = await open(`${BASE}?scene=${VENUE}&debug`);
  check("m7: height scene loads", st.loaded && !st.error, JSON.stringify(st));
  if (!st.loaded) return;
  const h0 = await evalJs(`(() => { const n = window.namma, p = n.player; return { heights: !!n.grid.heightValues, floor: n.grid.floorAt(p.x, p.z), y: p.y, eye: p.eyeHeight, stairs: [...n.grid.stairs].reduce((a, v) => a + v, 0) }; })()`);
  check("m7: height.png and the stair area are loaded; the eye sits on the local floor", h0.heights && h0.stairs > 0 && Math.abs(h0.y - (h0.floor + h0.eye)) < 0.02 && h0.eye >= 1.2 && h0.eye <= 1.7, JSON.stringify(h0));
  const ids = await evalJs(`[...window.namma.spatial.resolved.values()].map((r) => ({ id: r.poi.id, a: r.approach }))`);
  const stage = ids.find((r) => r.id === "stage");
  check("m7: the platform POI is reachable through the stair area (height-aware approach)", !!stage?.a, JSON.stringify(ids));
  if (!stage?.a) return;
  await evalJs(`window.namma.spatial.select("stage", false)`); await sleep(150);
  await evalJs(`document.querySelector('#info-card [data-act="go"]').click()`); await sleep(400);
  const ribbon = await evalJs(`(() => { let lo = Infinity, hi = -Infinity, n = 0; window.namma.scene.traverse((o) => { if (o.isMesh && o.renderOrder === 9 && o.geometry?.type === "BufferGeometry" && o.geometry.attributes?.position) {
    const a = o.geometry.attributes.position.array; for (let i = 1; i < a.length; i += 3) { lo = Math.min(lo, a[i]); hi = Math.max(hi, a[i]); n++; } } }); return { lo, hi, n, state: window.namma.spatial.nav.snapshot.state }; })()`);
  check("m7: the route ribbon follows the floor from ground (y ~ 0) up onto the platform (y ~ 0.45)", ribbon.state === "active" && ribbon.lo < 0.06 && ribbon.hi > 0.4 && ribbon.hi < 0.55, JSON.stringify(ribbon));
  await evalJs(`Object.assign(window.namma.player, { yaw: -Math.PI / 2 - 0.15, pitch: -0.3 })`); await sleep(700);
  await shot("m7-route-up-the-stairs");
  await evalJs(`document.querySelector('#nav-hud [data-act="walk"]').click()`);
  const samples = [];
  let state = "active";
  const t0 = Date.now();
  while (Date.now() - t0 < 40000) {
    await sleep(150);
    samples.push(await evalJs(`(() => { const p = window.namma.player, g = window.namma.grid; return { ok: g.isWalkable(p.x, p.z), floor: g.floorAt(p.x, p.z), y: p.y, eye: p.eyeHeight }; })()`));
    state = await navState();
    if (state !== "active" && state !== "recalculating") break;
  }
  const end = samples.at(-1);
  const maxLag = Math.max(...samples.map((q) => Math.abs(q.y - (q.floor + q.eye))));
  check("m7: walk-me-there climbs the stairs and arrives on the platform at floor + eye height", state === "arrived" && samples.every((q) => q.ok) && end.floor > 0.4 && Math.abs(end.y - (end.floor + end.eye)) < 0.03,
    `state ${state}, ${samples.length} samples, end floor ${end?.floor?.toFixed(3)} y ${end?.y?.toFixed(3)}, max floor-follow lag ${maxLag.toFixed(3)} m`);
  await evalJs(`Object.assign(window.namma.player, { yaw: Math.PI / 2 + 0.2, pitch: -0.45 })`); await sleep(700);
  await shot("m7-arrived-on-platform");
  await evalJs(`document.querySelector('#nav-hud [data-act="end"]').click()`); await sleep(200);
  // the step rule in manual movement: switch the stair area off in the page, stand on the ground before the first
  // riser facing +x, hold W: resolveMove must stop at the riser; with the stair area back, the same walk climbs it
  const riser = await evalJs(`(() => { const g = window.namma.grid, m = g.meta, r = Math.floor(m.height / 2);
    for (let c = 1; c < m.width; c++) { const i = r * m.width + c; if (g.walkable[i] && g.walkable[i - 1] && g.heightValues[i] - g.heightValues[i - 1] >= 6) return { x: m.originX + c * m.cellSize, z: m.originZ + (r + 0.5) * m.cellSize }; }
    return null; })()`);
  if (riser) {
    const tryClimb = async (stairsOn) => {
      await evalJs(`(() => { const n = window.namma, g = n.grid; if (!window.__stairs) window.__stairs = g.stairs.slice(); g.stairs.set(${stairsOn} ? window.__stairs : new Uint8Array(g.stairs.length));
        Object.assign(n.player, { x: ${riser.x - 0.6}, z: ${riser.z}, yaw: -Math.PI / 2, pitch: 0, target: null, vx: 0, vz: 0 }); n.player.y = g.floorAt(n.player.x, n.player.z) + n.player.eyeHeight; return true; })()`);
      await keyDown("KeyW"); await sleep(1800); await keyUp("KeyW"); await sleep(300);
      return evalJs(`(() => { const p = window.namma.player; return { x: p.x, floor: window.namma.grid.floorAt(p.x, p.z) }; })()`);
    };
    const blocked = await tryClimb(false);
    const climbed = await tryClimb(true);
    check("m7: manual movement stops at a 0.15 m riser without a stair area and climbs it with one", blocked.x < riser.x && blocked.floor < 0.05 && climbed.x > riser.x + 0.3 && climbed.floor > 0.1,
      `riser at x ${riser.x.toFixed(3)}; stairs off: x ${blocked.x.toFixed(3)} floor ${blocked.floor.toFixed(3)}; stairs on: x ${climbed.x.toFixed(3)} floor ${climbed.floor.toFixed(3)}`);
    await shot("m7-manual-climb");
  } else {
    check("m7: a riser exists on the middle row", false, "none found");
  }
  const errs = consoleErrors(true);
  check("m7: no console errors", errs.length === 0, JSON.stringify(errs));
}

async function main() {
  let ver;
  for (let i = 0; i < 60 && !ver; i++) { try { ver = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json(); } catch { await sleep(250); } }
  if (!ver) throw new Error("browser did not start its DevTools endpoint");
  console.log("browser:", ver.Browser, "mode:", mode, "base:", BASE);
  const target = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: "PUT" })).json();
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && pending.has(msg.id)) { const p = pending.get(msg.id); pending.delete(msg.id); msg.error ? p.rej(new Error(JSON.stringify(msg.error))) : p.res(msg.result); }
    else if (msg.method === "Fetch.requestPaused") (fetchOverride?.(msg.params) ?? send("Fetch.fulfillRequest", { requestId: msg.params.requestId, responseCode: 404, body: "" })).catch(() => {});
    else if (msg.method) events.push(msg);
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable"); await send("Network.enable");
  // test-only instrumentation: remember every splat URL the page hands to fetch, XHR or a worker
  await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
    const seen = (window.__splatUrls = []); const re = /[^\\s"']*\\.(spz|ply)\\b/;
    const note = (v, depth = 0) => { try {
      if (typeof v === "string") { const m = re.exec(v); if (m) seen.push(m[0]); }
      else if (v instanceof URL || v instanceof Request) note(String(v.url ?? v));
      else if (v && typeof v === "object" && depth < 3) for (const k of Object.keys(v)) note(v[k], depth + 1);
    } catch {} };
    const f = window.fetch; window.fetch = function (i, o) { note(i); return f.apply(this, arguments); };
    const x = XMLHttpRequest.prototype.open; XMLHttpRequest.prototype.open = function (m, u) { note(u); return x.apply(this, arguments); };
    const pm = Worker.prototype.postMessage; Worker.prototype.postMessage = function (d) { note(d); return pm.apply(this, arguments); };
  })();` });

  if (mode === "editor") {
    await editor();
  } else if (mode === "m5") {
    await m5();
  } else if (mode === "m6-insecure") {
    await insecure();
  } else if (mode === "m7") {
    await m7();
  } else if (mode === "round-2") {
    const st = await open(`${BASE}?debug`);
    const splats = await splatRequests();
    check("default URL loads the Round 2 bedroom package", st.loaded && splats.includes("v5/splat.spz"), JSON.stringify(splats));
    await walkthrough("bedroom");
    const errs = consoleErrors();
    check("walkthrough: no browser console errors", errs.length === 0, JSON.stringify(errs));
    await navigation("bedroom", "wardrob", "Wardrobe");
    await mobile();
    await prodHasNoEditor("bedroom");
  } else {
    for (const s of ["demo", "bedroom"]) await walkthrough(s);
    const errsBefore = consoleErrors();
    check("walkthrough: no browser console errors", errsBefore.length === 0, JSON.stringify(errsBefore));
    await navigation("demo", "red box", "Red box");
    await navigation("bedroom", "wardrob", "Wardrobe"); // misspelt on purpose; contains movement letters a/d
    await missingMetadata();
    await mobile();
    await prodHasNoEditor();
  }
  writeFileSync(`${out}/results.json`, JSON.stringify(results, null, 1));
  const failed = results.filter((r) => !r.ok).length;
  console.log(`\n${results.length - failed} passed, ${failed} failed`);
}

main().catch((e) => { console.error("SMOKE ERROR", e.message, e.cause ?? "", e.stack?.split("\n")[1] ?? ""); process.exitCode = 2; }).finally(() => { try { ws?.close(); } catch {} proc.kill(); });
