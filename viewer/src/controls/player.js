import { findNearestWalkable, resolveMove } from "../nav/collision.js";
import { analogMove, hasMovementKey, moveVector } from "./input.js";
import { MOVE } from "./keys.js";
import { smoothVelocity, targetVector } from "./motion.js";

export const DEFAULTS = { walk: 1.4, sprint: 2.8, fly: 3, radius: 0.25, maxDt: 0.05, accel: 10, giveUp: 0.3, floorFollow: 12 };
export const EYE_MIN = 1.2, EYE_MAX = 1.7; // Architecture 5.5: eye height clamp (pipeline eye_height uses the same)

/** Floor under the player (M7 height field); 0 for flat or legacy scenes. */
export const floorUnder = (state, grid) => (grid?.floorAt ? grid.floorAt(state.x, state.z) : 0);
const clampEye = (h) => Math.min(EYE_MAX, Math.max(EYE_MIN, h));

const held = (pressed, codes) => codes.some((c) => pressed.has(c));
const sprinting = (pressed) => held(pressed, MOVE.sprint);

function placeOnFloor(state, grid) {
  if (grid) {
    const p = findNearestWalkable(grid, state.x, state.z, DEFAULTS.radius);
    if (p) Object.assign(state, p);
  }
  state.y = floorUnder(state, grid) + state.eyeHeight;
}

export function createPlayer(cfg, grid) {
  const spawn = { ...cfg.spawn };
  const eye = clampEye(cfg.eyeHeight);
  const state = { x: spawn.x, y: eye, z: spawn.z, yaw: spawn.yaw, pitch: 0, fly: false,
    eyeHeight: eye, spawn, vx: 0, vz: 0, target: null, stuck: 0, distance: 0,
    analog: { fwd: 0, strafe: 0 } };
  placeOnFloor(state, grid);
  state.spawn = { ...spawn, x: state.x, z: state.z };
  return state;
}

export function resetPlayer(state, grid = null) {
  Object.assign(state, { x: state.spawn.x, z: state.spawn.z, yaw: state.spawn.yaw, pitch: 0,
    fly: false, vx: 0, vz: 0, target: null, stuck: 0 });
  state.y = floorUnder(state, grid) + state.eyeHeight;
}

export function toggleFly(state, grid) {
  state.fly = !state.fly;
  if (!state.fly) placeOnFloor(state, grid);
}

// Desired walking direction: keys first, then the touch joystick (length = push), else the click/scroll target.
function desiredDirection(state, pressed) {
  if (hasMovementKey(pressed)) {
    state.target = null;
    return moveVector(pressed, state.yaw);
  }
  const a = state.analog;
  if (a && (a.fwd || a.strafe)) {
    state.target = null;
    return analogMove(a.fwd, a.strafe, state.yaw);
  }
  if (!state.target) return { x: 0, z: 0 };
  const dir = targetVector(state, state.target);
  if (dir.x === 0 && dir.z === 0) state.target = null; // arrived
  return dir;
}

export function updatePlayer(state, pressed, dt, grid, opts = DEFAULTS) {
  const o = { ...DEFAULTS, ...opts };
  const t = Math.min(dt, o.maxDt);
  const dir = desiredDirection(state, pressed);
  const speed = state.fly ? o.fly * (sprinting(pressed) ? 2 : 1) : sprinting(pressed) ? o.sprint : o.walk;
  const v = smoothVelocity({ x: state.vx, z: state.vz }, { x: dir.x * speed, z: dir.z * speed }, t, o.accel);
  const before = { x: state.x, z: state.z };
  const delta = { x: v.x * t, z: v.z * t };
  if (state.fly || !grid) {
    state.x += delta.x;
    state.z += delta.z;
  } else {
    Object.assign(state, resolveMove(grid, state, delta, o.radius));
  }
  const moved = Math.hypot(state.x - before.x, state.z - before.z);
  // Walls absorb momentum: keep only the velocity that actually happened.
  state.vx = t > 0 ? (state.x - before.x) / t : 0;
  state.vz = t > 0 ? (state.z - before.z) / t : 0;
  state.distance += moved;
  if (state.target) {
    const blocked = moved < 0.25 * Math.hypot(delta.x, delta.z) || moved < 1e-4;
    state.stuck = blocked ? state.stuck + t : 0;
    if (state.stuck >= o.giveUp) state.target = null;
  }
  if (state.fly) {
    state.y += ((held(pressed, MOVE.flyUp) ? 1 : 0) - (held(pressed, MOVE.flyDown) ? 1 : 0)) * o.fly * t;
  } else {
    // follow the floor (ramps, stairs, tiers) with a short exponential ease so steps do not jolt the camera
    const want = floorUnder(state, grid) + state.eyeHeight;
    state.y += (want - state.y) * Math.min(1, t * o.floorFollow);
    if (Math.abs(want - state.y) < 1e-4) state.y = want;
  }
}
