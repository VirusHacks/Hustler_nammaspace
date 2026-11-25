// Room/zone outlines on the floor (D-ROOM polygons). Semantic overlay only: never an obstacle. Outlines show when
// the Rooms view is on; the selected room is filled.
import * as THREE from "three";

/** @typedef {{ id: string, label: string, polygon: [number, number][] }} RoomArea */

const Y = 0.02;

/** @param {RoomArea[]} rooms */
export function createRoomView(rooms) {
  const group = new THREE.Group();
  group.visible = false;
  const lineMat = new THREE.LineBasicMaterial({ color: 0xffc857, transparent: true, opacity: 0.9, depthTest: false });
  const fillMat = new THREE.MeshBasicMaterial({ color: 0xffc857, transparent: true, opacity: 0.16, depthTest: false, side: THREE.DoubleSide });
  /** @type {Map<string, { line: THREE.LineLoop, fill: THREE.Mesh }>} */
  const byId = new Map();
  for (const r of rooms) {
    const pts = r.polygon.map(([x, z]) => new THREE.Vector3(x, Y, z));
    const line = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(pts), lineMat);
    line.renderOrder = 8;
    const shape = new THREE.Shape(r.polygon.map(([x, z]) => new THREE.Vector2(x, -z)));
    const fill = new THREE.Mesh(new THREE.ShapeGeometry(shape), fillMat);
    fill.rotation.x = -Math.PI / 2; // shape (x, -z) in its plane -> world (x, z)
    fill.position.y = Y;
    fill.renderOrder = 7;
    fill.visible = false;
    group.add(line, fill);
    byId.set(r.id, { line, fill });
  }
  let outlines = false;
  /** @type {string | null} */
  let selected = null;
  const refresh = () => {
    group.visible = outlines || selected !== null;
    for (const [id, o] of byId) {
      o.line.visible = outlines || id === selected;
      o.fill.visible = id === selected;
    }
  };
  return {
    group,
    get outlines() { return outlines; },
    /** @param {boolean} on */
    setOutlines(on) { outlines = on; refresh(); },
    /** @param {string | null} id */
    select(id) { selected = id && byId.has(id) ? id : null; refresh(); },
    dispose() {
      for (const o of byId.values()) { o.line.geometry.dispose(); o.fill.geometry.dispose(); }
      lineMat.dispose(); fillMat.dispose();
    },
  };
}
