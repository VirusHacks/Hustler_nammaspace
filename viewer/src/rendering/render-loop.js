// Rendering policy: a human-like field of view, and no GPU work while nothing on screen changes.

// Vertical FOV that gives ~90° horizontally, clamped so portrait phones and ultrawides stay natural.
export const naturalFov = (aspect) => Math.min(90, Math.max(50, (2 * Math.atan(1 / aspect) * 180) / Math.PI));

// Render while the view changes and for `settleFrames` after (Spark finishes sorting), then idle.
export function createRenderGate(settleFrames = 30) {
  let last = null;
  let still = 0;
  return {
    shouldRender(poseKey, forced = false) {
      if (poseKey !== last) {
        last = poseKey;
        still = 0;
        return true;
      }
      still += 1;
      return forced || still <= settleFrames;
    },
  };
}

// Rolling 60-frame FPS; a gap > 250 ms (render-on-demand idling) starts a fresh window.
export function createFpsMeter(window = 60, gapMs = 250) {
  const times = [];
  return {
    tick(now) {
      if (times.length && now - times[times.length - 1] > gapMs) times.length = 0;
      times.push(now);
      if (times.length > window) times.shift();
      return times.length > 1 ? (1000 * (times.length - 1)) / (times[times.length - 1] - times[0]) : 0;
    },
  };
}

// Frame-time recorder for physical-device measurement (M2.7, ?debug only). Records intervals between rendered
// frames; an interval > gapMs is render-on-demand idling, not a slow frame, and is excluded. FPS figures come from
// frame times: median FPS = 1000 / median interval, low FPS (p5) = 1000 / 95th-percentile interval.
export function createFrameStats(gapMs = 250, maxSamples = 36000) {
  /** @type {number[]} */
  let intervals = [];
  /** @type {number | null} */
  let last = null;
  let idleGaps = 0;
  const pct = (/** @type {number[]} */ sorted, /** @type {number} */ p) =>
    sorted[Math.min(sorted.length - 1, Math.max(0, Math.ceil((p / 100) * sorted.length) - 1))];
  return {
    tick(/** @type {number} */ now) {
      if (last !== null) {
        const dt = now - last;
        if (dt > gapMs) idleGaps += 1;
        else if (dt > 0 && intervals.length < maxSamples) intervals.push(dt);
      }
      last = now;
    },
    reset() {
      intervals = [];
      last = null;
      idleGaps = 0;
    },
    summary() {
      const n = intervals.length;
      if (!n) return { frames: 0, idleGaps, medianFps: 0, lowFps: 0, meanFps: 0, p50Ms: 0, p95Ms: 0, p99Ms: 0, maxMs: 0, histogram: {} };
      const s = [...intervals].sort((a, b) => a - b);
      const mean = intervals.reduce((a, b) => a + b, 0) / n;
      /** @type {Record<string, number>} frame-time buckets (ms, upper bound) */
      const histogram = { "<=16.7": 0, "<=20": 0, "<=33.3": 0, "<=50": 0, ">50": 0 };
      for (const d of intervals) {
        const k = d <= 16.7 ? "<=16.7" : d <= 20 ? "<=20" : d <= 33.3 ? "<=33.3" : d <= 50 ? "<=50" : ">50";
        histogram[k] += 1;
      }
      const p50 = pct(s, 50), p95 = pct(s, 95);
      return { frames: n, idleGaps, medianFps: 1000 / p50, lowFps: 1000 / p95, meanFps: 1000 / mean, p50Ms: p50, p95Ms: p95, p99Ms: pct(s, 99), maxMs: s[n - 1], histogram };
    },
  };
}
