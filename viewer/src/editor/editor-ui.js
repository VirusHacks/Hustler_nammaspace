// ?edit: local spatial annotation editor (development only; loaded by main.js under import.meta.env.DEV, saved by
// the dev-only plugin in save-server.js). Edits POIs and rooms/zones (pois.manual.json) and spatial edits
// (edits.json) in the scene's own coordinates. Spatial edits are recorded for the grid stage: the navigation grid
// (grid.png) does not change until the scene is rebuilt, and the panel says so.
import * as THREE from "three";
import { polygonProblem } from "../core/contracts.js";
import { addEdit, addPoi, addRoom, createDoc, deletePoi, merged, rectFrom, removeEdit, serialize, setFields, validate } from "./editor-state.js";

/** @typedef {import("./editor-state.js").EditorDoc} EditorDoc */
/** @typedef {"select" | "add-poi" | "move" | "room" | "zone" | "blocker-line" | "blocker-rect" | "clear" | "stairs"} Tool */

const API = "/__namma/editor";
const TOOLS = /** @type {[Tool, string][]} */ ([["select", "Select"], ["add-poi", "Add place"], ["room", "Draw room"], ["zone", "Draw zone"],
  ["blocker-line", "Blocker line"], ["blocker-rect", "Blocker rect"], ["clear", "Clear rect"], ["stairs", "Stair area"]]);
const HINT = /** @type {Record<Tool, string>} */ ({
  select: "Click a label to select it. Drag to look as usual.",
  "add-poi": "Click the floor where the new place is.",
  move: "Click the floor to move the selected place there.",
  room: "Click the floor to add corners (3 or more). Enter or Finish closes it; Backspace undoes; Esc cancels.",
  zone: "Click the floor to add corners (3 or more). Enter or Finish closes it; Backspace undoes; Esc cancels.",
  "blocker-line": "Click the line's start, then its end.",
  "blocker-rect": "Click one corner, then the opposite corner.",
  clear: "Click one corner, then the opposite corner.",
  stairs: "Click one corner, then the opposite corner.",
});
const COLORS = { blockers: 0xe5484d, clears: 0x50c878, stairs: 0xffc857, draft: 0xffffff };

/** @param {string} s */
const esc = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c] ?? c);

/**
 * @param {object} o
 * @param {string} o.sceneName
 * @param {any} o.cfg
 * @param {any} o.annotations from loadSceneAnnotations
 * @param {any} o.spatial from createSpatial
 * @param {THREE.Scene} o.scene
 * @param {THREE.PerspectiveCamera} o.camera
 * @param {any} o.player
 * @param {{ toast: (m: string, ms?: number) => void }} o.hud
 * @param {() => void} o.invalidate
 */
export async function startEditor({ sceneName, annotations, spatial, scene, camera, player, hud, invalidate }) {
  const root = /** @type {HTMLElement} */ (document.getElementById("editor"));
  root.classList.remove("hidden");
  root.setAttribute("aria-label", "Scene editor");
  root.addEventListener("pointerdown", (e) => e.stopPropagation());

  /** @type {Record<string, string>} */
  let hashes = {};
  let saveEnabled = false;
  /** @type {EditorDoc} */
  let doc = createDoc(annotations.generated, annotations.manual, annotations.edits);
  let declared = annotations.declared;
  try {
    const res = await fetch(`${API}/files?scene=${encodeURIComponent(sceneName)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const info = await res.json();
    doc = createDoc(info.generated, info.files["pois.manual.json"].content, info.files["edits.json"].content ?? { version: 1 });
    hashes = { "pois.manual.json": info.files["pois.manual.json"].hash, "edits.json": info.files["edits.json"].hash };
    declared = info.declared;
    saveEnabled = true;
  } catch {
    saveEnabled = false; // e.g. `npm run dev` without --mode edit: the panel works, saving is unavailable
  }
  let saved = { manual: serialize(doc.manual), edits: serialize(doc.edits) };

  /** @type {Tool} */ let tool = "select";
  /** @type {[number, number][]} */ let draft = [];
  /** @type {{ kind: "error" | "ok" | "info", text: string } | null} */ let message = null;
  let lastSelected = /** @type {string | null} */ (null);

  // --- 3D overlay for spatial edits and the shape being drawn -------------------------------------------------
  const group = new THREE.Group();
  group.renderOrder = 11;
  scene.add(group);
  /** @param {THREE.Vector3[]} pts @param {number} color @param {boolean} loop */
  function line(pts, color, loop) {
    const g = new THREE.BufferGeometry().setFromPoints(pts);
    const m = new THREE.LineBasicMaterial({ color, depthTest: false, transparent: true, opacity: 0.95 });
    const l = loop ? new THREE.LineLoop(g, m) : new THREE.Line(g, m);
    l.renderOrder = 11;
    group.add(l);
  }
  /** @param {number[]} r */
  const rectPts = (r) => [[r[0], r[1]], [r[2], r[1]], [r[2], r[3]], [r[0], r[3]]].map(([x, z]) => new THREE.Vector3(x, 0.03, z));
  function drawOverlay() {
    for (const c of [...group.children]) {
      group.remove(c);
      const any = /** @type {any} */ (c);
      any.geometry?.dispose();
      any.material?.dispose();
    }
    for (const kind of /** @type {const} */ (["blockers", "clears", "stairs"])) {
      for (const it of doc.edits[kind] ?? []) {
        if (it.rect) line(rectPts(it.rect), COLORS[kind], true);
        else line(it.line.map((/** @type {[number, number]} */ [x, z]) => new THREE.Vector3(x, 0.03, z)), COLORS[kind], false);
      }
    }
    if (draft.length) {
      const pts = draft.map(([x, z]) => new THREE.Vector3(x, 0.035, z));
      if (tool === "room" || tool === "zone") line(pts, COLORS.draft, false);
      for (const p of pts) {
        const g = new THREE.RingGeometry(0.04, 0.07, 16);
        const m = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color: COLORS.draft, depthTest: false, side: THREE.DoubleSide }));
        m.rotation.x = -Math.PI / 2;
        m.position.copy(p);
        m.renderOrder = 12;
        group.add(m);
      }
    }
    invalidate();
  }

  // --- state changes ---------------------------------------------------------------------------------------
  const dirty = () => serialize(doc.manual) !== saved.manual || serialize(doc.edits) !== saved.edits;
  /** @param {EditorDoc} next */
  function commit(next) {
    const problems = validate(next);
    if (problems.length) { message = { kind: "error", text: problems[0] }; render(); return false; }
    doc = next;
    message = null;
    spatial.setPois(merged(doc));
    drawOverlay();
    render();
    return true;
  }
  /** @param {Tool} t */
  function setTool(t) {
    tool = t;
    draft = [];
    if (t === "move" && !spatial.selected) { tool = "select"; message = { kind: "info", text: "Select a place first" }; }
    drawOverlay();
    render();
  }
  function finishPolygon() {
    const kind = tool === "zone" ? "zone" : "room";
    const why = polygonProblem(draft);
    if (why) { message = { kind: "error", text: `Room outline: ${why}` }; render(); return; }
    const label = kind === "room" ? "New room" : "New zone";
    try {
      const { doc: next, id } = addRoom(doc, label, kind, draft);
      draft = [];
      if (commit(next)) { tool = "select"; spatial.select(id, false); lastSelected = id; render(); focusLabel(); }
    } catch (e) {
      message = { kind: "error", text: /** @type {Error} */ (e).message };
      render();
    }
  }
  const focusLabel = () => /** @type {HTMLInputElement | null} */ (root.querySelector("#ed-label"))?.select();

  /** @param {number} x @param {number} z */
  function consumeClick(x, z) {
    if (tool === "select") return false;
    const p = /** @type {[number, number]} */ ([Math.round(x * 1000) / 1000, Math.round(z * 1000) / 1000]);
    try {
      if (tool === "add-poi") {
        const { doc: next, id } = addPoi(doc, { label: "New place", position: [p[0], 1.0, p[1]] });
        if (commit(next)) { setTool("select"); spatial.select(id, false); lastSelected = id; render(); focusLabel(); }
      } else if (tool === "move") {
        const id = spatial.selected;
        const cur = spatial.pois.find((/** @type {any} */ q) => q.id === id);
        if (id && cur) commit(setFields(doc, id, { position: [p[0], cur.position[1], p[1]] }));
        setTool("select");
      } else if (tool === "room" || tool === "zone") {
        draft.push(p);
        drawOverlay();
        render();
      } else {
        draft.push(p);
        if (draft.length === 2) {
          const [a, b] = draft;
          const next = tool === "blocker-line" ? addEdit(doc, "blockers", { line: [a, b], width: 0.1 })
            : addEdit(doc, tool === "blocker-rect" ? "blockers" : tool === "clear" ? "clears" : "stairs", { rect: rectFrom(a, b) });
          draft = [];
          commit(next);
        } else drawOverlay();
        render();
      }
    } catch (e) {
      draft = [];
      message = { kind: "error", text: /** @type {Error} */ (e).message };
      drawOverlay();
      render();
    }
    return true;
  }

  async function save() {
    const problems = validate(doc);
    if (problems.length) { message = { kind: "error", text: problems[0] }; render(); return; }
    if (!saveEnabled) { message = { kind: "error", text: "Saving needs the development editor: run npm run edit" }; render(); return; }
    const jobs = /** @type {[string, any, keyof typeof saved][]} */ ([["pois.manual.json", doc.manual, "manual"], ["edits.json", doc.edits, "edits"]]);
    for (const [file, content, key] of jobs) {
      if (serialize(content) === saved[key]) continue;
      if ((file === "pois.manual.json" && !declared.pois) || (file === "edits.json" && !declared.edits)) {
        message = { kind: "error", text: `scene.json does not declare ${file === "edits.json" ? '"edits"' : '"pois"'}` };
        render();
        return;
      }
      const res = await fetch(`${API}/save`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ scene: sceneName, file, content, baseHash: hashes[file] }) });
      const out = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
      if (!res.ok) { message = { kind: "error", text: `${file}: ${out.error}` }; render(); return; }
      hashes[file] = out.hash;
      saved = { ...saved, [key]: serialize(content) };
    }
    const spatialNote = (doc.edits.blockers?.length || doc.edits.clears?.length || doc.edits.stairs?.length)
      ? " Spatial edits take effect when the scene is rebuilt." : "";
    message = { kind: "ok", text: `Saved.${spatialNote}` };
    hud.toast("Editor changes saved");
    render();
  }

  // --- panel -------------------------------------------------------------------------------------------------
  function selectedForm() {
    const id = spatial.selected;
    const p = id ? spatial.pois.find((/** @type {any} */ q) => q.id === id) : null;
    if (!p) return `<p class="hint">No place selected.</p>`;
    const rooms = spatial.pois.filter((/** @type {any} */ q) => q.category === "room" || q.category === "zone");
    const isRoom = p.category === "room" || p.category === "zone";
    return `
      <p class="hint">Selected <b>${esc(p.id)}</b>${isRoom ? " (room/zone)" : ""}</p>
      <label>Name<input id="ed-label" value="${esc(p.label)}" maxlength="80" /></label>
      <label>Aliases (comma separated)<input id="ed-aliases" value="${esc((p.aliases ?? []).join(", "))}" /></label>
      <label>Category<input id="ed-category" value="${esc(p.category ?? "")}" ${isRoom ? "disabled" : ""} /></label>
      ${isRoom ? "" : `<label>Room<select id="ed-room"><option value="">None</option>${rooms.map((/** @type {any} */ r) => `<option value="${esc(r.id)}" ${p.room === r.id || p.room === r.label ? "selected" : ""}>${esc(r.label)}</option>`).join("")}</select></label>`}
      <label>Label height (m)<input id="ed-height" type="number" step="0.05" min="0" max="5" value="${p.position[1]}" /></label>
      <div class="row">
        <button type="button" data-act="move">Move</button>
        <button type="button" data-act="view">Set view from camera</button>
        <button type="button" data-act="delete">Delete</button>
      </div>`;
  }
  function editsList() {
    /** @type {string[]} */
    const items = [];
    for (const kind of /** @type {const} */ (["blockers", "clears", "stairs"])) {
      (doc.edits[kind] ?? []).forEach((/** @type {any} */ it, /** @type {number} */ i) => items.push(
        `<li><span>${kind === "blockers" ? (it.line ? "Blocker line" : "Blocker rect") : kind === "clears" ? "Clear rect" : "Stair area"} ${i + 1}</span>
         <button type="button" class="icon-btn" data-act="rm" data-kind="${kind}" data-i="${i}" aria-label="Remove">×</button></li>`));
    }
    return items.length ? `<ul class="list">${items.join("")}</ul>` : `<p class="hint">No spatial edits.</p>`;
  }
  function render() {
    const status = message ?? (dirty() ? { kind: "dirty", text: "Unsaved changes" } : { kind: "info", text: saveEnabled ? "All changes saved" : "Read-only: run npm run edit to save" });
    root.innerHTML = `
      <h2>Scene editor · ${esc(sceneName)}</h2>
      <div class="tools" role="toolbar" aria-label="Editor tools">
        ${TOOLS.map(([t, label]) => `<button type="button" data-tool="${t}" class="${tool === t ? "active" : ""}" aria-pressed="${tool === t}">${label}</button>`).join("")}
      </div>
      <p class="hint" id="ed-hint">${esc(HINT[tool])}</p>
      ${(tool === "room" || tool === "zone") ? `<div class="row"><button type="button" class="primary" data-act="finish" ${draft.length >= 3 ? "" : "disabled"}>Finish (${draft.length} corners)</button><button type="button" data-act="cancel">Cancel</button></div>` : ""}
      ${tool !== "select" && tool !== "room" && tool !== "zone" && draft.length ? `<div class="row"><button type="button" data-act="cancel">Cancel</button></div>` : ""}
      ${selectedForm()}
      <label>Spatial edits (edits.json)</label>
      ${editsList()}
      <p class="hint">Spatial edits are applied by the grid stage when the scene is rebuilt. Until then navigation uses the current grid.png, and unknown space is never made walkable.</p>
      <div class="row"><button type="button" class="primary" data-act="save" ${dirty() ? "" : "disabled"}>Save</button></div>
      <div class="status ${status.kind}" role="status">${esc(status.text)}</div>`;
  }
  root.addEventListener("click", (e) => {
    const b = /** @type {HTMLElement} */ (e.target).closest("button");
    if (!b) return;
    if (b.dataset.tool) return setTool(/** @type {Tool} */ (b.dataset.tool));
    const id = spatial.selected;
    switch (b.dataset.act) {
      case "finish": return finishPolygon();
      case "cancel": draft = []; tool = "select"; drawOverlay(); return render();
      case "save": return void save();
      case "move": return setTool("move");
      case "delete": if (id && commit(deletePoi(doc, id))) spatial.select(null, false); return render();
      case "view": {
        if (!id) return;
        const q = camera.quaternion;
        commit(setFields(doc, id, { view: { position: [round(player.x), round(player.y), round(player.z)], quaternion: [q.x, q.y, q.z, q.w].map((v) => Math.round(v * 1e6) / 1e6) } }));
        message = { kind: "info", text: "View pose set from the current camera" };
        return render();
      }
      case "rm": return void commit(removeEdit(doc, /** @type {any} */ (b.dataset.kind), Number(b.dataset.i)));
    }
  });
  root.addEventListener("change", (e) => {
    const t = /** @type {HTMLInputElement} */ (e.target);
    const id = spatial.selected;
    if (!id) return;
    const cur = spatial.pois.find((/** @type {any} */ q) => q.id === id);
    if (t.id === "ed-label") { if (t.value.trim()) commit(setFields(doc, id, { label: t.value.trim() })); else { message = { kind: "error", text: "A place needs a name" }; render(); } }
    if (t.id === "ed-aliases") commit(setFields(doc, id, { aliases: t.value.split(",").map((s) => s.trim()).filter(Boolean) }));
    if (t.id === "ed-category") commit(setFields(doc, id, { category: t.value.trim() || undefined }));
    if (t.id === "ed-room") commit(setFields(doc, id, { room: t.value || undefined }));
    if (t.id === "ed-height" && cur) {
      const y = Number(t.value);
      if (Number.isFinite(y) && y >= 0 && y <= 5) commit(setFields(doc, id, { position: [cur.position[0], y, cur.position[2]] }));
      else { message = { kind: "error", text: "Label height must be between 0 and 5 m" }; render(); }
    }
  });
  // Drawing keys (capture phase, so Escape cancels the drawing instead of closing cards).
  addEventListener("keydown", (e) => {
    if (/** @type {HTMLElement} */ (e.target).closest?.("#editor input, #editor select")) return;
    if (!draft.length && tool === "select") return;
    if (e.key === "Escape") { draft = []; tool = "select"; drawOverlay(); render(); e.stopImmediatePropagation(); }
    else if (e.key === "Enter" && (tool === "room" || tool === "zone")) { finishPolygon(); e.stopImmediatePropagation(); }
    else if (e.key === "Backspace" && draft.length) { draft.pop(); drawOverlay(); render(); e.stopImmediatePropagation(); e.preventDefault(); }
  }, true);
  addEventListener("beforeunload", (e) => { if (dirty()) e.preventDefault(); });
  setInterval(() => { // follow label/search selections made outside the panel
    if (spatial.selected !== lastSelected) { lastSelected = spatial.selected; render(); }
  }, 200);

  /** @param {number} v */
  function round(v) { return Math.round(v * 1000) / 1000; }

  drawOverlay();
  render();
  return {
    consumeClick,
    get active() { return tool !== "select"; },
    get doc() { return doc; },
    get dirty() { return dirty(); },
    save,
  };
}
