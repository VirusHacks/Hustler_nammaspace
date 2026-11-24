// "Walk me there": guided walking along a validated route using the EXISTING player movement and collision
// (player.target is the same mechanism as click-to-walk; updatePlayer() still resolves every step against the
// grid with the 0.25 m circle). Collision is never disabled and the player is never teleported.
import { progress } from "../nav/route.js";

/** @typedef {import("../nav/route.js").Route} Route */
/** @typedef {{ x: number, z: number, yaw: number, target: {x: number, z: number} | null, stuck?: number }} Walker */
/** @typedef {"walking" | "arrived" | "blocked" | "interrupted" | "stopped"} WalkStatus */

const WAYPOINT_REACHED = 0.2; // m: arrival at the route end
const LOOKAHEAD = 0.6; // m: aim this far along the route on straight segments
// Never aim past the next route vertex (cutting a corner would leave the validated route and hug the wall).
// Must exceed the player's own 0.15 m target-arrival radius (motion.targetVector), else the walker stalls at vertices.
const VERTEX_SWITCH = 0.16;
const TURN_RATE = 4; // rad/s: how fast the view follows the walking direction
const STALL_TIME = 1.2; // s without progress before reporting a block

/** @param {number} a */
const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a));

/**
 * How far along the route to aim: LOOKAHEAD ahead, but never beyond the next vertex that is more than
 * VERTEX_SWITCH ahead, so the walker follows each validated segment and turns at its corner.
 * @param {Route} route @param {number} along
 */
export function aimDistance(route, along) {
  const C = route.cumulative;
  let k = 1;
  while (k < C.length - 1 && C[k] <= along + VERTEX_SWITCH) k++;
  return Math.min(route.distance, along + LOOKAHEAD, C[k]);
}

/** Point at distance `s` along the route polyline. @param {Route} route @param {number} s */
export function pointAt(route, s) {
  const P = route.points, C = route.cumulative;
  if (s <= 0) return { ...P[0] };
  for (let k = 1; k < P.length; k++) {
    if (C[k] >= s) {
      const t = (s - C[k - 1]) / (C[k] - C[k - 1] || 1);
      return { x: P[k - 1].x + (P[k].x - P[k - 1].x) * t, z: P[k - 1].z + (P[k].z - P[k - 1].z) * t };
    }
  }
  return { ...P[P.length - 1] };
}

/**
 * @param {object} [o]
 * @param {(status: WalkStatus) => void} [o.onStatus]
 */
export function createAutoWalk({ onStatus = () => {} } = {}) {
  /** @type {Route | null} */
  let route = null;
  /** @type {WalkStatus} */
  let status = "stopped";
  let bestAlong = 0, stall = 0;
  /** @type {{x: number, z: number} | null} */
  let issued = null;

  /** @param {WalkStatus} s */
  const finish = (s) => {
    status = s;
    route = null;
    issued = null;
    onStatus(s);
  };

  return {
    get active() { return status === "walking"; },
    get status() { return status; },
    /** @param {Route} r @param {Walker} player */
    start(r, player) {
      route = r;
      status = "walking";
      bestAlong = progress(r, player).along;
      stall = 0;
      issued = null;
      onStatus(status);
    },
    /** Swap in a re-planned route without stopping. @param {Route} r @param {Walker} player */
    retarget(r, player) {
      if (status !== "walking") return;
      route = r;
      bestAlong = progress(r, player).along;
      stall = 0;
    },
    stop() {
      if (status === "walking") finish("stopped");
    },
    /** The user took over (keys, joystick, drag, click). */
    interrupt() {
      if (status === "walking") finish("interrupted");
    },
    /**
     * Steer the player for this frame. Call BEFORE updatePlayer(). Returns the status after this step.
     * @param {Walker} player @param {number} dt seconds
     * @returns {WalkStatus}
     */
    step(player, dt) {
      if (status !== "walking" || !route) return status;
      // updatePlayer() clears target when the walker is stuck against a wall (existing giveUp rule).
      if (issued && player.target === null && Math.hypot(issued.x - player.x, issued.z - player.z) > WAYPOINT_REACHED) {
        finish("blocked");
        return status;
      }
      const p = progress(route, player);
      if (Math.hypot(route.end.x - player.x, route.end.z - player.z) <= WAYPOINT_REACHED) {
        player.target = null;
        finish("arrived");
        return status;
      }
      if (p.along > bestAlong + 0.02) { bestAlong = p.along; stall = 0; } else stall += dt;
      if (stall > STALL_TIME) {
        player.target = null;
        finish("blocked");
        return status;
      }
      const aim = pointAt(route, aimDistance(route, p.along));
      player.target = aim;
      issued = aim;
      const want = Math.atan2(-(aim.x - player.x), -(aim.z - player.z)); // yaw convention: looking down -Z at 0
      const diff = wrap(want - player.yaw);
      player.yaw = wrap(player.yaw + Math.sign(diff) * Math.min(Math.abs(diff), TURN_RATE * dt));
      return status;
    },
  };
}
