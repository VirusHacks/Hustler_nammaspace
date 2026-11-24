// Navigation session: the route lifecycle (idle -> calculating -> active -> recalculating -> arrived / cancelled /
// unreachable) for one scene. Pure logic with an injected planner and clock, so it is unit-tested without a
// browser. Re-plans when the player strays more than OFF_ROUTE metres from the route (Architecture 5.7, web: 1 m),
// at most once per REPLAN_INTERVAL. The AR 1 s periodic re-plan belongs to M8 and is not here.
import { progress } from "../nav/route.js";

/** @typedef {import("../nav/route.js").Route} Route */
/** @typedef {import("../nav/route.js").NoRoute} NoRoute */
/** @typedef {{ x: number, z: number }} XZ */
/** @typedef {"idle" | "calculating" | "active" | "recalculating" | "arrived" | "cancelled" | "unreachable"} NavState */
/**
 * @typedef {object} Destination
 * @property {string | null} id POI or room id
 * @property {string} label
 * @property {XZ} approach safe approach position (NAV-5)
 */
/**
 * @typedef {object} NavSnapshot
 * @property {NavState} state
 * @property {Destination | null} destination
 * @property {Route | null} route
 * @property {ReturnType<typeof progress> | null} progress
 * @property {string} [reason] why the route is unavailable (unreachable states)
 * @property {number} replans number of re-plans in this session
 */

export const OFF_ROUTE = 1.0; // m (web)
export const REPLAN_INTERVAL = 1000; // ms: minimum time between automatic re-plans
export const ARRIVE_RADIUS = 0.4; // m from the approach position

/** @param {string} status */
const reasonText = (status) => ({
  unreachable: "No walkable route to this destination from here.",
  "unsafe-goal": "The destination's approach point is not walkable.",
  "unsafe-start": "You are standing too close to an obstacle to start a route.",
  "no-start": "Move onto open floor to start a route.",
  "invalid-start": "There is no safe way from where you stand to open floor. Step away from the wall or obstacle and try again.",
  "no-goal": "The destination lies outside the walkable map.",
})[status] ?? "No route.";

/**
 * @param {object} o
 * @param {(from: XZ, dest: Destination) => Route | NoRoute} o.plan route planner (planRoute bound to the scene)
 * @param {() => number} [o.now] clock in ms
 * @param {(snap: NavSnapshot) => void} [o.onChange] called after every state or route change
 */
export function createNavigation({ plan, now = () => performance.now(), onChange = () => {} }) {
  /** @type {NavSnapshot} */
  let snap = { state: "idle", destination: null, route: null, progress: null, replans: 0 };
  let lastReplan = -Infinity;
  let session = 0; // bumps on every new destination/cancel: stale work from an older session is ignored

  /** @param {Partial<NavSnapshot>} patch */
  const set = (patch) => {
    snap = { ...snap, ...patch };
    onChange(snap);
  };

  /** @param {XZ} from @param {NavState} busy */
  function compute(from, busy) {
    const mine = session;
    set({ state: busy });
    const dest = /** @type {Destination} */ (snap.destination);
    const r = plan(from, dest);
    if (mine !== session) return; // cancelled or replaced while planning
    if (r.status !== "ok") {
      set({ state: "unreachable", route: null, progress: null, reason: reasonText(r.status) });
      return;
    }
    const route = /** @type {Route} */ (r);
    set({ state: "active", route, progress: progress(route, from), reason: undefined });
  }

  return {
    /** Current snapshot (immutable; replaced on change). */
    get snapshot() { return snap; },
    /** Navigate to a destination from the player's position (replaces any current route). @param {Destination} dest @param {XZ} from */
    start(dest, from) {
      session++;
      lastReplan = now();
      snap = { state: "idle", destination: dest, route: null, progress: null, replans: 0 };
      compute(from, "calculating");
    },
    /**
     * Call when the player moves. Updates progress, detects arrival, and re-plans when off the route.
     * @param {XZ} pos @returns {NavSnapshot}
     */
    update(pos) {
      if (snap.state !== "active" || !snap.route) return snap;
      const p = progress(snap.route, pos);
      const toEnd = Math.hypot(pos.x - snap.route.end.x, pos.z - snap.route.end.z);
      if (toEnd <= ARRIVE_RADIUS) {
        set({ state: "arrived", progress: { ...p, remaining: 0, eta: 0 } });
        return snap;
      }
      if (p.offRoute > OFF_ROUTE && now() - lastReplan >= REPLAN_INTERVAL) {
        lastReplan = now();
        snap = { ...snap, replans: snap.replans + 1 };
        compute(pos, "recalculating");
        return snap;
      }
      snap = { ...snap, progress: p }; // progress-only changes don't notify (the HUD polls)
      return snap;
    },
    /** Force a re-plan from pos (e.g. walk-me-there got blocked). @param {XZ} pos */
    replan(pos) {
      if (!snap.destination || snap.state === "idle" || snap.state === "cancelled") return;
      lastReplan = now();
      snap = { ...snap, replans: snap.replans + 1 };
      compute(pos, "recalculating");
    },
    /** Cancel and clear the route. */
    cancel() {
      if (snap.state === "idle") return;
      session++;
      set({ state: "cancelled", route: null, progress: null });
    },
    /** Return to idle (after arrival or cancellation, or on scene teardown). */
    reset() {
      session++;
      set({ state: "idle", destination: null, route: null, progress: null, reason: undefined, replans: 0 });
    },
  };
}
