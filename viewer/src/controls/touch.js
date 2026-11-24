// Phone controls: a virtual joystick bottom-left, drag anywhere else to look, tap the floor to walk.

export const inJoystickZone = (x, y, width, height) => x < 0.4 * width && y > 0.5 * height;

// Screen-up = forward. Output components lie in [-1, 1]; a small dead zone ignores thumb jitter.
export function joystickVector(start, current, radius = 60, dead = 0.15) {
  let dx = (current.x - start.x) / radius;
  let dy = (current.y - start.y) / radius;
  const len = Math.hypot(dx, dy);
  if (len < dead) return { fwd: 0, strafe: 0 };
  if (len > 1) {
    dx /= len;
    dy /= len;
  }
  return { fwd: -dy || 0, strafe: dx || 0 };
}
