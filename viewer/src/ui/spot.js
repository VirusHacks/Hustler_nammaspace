// "Share this spot": the URL hash #@x,z,yaw,pitch drops a visitor exactly where you stand.

const NUM = "(-?\\d+(?:\\.\\d+)?)";
const SPOT = new RegExp(`^#@${NUM},${NUM},${NUM},${NUM}$`);

const wrapAngle = (a) => Math.atan2(Math.sin(a), Math.cos(a));

export function encodeSpot({ x, z, yaw, pitch }) {
  return `#@${x.toFixed(2)},${z.toFixed(2)},${wrapAngle(yaw).toFixed(3)},${pitch.toFixed(3)}`;
}

export function decodeSpot(hash) {
  const m = SPOT.exec(hash || "");
  if (!m) return null;
  const [x, z, yaw, pitch] = m.slice(1).map(Number);
  return { x, z, yaw, pitch };
}
