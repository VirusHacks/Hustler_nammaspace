// Route ribbon: a flat strip just above the floor along the validated smoothed route, direction chevrons, and a
// destination marker. An overlay in the existing scene frame; points carry their floor height (M7, 0 when flat).
// Drawn without depth testing like the existing walk-target ring, so the splat floor never hides it.
import * as THREE from "three";

/** @typedef {{ x: number, z: number, y?: number }} XZ */

const Y = 0.025; // m above the floor (no z-fighting with the floor splats)
const WIDTH = 0.22;
const COLOR = 0x4f9cf9;

/**
 * M7: resample a route every `step` metres and give every sample its floor height, so the ribbon follows ramps and
 * stairs instead of cutting through them. @param {XZ[]} pts @param {(x: number, z: number) => number} floorAt
 * @param {number} [step] @returns {XZ[]}
 */
export function floorFollowPoints(pts, floorAt, step = 0.1) {
  /** @type {XZ[]} */
  const out = [];
  for (let k = 0; k < pts.length; k++) {
    const b = pts[k];
    if (k > 0) {
      const a = pts[k - 1], len = Math.hypot(b.x - a.x, b.z - a.z), n = Math.max(1, Math.ceil(len / step));
      for (let i = 1; i < n; i++) {
        const x = a.x + ((b.x - a.x) * i) / n, z = a.z + ((b.z - a.z) * i) / n;
        out.push({ x, z, y: floorAt(x, z) });
      }
    }
    out.push({ x: b.x, z: b.z, y: floorAt(b.x, b.z) });
  }
  return out;
}

/**
 * Triangle strip vertices for a polyline ribbon (mitred joins, miter length capped).
 * @param {XZ[]} pts @param {number} width @returns {Float32Array} xyz triples, 2 per point
 */
export function ribbonVertices(pts, width) {
  const out = new Float32Array(pts.length * 6);
  const h = width / 2;
  for (let i = 0; i < pts.length; i++) {
    const a = pts[Math.max(0, i - 1)], b = pts[i], c = pts[Math.min(pts.length - 1, i + 1)];
    let d1x = b.x - a.x, d1z = b.z - a.z, d2x = c.x - b.x, d2z = c.z - b.z;
    const l1 = Math.hypot(d1x, d1z) || 1, l2 = Math.hypot(d2x, d2z) || 1;
    d1x /= l1; d1z /= l1; d2x /= l2; d2z /= l2;
    if (i === 0) { d1x = d2x; d1z = d2z; }
    if (i === pts.length - 1) { d2x = d1x; d2z = d1z; }
    let tx = d1x + d2x, tz = d1z + d2z;
    const tl = Math.hypot(tx, tz) || 1;
    tx /= tl; tz /= tl;
    const nx = -tz, nz = tx; // left normal
    const miter = Math.min(2.5, 1 / Math.max(0.4, nx * -d1z + nz * d1x));
    const y = (b.y ?? 0) + Y;
    out.set([b.x + nx * h * miter, y, b.z + nz * h * miter, b.x - nx * h * miter, y, b.z - nz * h * miter], i * 6);
  }
  return out;
}

export function createRouteView() {
  const group = new THREE.Group();
  group.renderOrder = 9;
  const ribbonMat = new THREE.MeshBasicMaterial({ color: COLOR, transparent: true, opacity: 0.55, depthTest: false, side: THREE.DoubleSide });
  const arrowMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.85, depthTest: false, side: THREE.DoubleSide });
  const destMat = new THREE.MeshBasicMaterial({ color: COLOR, transparent: true, opacity: 0.9, depthTest: false, side: THREE.DoubleSide });
  const beamMat = new THREE.MeshBasicMaterial({ color: COLOR, transparent: true, opacity: 0.25, depthTest: false });
  /** @type {THREE.BufferGeometry[]} */
  let geoms = [];

  function clear() {
    for (const child of [...group.children]) group.remove(child);
    for (const g of geoms) g.dispose();
    geoms = [];
  }

  /** @param {THREE.BufferGeometry} geom @param {THREE.Material} mat */
  function add(geom, mat) {
    geoms.push(geom);
    const m = new THREE.Mesh(geom, mat);
    m.renderOrder = 9;
    m.frustumCulled = false;
    group.add(m);
    return m;
  }

  return {
    group,
    /** Show a route (replaces the previous one). @param {XZ[]} pts */
    show(pts) {
      clear();
      if (pts.length < 2) return;
      const v = ribbonVertices(pts, WIDTH);
      const idx = [];
      for (let i = 0; i < pts.length - 1; i++) idx.push(2 * i, 2 * i + 1, 2 * i + 2, 2 * i + 1, 2 * i + 3, 2 * i + 2);
      const ribbon = new THREE.BufferGeometry();
      ribbon.setAttribute("position", new THREE.BufferAttribute(v, 3));
      ribbon.setIndex(idx);
      add(ribbon, ribbonMat);
      // Chevrons every 0.8 m pointing along the route.
      const chev = [];
      for (let k = 1; k < pts.length; k++) {
        const a = pts[k - 1], b = pts[k], len = Math.hypot(b.x - a.x, b.z - a.z);
        const dx = (b.x - a.x) / len, dz = (b.z - a.z) / len, nx = -dz, nz = dx;
        for (let s = 0.4; s < len - 0.2; s += 0.8) {
          const cx = a.x + dx * s, cz = a.z + dz * s;
          const cy = (a.y ?? 0) + ((b.y ?? 0) - (a.y ?? 0)) * (s / len) + Y + 0.002;
          chev.push(cx + dx * 0.07, cy, cz + dz * 0.07, cx - dx * 0.05 + nx * 0.07, cy, cz - dz * 0.05 + nz * 0.07,
            cx - dx * 0.05 - nx * 0.07, cy, cz - dz * 0.05 - nz * 0.07);
        }
      }
      if (chev.length) {
        const g = new THREE.BufferGeometry();
        g.setAttribute("position", new THREE.Float32BufferAttribute(chev, 3));
        add(g, arrowMat);
      }
      const end = pts[pts.length - 1];
      const ring = add(new THREE.RingGeometry(0.18, 0.26, 40), destMat);
      ring.rotation.x = -Math.PI / 2;
      ring.position.set(end.x, (end.y ?? 0) + Y + 0.004, end.z);
      const beam = add(new THREE.CylinderGeometry(0.04, 0.04, 1.6, 12, 1, true), beamMat);
      beam.position.set(end.x, (end.y ?? 0) + 0.8, end.z);
    },
    clear,
    dispose() {
      clear();
      ribbonMat.dispose(); arrowMat.dispose(); destMat.dispose(); beamMat.dispose();
    },
  };
}
