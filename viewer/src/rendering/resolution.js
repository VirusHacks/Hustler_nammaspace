// Adaptive resolution: trade sharpness for smoothness once a second so weak GPUs never stutter.

export function createResolutionController({ min = 0.6, max = 1.5, low = 45, high = 58, start = max } = {}) {
  let ratio = start;
  let elapsed = 0;
  let frames = 0;
  return {
    get ratio() {
      return ratio;
    },
    update(frameMs) {
      elapsed += frameMs;
      frames += 1;
      if (elapsed >= 1000) {
        const fps = (1000 * frames) / elapsed;
        if (fps < low) ratio = Math.max(min, ratio * 0.85);
        else if (fps > high) ratio = Math.min(max, ratio * 1.1);
        elapsed = 0;
        frames = 0;
      }
      return ratio;
    },
  };
}
