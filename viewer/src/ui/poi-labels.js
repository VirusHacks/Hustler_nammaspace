// Spatial POI and room labels: DOM buttons anchored to 3D positions through the existing camera (no second
// renderer). Labels behind the camera, too far away, hidden behind walls (2D line of sight over the walkability
// grid) or overlapping a nearer label are hidden. Click/tap selects.

/** @typedef {{ id: string, label: string, isRoom: boolean, pos: [number, number, number] }} LabelItem */
/** @typedef {{ x: number, y: number, depth: number }} Projected screen px + distance along the view */
/** @typedef {{ id: string, x: number, y: number, w: number, h: number, opacity: number }} Placement */

export const MAX_DIST = { poi: 9, room: 30 };

/**
 * Wall mask for label occlusion from layout.json walls (obstacles reaching >= 1.9 m, merged cell-aligned rects):
 * a cell is a wall when its centre lies inside a wall rect. Low furniture never hides a label.
 * @param {{ cellSize: number, originX: number, originZ: number, width: number, height: number }} meta
 * @param {{ rect: [number, number, number, number] }[]} walls
 * @returns {(x: number, z: number) => boolean} open test (true = no wall at this point)
 */
export function wallOpenTest(meta, walls) {
  const { width, height, cellSize: cs, originX, originZ } = meta;
  const mask = new Uint8Array(width * height);
  for (const { rect: [x0, z0, x1, z1] } of walls) {
    const c0 = Math.max(0, Math.ceil((x0 - originX) / cs - 0.5)), c1 = Math.min(width - 1, Math.floor((x1 - originX) / cs - 0.5));
    const r0 = Math.max(0, Math.ceil((z0 - originZ) / cs - 0.5)), r1 = Math.min(height - 1, Math.floor((z1 - originZ) / cs - 0.5));
    for (let r = r0; r <= r1; r++) for (let c = c0; c <= c1; c++) mask[r * width + c] = 1;
  }
  return (x, z) => {
    const c = Math.floor((x - originX) / cs), r = Math.floor((z - originZ) / cs);
    return c < 0 || r < 0 || c >= width || r >= height || mask[r * width + c] === 0;
  };
}

/**
 * Is (x, z) visible from (cx, cz) over the grid? Blocked cells within `allowNear` metres of the target are ignored
 * (an object label sits on furniture or a wall).
 * @param {(x: number, z: number) => boolean} isOpen walkable test (unknown/out of grid = blocked)
 * @param {number} cx @param {number} cz @param {number} x @param {number} z @param {number} [allowNear]
 */
export function gridLineOfSight(isOpen, cx, cz, x, z, allowNear = 0.9) {
  const d = Math.hypot(x - cx, z - cz);
  const steps = Math.ceil(d / 0.05);
  let blockedRun = 0;
  for (let i = 1; i < steps; i++) {
    const t = i / steps;
    if (d * (1 - t) < allowNear) break;
    if (!isOpen(cx + (x - cx) * t, cz + (z - cz) * t)) {
      if (++blockedRun >= 3) return false; // more than ~10 cm of solid: a wall, not noise
    } else blockedRun = 0;
  }
  return true;
}

/**
 * Decide which labels show and where (pure). Nearer labels win overlaps; rooms yield to objects.
 * @param {{ item: LabelItem, p: Projected | null, visible: boolean, w: number, h: number }[]} cands
 * @param {number} vw @param {number} vh
 * @returns {Placement[]}
 */
export function layoutLabels(cands, vw, vh) {
  const ok = cands.filter((c) => c.p && c.visible && c.p.depth > 0.2 && c.p.depth <= (c.item.isRoom ? MAX_DIST.room : MAX_DIST.poi)
    && c.p.x > -40 && c.p.x < vw + 40 && c.p.y > -20 && c.p.y < vh + 20);
  ok.sort((a, b) => Number(a.item.isRoom) - Number(b.item.isRoom) || /** @type {Projected} */ (a.p).depth - /** @type {Projected} */ (b.p).depth || a.item.id.localeCompare(b.item.id));
  /** @type {Placement[]} */
  const placed = [];
  for (const c of ok) {
    const p = /** @type {Projected} */ (c.p);
    const r = { id: c.item.id, x: p.x - c.w / 2, y: p.y - c.h, w: c.w, h: c.h, opacity: 1 };
    if (placed.some((q) => r.x < q.x + q.w + 4 && r.x + r.w + 4 > q.x && r.y < q.y + q.h + 2 && r.y + r.h + 2 > q.y)) continue;
    const far = c.item.isRoom ? MAX_DIST.room : MAX_DIST.poi;
    r.opacity = p.depth > far * 0.7 ? 0.55 : 1;
    placed.push(r);
  }
  return placed;
}

/**
 * @param {HTMLElement} root container
 * @param {object} o
 * @param {(id: string) => void} o.onSelect
 */
export function createPoiLabels(root, { onSelect }) {
  /** @type {Map<string, { item: LabelItem, el: HTMLButtonElement, w: number, h: number }>} */
  const els = new Map();
  let shown = true;
  /** @type {string | null} */
  let selected = null;

  return {
    /** Replace the label set (scene load, editor change). @param {LabelItem[]} items */
    setItems(items) {
      root.replaceChildren();
      els.clear();
      for (const item of items) {
        const el = document.createElement("button");
        el.type = "button";
        el.className = `poi-label${item.isRoom ? " room" : ""}`;
        el.textContent = item.label;
        el.setAttribute("aria-label", `${item.isRoom ? "Room" : "Place"}: ${item.label}`);
        el.dataset.id = item.id;
        el.addEventListener("click", (e) => { e.stopPropagation(); onSelect(item.id); });
        el.addEventListener("pointerdown", (e) => e.stopPropagation()); // never starts a look-drag or a walk
        root.appendChild(el);
        els.set(item.id, { item, el, w: 0, h: 0 });
      }
    },
    /** @param {boolean} on */
    setVisible(on) { shown = on; root.classList.toggle("hidden", !on); },
    get visible() { return shown; },
    /** @param {string | null} id */
    select(id) {
      selected = id;
      for (const [k, v] of els) v.el.classList.toggle("selected", k === id);
    },
    /**
     * Re-place labels for the current camera. Call after a render.
     * @param {(pos: [number, number, number]) => Projected | null} project
     * @param {(item: LabelItem) => boolean} visible occlusion test
     * @param {number} vw @param {number} vh
     */
    update(project, visible, vw, vh) {
      if (!shown) return;
      const cands = [];
      for (const v of els.values()) {
        if (!v.w) { // measure once, while laid out (the stylesheet hides labels until placed)
          v.el.style.visibility = "hidden";
          v.el.style.display = "block";
          v.w = v.el.offsetWidth || 90;
          v.h = v.el.offsetHeight || 26;
          v.el.style.display = "none";
          v.el.style.visibility = "";
        }
        const p = project(v.item.pos);
        cands.push({ item: v.item, p, visible: v.item.id === selected || (p ? visible(v.item) : false), w: v.w, h: v.h });
      }
      const placed = new Map(layoutLabels(cands, vw, vh).map((q) => [q.id, q]));
      for (const [id, v] of els) {
        const q = placed.get(id);
        if (!q) { v.el.style.display = "none"; continue; }
        v.el.style.display = "block"; // explicit: the stylesheet default for .poi-label is display: none
        v.el.style.transform = `translate(${Math.round(q.x)}px, ${Math.round(q.y)}px)`;
        v.el.style.opacity = String(q.opacity);
      }
    },
  };
}
