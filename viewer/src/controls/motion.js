// Walking feel: inertia, head bob, and the maths behind click/scroll-to-walk.

export function smoothVelocity(v, target, dt, accel = 10) {
  if (accel === Infinity) return { x: target.x, z: target.z };
  const k = 1 - Math.exp(-accel * dt);
  return { x: v.x + (target.x - v.x) * k, z: v.z + (target.z - v.z) * k };
}

export const headBob = (distance, amplitude = 0.02, stride = 0.75) =>
  amplitude * Math.sin((2 * Math.PI * distance) / stride);

// Where a (unit) view ray meets the floor plane y = 0, or null if it never does within maxDist.
export function floorPointFromRay(origin, dir, maxDist = 30) {
  if (dir.y > -1e-3) return null;
  const t = -origin.y / dir.y;
  if (t > maxDist) return null;
  return { x: origin.x + dir.x * t, z: origin.z + dir.z * t };
}

export function targetVector(pos, target, arrive = 0.15) {
  const dx = target.x - pos.x;
  const dz = target.z - pos.z;
  const d = Math.hypot(dx, dz);
  return d <= arrive ? { x: 0, z: 0 } : { x: dx / d, z: dz / d };
}

// Each wheel/trackpad event nudges the walk target along the view direction (scroll up = forward).
export function scrollTarget(player, deltaY, k = 0.003, max = 1.5) {
  const dist = Math.max(-max, Math.min(max, -deltaY * k));
  const from = player.target ?? player;
  return { x: from.x - Math.sin(player.yaw) * dist, z: from.z - Math.cos(player.yaw) * dist };
}

export const isClick = (down, up) => Math.hypot(up.x - down.x, up.y - down.y) < 6 && up.t - down.t < 300;
