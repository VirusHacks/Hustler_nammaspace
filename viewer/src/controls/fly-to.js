// Fly-to: an explicit, interruptible viewpoint relocation (search jump), NOT a walking route. A short glide when
// the straight line between the two viewpoints stays over walkable floor; otherwise a quick fade so the camera is
// never seen passing through walls. Reduced motion -> instant cut. Completes in well under one second.

/** @typedef {{ x: number, z: number, yaw: number, pitch: number }} Pose */
/** @typedef {{ x: number, z: number, yaw: number, pitch: number, target: unknown, vx: number, vz: number }} PlayerLike */
/** @typedef {"glide" | "fade" | "cut"} FlyMode */

/** @param {number} a */
const wrap = (a) => Math.atan2(Math.sin(a), Math.cos(a));
/** @param {number} t */
const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2); // easeInOutCubic

/** Glide duration for a distance: 0.35-0.75 s. @param {number} d */
export const glideDuration = (d) => Math.min(0.75, 0.35 + d * 0.05);
export const FADE_DURATION = 0.36; // out + in, seconds

/**
 * Choose how to move between two viewpoints.
 * @param {Pose} from @param {Pose} to
 * @param {(x: number, z: number) => boolean} isOpen floor test (grid walkable) for the line between them
 * @param {boolean} reducedMotion
 * @returns {FlyMode}
 */
export function chooseMode(from, to, isOpen, reducedMotion) {
  if (reducedMotion) return "cut";
  const d = Math.hypot(to.x - from.x, to.z - from.z);
  const n = Math.max(1, Math.ceil(d / 0.05));
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    if (!isOpen(from.x + (to.x - from.x) * t, from.z + (to.z - from.z) * t)) return "fade";
  }
  return "glide";
}

/**
 * Pose sample along a glide.
 * @param {Pose} a @param {Pose} b @param {number} t 0..1
 * @returns {Pose}
 */
export function samplePose(a, b, t) {
  const e = ease(Math.max(0, Math.min(1, t)));
  return { x: a.x + (b.x - a.x) * e, z: a.z + (b.z - a.z) * e, yaw: a.yaw + wrap(b.yaw - a.yaw) * e, pitch: a.pitch + (b.pitch - a.pitch) * e };
}

/**
 * @param {object} o
 * @param {(opacity: number) => void} o.setFade 0 = clear, 1 = black (DOM overlay)
 */
export function createFlyTo({ setFade }) {
  /** @type {{ from: Pose, to: Pose, mode: FlyMode, t: number, dur: number, done: (() => void) | null } | null} */
  let job = null;
  /** @param {PlayerLike} player @param {Pose} p */
  const apply = (player, p) => Object.assign(player, { x: p.x, z: p.z, yaw: p.yaw, pitch: p.pitch, target: null, vx: 0, vz: 0 });

  return {
    get active() { return job !== null; },
    get mode() { return job?.mode ?? null; },
    /**
     * @param {PlayerLike} player @param {Pose} to @param {FlyMode} mode @param {() => void} [done]
     * @returns {number} planned duration in seconds
     */
    start(player, to, mode, done) {
      const from = { x: player.x, z: player.z, yaw: player.yaw, pitch: player.pitch };
      const dur = mode === "glide" ? glideDuration(Math.hypot(to.x - from.x, to.z - from.z)) : mode === "fade" ? FADE_DURATION : 0;
      job = { from, to, mode, t: 0, dur, done: done ?? null };
      if (mode === "cut") this.finish(player);
      return dur;
    },
    /** Advance; call every frame while active. @param {PlayerLike} player @param {number} dt */
    update(player, dt) {
      if (!job) return;
      job.t += dt;
      const k = job.dur ? job.t / job.dur : 1;
      if (job.mode === "glide") apply(player, samplePose(job.from, job.to, k));
      else if (job.mode === "fade") {
        if (k < 0.5) setFade(k * 2);
        else { apply(player, job.to); setFade(Math.max(0, 2 - k * 2)); }
      }
      if (k >= 1) this.finish(player);
    },
    /** Jump to the end now. @param {PlayerLike} player */
    finish(player) {
      if (!job) return;
      apply(player, job.to);
      setFade(0);
      const done = job.done;
      job = null;
      done?.();
    },
    /** The user moved: stop where we are (glide) or complete the cut (fade). @param {PlayerLike} player */
    cancel(player) {
      if (!job) return;
      if (job.mode === "glide") { job = null; setFade(0); } else this.finish(player);
    },
  };
}
