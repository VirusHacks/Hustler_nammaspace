// Outline mode: the structural layout (walls, objects) drawn over the photoreal splat; objects are clickable.
import * as THREE from "three";

export function layoutToBoxes(layout) {
  const walls = layout.walls.map((w) => {
    const [x0, z0, x1, z1] = w.rect;
    return { id: w.id, kind: "wall", center: [(x0 + x1) / 2, w.height / 2, (z0 + z1) / 2], size: [x1 - x0, w.height, z1 - z0], yaw: 0 };
  });
  const objects = layout.objects.map((o) => ({
    id: o.id, kind: "object", center: [o.center[0], o.height / 2, o.center[1]], size: [o.size[0], o.height, o.size[1]], yaw: o.yaw,
  }));
  return [...walls, ...objects];
}

export const describeObject = (o) =>
  `${o.label || `Object ${o.id}`} · ${o.size[0].toFixed(1)} × ${o.size[1].toFixed(1)} m · ${o.height.toFixed(1)} m tall`;

// Floor footprint (x, z) of an oriented box. three.js yaw turns local +X to (cos, −sin) and local +Z to (sin, cos).
export function objectCorners({ center: [cx, cz], size: [w, d], yaw }) {
  const [ux, uz, vx, vz] = [Math.cos(yaw), -Math.sin(yaw), Math.sin(yaw), Math.cos(yaw)];
  return [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => [
    cx + (a * w * ux + b * d * vx) / 2,
    cz + (a * w * uz + b * d * vz) / 2,
  ]);
}

export async function loadLayout(meta, baseUrl) {
  const res = await fetch(baseUrl + meta.url);
  if (!res.ok) throw new Error(`layout.json missing (${res.status})`);
  return res.json();
}

export function createLayoutView(layout) {
  const group = new THREE.Group();
  group.visible = false;
  const unit = new THREE.BoxGeometry(1, 1, 1);
  const unitEdges = new THREE.EdgesGeometry(unit);
  const wallMat = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.12, depthWrite: false });
  const objectMat = new THREE.MeshBasicMaterial({ color: 0x4f9cf9, transparent: true, opacity: 0.18, depthWrite: false });
  const edgeMat = new THREE.LineBasicMaterial({ color: 0x4f9cf9, transparent: true, opacity: 0.95 });
  const byId = new Map(layout.objects.map((o) => [o.id, o]));
  const pickables = [];
  for (const b of layoutToBoxes(layout)) {
    const place = (obj, order) => {
      obj.position.set(...b.center);
      obj.scale.set(...b.size);
      obj.rotation.y = b.yaw;
      obj.renderOrder = order;
      group.add(obj);
      return obj;
    };
    const mesh = place(new THREE.Mesh(unit, b.kind === "wall" ? wallMat : objectMat), 5);
    if (b.kind === "object") {
      place(new THREE.LineSegments(unitEdges, edgeMat), 6); // walls skip edges: their merged rects would show seams
      mesh.userData.object = byId.get(b.id);
      pickables.push(mesh);
    }
  }
  return {
    group,
    get visible() {
      return group.visible;
    },
    setVisible(v) {
      group.visible = v;
    },
    pick(raycaster) {
      if (!group.visible) return null;
      const hit = raycaster.intersectObjects(pickables, false)[0];
      return hit ? hit.object.userData.object : null;
    },
  };
}
